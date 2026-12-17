"""Edge privacy sanitizer for incoming OTLP telemetry in the local Metis collector."""

from __future__ import annotations

import base64
import gzip
import re
import time
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from google.protobuf import json_format
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.common.v1.common_pb2 import (
    AnyValue,
    InstrumentationScope,
    KeyValue,
)
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    Gauge,
    Histogram,
    HistogramDataPoint,
    Metric,
    NumberDataPoint,
    ResourceMetrics,
    ScopeMetrics,
    Sum,
)
from opentelemetry.proto.resource.v1.resource_pb2 import Resource
from opentelemetry.proto.trace.v1.trace_pb2 import (
    ResourceSpans,
    ScopeSpans,
    Span,
    Status,
)

from metis.ingest.allowlist import (
    ALLOWED_EVENT_ATTRS,
    ALLOWED_RESOURCE_ATTRS,
    KNOWN_LOG_EVENTS,
    any_value_to_python,
    extract_allowed_attrs,
    safe_metadata_text,
    sanitize_error_type,
)
from metis.ingest.genai_metrics import VSCODE_PROGRESS_SPAN
from metis.ingest.otlp import DEFAULT_MAX_BODY_BYTES, decompress_body

_ALLOWED_CONTENT_TYPES = frozenset(
    {
        "application/json",
        "application/x-protobuf",
        "application/protobuf",
        "application/octet-stream",
    }
)
_ERROR_ATTRS = frozenset({"error", "error_type", "error.type", "error.message"})


class UnsupportedContentTypeError(ValueError):
    """Raised when an incoming OTLP request uses an unsupported Content-Type."""


@dataclass(frozen=True, slots=True)
class SanitizedBatch:
    """Privacy-filtered, gzip-compressed OTLP protobuf batch ready for queue storage."""

    signal: Literal["logs", "metrics", "traces"]
    payload_gzip: bytes
    event_count: int
    dropped_records: int
    oldest_event_ts: float
    content_type: str = "application/x-protobuf"


def _kv_from_python(key: str, value: Any) -> KeyValue:
    av = AnyValue()
    if isinstance(value, bool):
        av.bool_value = value
    elif isinstance(value, int):
        av.int_value = value
    elif isinstance(value, float):
        av.double_value = value
    else:
        av.string_value = str(value)
    return KeyValue(key=key, value=av)


def _attrs_to_kv_list(attrs: dict[str, Any]) -> list[KeyValue]:
    return [_kv_from_python(k, v) for k, v in attrs.items()]


def _extract_status_code(attrs: dict[str, Any]) -> int | None:
    raw = attrs.get("status_code")
    if raw is None:
        raw = attrs.get("http.response.status_code")
    if raw is None or isinstance(raw, bool):
        return None
    try:
        code = int(raw)
    except (TypeError, ValueError):
        return None
    return code if 100 <= code <= 599 else None


def _sanitize_event_attrs(kv_list: Any) -> dict[str, Any]:
    raw_list = list(kv_list)
    attrs = extract_allowed_attrs(raw_list, ALLOWED_EVENT_ATTRS)
    status_code = _extract_status_code(attrs)
    for kv in raw_list:
        if kv.key in _ERROR_ATTRS:
            raw_val = any_value_to_python(kv.value)
            if raw_val is not None and (
                not isinstance(raw_val, str) or raw_val.strip() != ""
            ):
                attrs[kv.key] = sanitize_error_type(raw_val, status_code)
            elif kv.key in attrs:
                attrs[kv.key] = sanitize_error_type(attrs[kv.key], status_code)
    return attrs


def _sanitize_scope(scope: InstrumentationScope) -> InstrumentationScope:
    return InstrumentationScope(
        name=safe_metadata_text(scope.name) or "",
        version=safe_metadata_text(scope.version) or "",
    )


def _decode_otlp_json_span_ids(span: Span) -> None:
    for field, size in (("trace_id", 16), ("span_id", 8), ("parent_span_id", 8)):
        value = getattr(span, field)
        if len(value) == 3 * size // 2:
            wire_value = base64.b64encode(value)
            if re.fullmatch(rb"[0-9a-fA-F]+", wire_value):
                setattr(span, field, bytes.fromhex(wire_value.decode("ascii")))


def _parse_media_type(content_type: str | None) -> tuple[str, bool]:
    mime = (content_type or "application/x-protobuf").partition(";")[0].strip().lower()
    if mime not in _ALLOWED_CONTENT_TYPES:
        raise UnsupportedContentTypeError(
            f"Unsupported OTLP content type: {mime or 'empty'}"
        )
    return mime, mime == "application/json"


def _parse_proto_or_json(msg: Any, payload: bytes, is_json: bool) -> None:
    try:
        if is_json:
            json_format.Parse(payload.decode("utf-8"), msg, ignore_unknown_fields=True)
        else:
            msg.ParseFromString(payload)
    except (DecodeError, UnicodeDecodeError, json_format.ParseError, ValueError) as exc:
        raise ValueError("Malformed OTLP payload") from exc


def _sanitize_logs(
    payload: bytes, is_json: bool, now_ns: int
) -> tuple[bytes, int, int, int | None]:
    req = ExportLogsServiceRequest()
    _parse_proto_or_json(req, payload, is_json)

    out_req = ExportLogsServiceRequest()
    event_count = 0
    dropped_records = 0
    oldest_ns: int | None = None

    for resource_logs in req.resource_logs:
        res_attrs = extract_allowed_attrs(
            list(resource_logs.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )
        out_scope_logs: list[ScopeLogs] = []

        for scope_logs in resource_logs.scope_logs:
            out_records: list[LogRecord] = []
            for record in scope_logs.log_records:
                attrs = _sanitize_event_attrs(record.attributes)
                event_name = str(attrs.get("event.name") or "").strip()
                if not event_name and record.body.WhichOneof("value") == "string_value":
                    candidate = record.body.string_value.strip()
                    if candidate in KNOWN_LOG_EVENTS:
                        event_name = candidate

                if event_name not in KNOWN_LOG_EVENTS:
                    dropped_records += 1
                    continue

                attrs["event.name"] = event_name
                uid = str(attrs.get("log.record.uid") or "").strip()
                # Preserve the server fallback (including trace identity and
                # occurrence index) on retransmission of timestamped records.
                if not uid and not (
                    record.time_unix_nano or record.observed_time_unix_nano
                ):
                    attrs["log.record.uid"] = f"mc-{uuid4().hex}"

                time_ns = int(record.time_unix_nano)
                obs_ns = int(record.observed_time_unix_nano)
                if time_ns <= 0 and obs_ns <= 0:
                    time_ns = now_ns
                effective_ns = time_ns if time_ns > 0 else obs_ns
                oldest_ns = (
                    effective_ns if oldest_ns is None else min(oldest_ns, effective_ns)
                )

                out_records.append(
                    LogRecord(
                        trace_id=record.trace_id if len(record.trace_id) == 16 else b"",
                        span_id=record.span_id if len(record.span_id) == 8 else b"",
                        time_unix_nano=time_ns,
                        observed_time_unix_nano=obs_ns,
                        attributes=_attrs_to_kv_list(attrs),
                    )
                )
                event_count += 1

            if out_records:
                out_scope_logs.append(
                    ScopeLogs(
                        scope=_sanitize_scope(scope_logs.scope),
                        log_records=out_records,
                    )
                )

        if out_scope_logs:
            out_req.resource_logs.append(
                ResourceLogs(
                    resource=Resource(attributes=_attrs_to_kv_list(res_attrs)),
                    scope_logs=out_scope_logs,
                )
            )

    return out_req.SerializeToString(), event_count, dropped_records, oldest_ns


def _sanitize_number_point(
    dp: NumberDataPoint, now_ns: int
) -> tuple[NumberDataPoint, int]:
    time_ns = int(dp.time_unix_nano) if dp.time_unix_nano > 0 else now_ns
    attrs = _sanitize_event_attrs(dp.attributes)
    kwargs: dict[str, Any] = {
        "start_time_unix_nano": int(dp.start_time_unix_nano),
        "time_unix_nano": time_ns,
        "flags": int(dp.flags),
        "attributes": _attrs_to_kv_list(attrs),
    }
    val_kind = dp.WhichOneof("value")
    if val_kind == "as_int":
        kwargs["as_int"] = int(dp.as_int)
    elif val_kind == "as_double":
        kwargs["as_double"] = float(dp.as_double)
    return NumberDataPoint(**kwargs), time_ns


def _sanitize_histogram_point(
    dp: HistogramDataPoint, now_ns: int
) -> tuple[HistogramDataPoint, int]:
    time_ns = int(dp.time_unix_nano) if dp.time_unix_nano > 0 else now_ns
    attrs = _sanitize_event_attrs(dp.attributes)
    kwargs: dict[str, Any] = {
        "start_time_unix_nano": int(dp.start_time_unix_nano),
        "time_unix_nano": time_ns,
        "flags": int(dp.flags),
        "count": int(dp.count),
        "bucket_counts": list(dp.bucket_counts),
        "explicit_bounds": list(dp.explicit_bounds),
        "attributes": _attrs_to_kv_list(attrs),
    }
    if dp.HasField("sum"):
        kwargs["sum"] = float(dp.sum)
    if dp.HasField("min"):
        kwargs["min"] = float(dp.min)
    if dp.HasField("max"):
        kwargs["max"] = float(dp.max)
    return HistogramDataPoint(**kwargs), time_ns


def _sanitize_metrics(
    payload: bytes, is_json: bool, now_ns: int
) -> tuple[bytes, int, int, int | None]:
    req = ExportMetricsServiceRequest()
    _parse_proto_or_json(req, payload, is_json)

    out_req = ExportMetricsServiceRequest()
    event_count = 0
    dropped_records = 0
    oldest_ns: int | None = None

    for resource_metrics in req.resource_metrics:
        res_attrs = extract_allowed_attrs(
            list(resource_metrics.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )
        out_scope_metrics: list[ScopeMetrics] = []

        for scope_metrics in resource_metrics.scope_metrics:
            out_metrics: list[Metric] = []
            for metric in scope_metrics.metrics:
                data_kind = metric.WhichOneof("data")
                point_count = (
                    len(getattr(metric, data_kind).data_points)
                    if data_kind and hasattr(getattr(metric, data_kind), "data_points")
                    else 0
                )
                safe_name = safe_metadata_text(metric.name)
                if not safe_name:
                    dropped_records += max(1, point_count)
                    continue

                safe_unit = safe_metadata_text(metric.unit) or ""
                if data_kind == "sum":
                    sanitized_points: list[NumberDataPoint] = []
                    for dp in metric.sum.data_points:
                        clean_dp, point_ns = _sanitize_number_point(dp, now_ns)
                        oldest_ns = (
                            point_ns if oldest_ns is None else min(oldest_ns, point_ns)
                        )
                        sanitized_points.append(clean_dp)
                        event_count += 1
                    if sanitized_points:
                        out_metrics.append(
                            Metric(
                                name=safe_name,
                                unit=safe_unit,
                                sum=Sum(
                                    aggregation_temporality=metric.sum.aggregation_temporality,
                                    is_monotonic=metric.sum.is_monotonic,
                                    data_points=sanitized_points,
                                ),
                            )
                        )
                elif data_kind == "gauge":
                    sanitized_points = []
                    for dp in metric.gauge.data_points:
                        clean_dp, point_ns = _sanitize_number_point(dp, now_ns)
                        oldest_ns = (
                            point_ns if oldest_ns is None else min(oldest_ns, point_ns)
                        )
                        sanitized_points.append(clean_dp)
                        event_count += 1
                    if sanitized_points:
                        out_metrics.append(
                            Metric(
                                name=safe_name,
                                unit=safe_unit,
                                gauge=Gauge(data_points=sanitized_points),
                            )
                        )
                elif data_kind == "histogram":
                    sanitized_hist: list[HistogramDataPoint] = []
                    for dp in metric.histogram.data_points:
                        clean_dp, point_ns = _sanitize_histogram_point(dp, now_ns)
                        oldest_ns = (
                            point_ns if oldest_ns is None else min(oldest_ns, point_ns)
                        )
                        sanitized_hist.append(clean_dp)
                        event_count += 1
                    if sanitized_hist:
                        out_metrics.append(
                            Metric(
                                name=safe_name,
                                unit=safe_unit,
                                histogram=Histogram(
                                    aggregation_temporality=metric.histogram.aggregation_temporality,
                                    data_points=sanitized_hist,
                                ),
                            )
                        )
                else:
                    dropped_records += max(1, point_count)

            if out_metrics:
                out_scope_metrics.append(
                    ScopeMetrics(
                        scope=_sanitize_scope(scope_metrics.scope),
                        metrics=out_metrics,
                    )
                )

        if out_scope_metrics:
            out_req.resource_metrics.append(
                ResourceMetrics(
                    resource=Resource(attributes=_attrs_to_kv_list(res_attrs)),
                    scope_metrics=out_scope_metrics,
                )
            )

    return out_req.SerializeToString(), event_count, dropped_records, oldest_ns


def _sanitize_traces(
    payload: bytes, is_json: bool, now_ns: int
) -> tuple[bytes, int, int, int | None]:
    req = ExportTraceServiceRequest()
    _parse_proto_or_json(req, payload, is_json)

    out_req = ExportTraceServiceRequest()
    event_count = 0
    dropped_records = 0
    oldest_ns: int | None = None

    for resource_spans in req.resource_spans:
        res_attrs = extract_allowed_attrs(
            list(resource_spans.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )
        out_scope_spans: list[ScopeSpans] = []

        for scope_spans in resource_spans.scope_spans:
            out_spans: list[Span] = []
            for span in scope_spans.spans:
                if is_json:
                    _decode_otlp_json_span_ids(span)

                attrs = _sanitize_event_attrs(span.attributes)
                status_code = _extract_status_code(attrs)
                span_name = (
                    VSCODE_PROGRESS_SPAN
                    if span.name == VSCODE_PROGRESS_SPAN
                    else (safe_metadata_text(span.name) or "")
                )

                end_ns = (
                    int(span.end_time_unix_nano)
                    if span.end_time_unix_nano > 0
                    else now_ns
                )
                start_ns = (
                    int(span.start_time_unix_nano)
                    if span.start_time_unix_nano > 0
                    else end_ns
                )
                oldest_ns = end_ns if oldest_ns is None else min(oldest_ns, end_ns)

                status_msg = ""
                if span.status.message:
                    status_msg = sanitize_error_type(span.status.message, status_code)

                out_spans.append(
                    Span(
                        trace_id=span.trace_id,
                        span_id=span.span_id,
                        parent_span_id=span.parent_span_id,
                        name=span_name,
                        kind=span.kind,
                        start_time_unix_nano=start_ns,
                        end_time_unix_nano=end_ns,
                        attributes=_attrs_to_kv_list(attrs),
                        status=Status(code=span.status.code, message=status_msg),
                    )
                )
                event_count += 1

            if out_spans:
                out_scope_spans.append(
                    ScopeSpans(
                        scope=_sanitize_scope(scope_spans.scope),
                        spans=out_spans,
                    )
                )

        if out_scope_spans:
            out_req.resource_spans.append(
                ResourceSpans(
                    resource=Resource(attributes=_attrs_to_kv_list(res_attrs)),
                    scope_spans=out_scope_spans,
                )
            )

    return out_req.SerializeToString(), event_count, dropped_records, oldest_ns


def sanitize_otlp_payload(
    signal: Literal["logs", "metrics", "traces"],
    raw_body: bytes,
    content_type: str | None,
    content_encoding: str | None,
    *,
    max_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> SanitizedBatch:
    """Decompress, parse, privacy-filter, and re-serialize an OTLP payload at the edge."""
    _, is_json = _parse_media_type(content_type)
    decompressed = decompress_body(raw_body, content_encoding, max_bytes=max_bytes)
    now_ns = time.time_ns()

    if signal == "logs":
        serialized, event_count, dropped_records, oldest_ns = _sanitize_logs(
            decompressed, is_json, now_ns
        )
    elif signal == "metrics":
        serialized, event_count, dropped_records, oldest_ns = _sanitize_metrics(
            decompressed, is_json, now_ns
        )
    elif signal == "traces":
        serialized, event_count, dropped_records, oldest_ns = _sanitize_traces(
            decompressed, is_json, now_ns
        )
    else:
        raise ValueError(f"Unsupported OTLP signal: {signal}")

    payload_gzip = gzip.compress(serialized, compresslevel=6)
    oldest_event_ts = (
        (oldest_ns / 1_000_000_000)
        if oldest_ns is not None
        else (now_ns / 1_000_000_000)
    )
    return SanitizedBatch(
        signal=signal,
        payload_gzip=payload_gzip,
        event_count=event_count,
        dropped_records=dropped_records,
        oldest_event_ts=oldest_event_ts,
        content_type="application/x-protobuf",
    )
