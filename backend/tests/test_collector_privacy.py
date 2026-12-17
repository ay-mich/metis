from __future__ import annotations

import gzip
import json
import os
import stat
import sys
import types
from pathlib import Path
from uuid import uuid4

import pytest
from google.protobuf import json_format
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
    AggregationTemporality,
    Exemplar,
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

from metis.collector.config import (
    CollectorConfig,
    ingest_key_prefix,
    init_collector_dir,
    load_config,
    load_secret,
    store_secret,
)
from metis.collector.sanitizer import UnsupportedContentTypeError, sanitize_otlp_payload
from metis.ingest.genai_metrics import VSCODE_PROGRESS_SPAN
from metis.ingest.otlp import (
    PayloadTooLargeError,
    UnsupportedContentEncodingError,
    parse_otlp_logs,
    parse_otlp_metrics_with_status,
    parse_otlp_traces,
)
from metis.models import ApiEvent, GenAiMetricPoint, ToolEvent


def _kv(key: str, val: str | float | bool) -> KeyValue:
    av = AnyValue()
    if isinstance(val, bool):
        av.bool_value = val
    elif isinstance(val, int):
        av.int_value = val
    elif isinstance(val, float):
        av.double_value = val
    else:
        av.string_value = str(val)
    return KeyValue(key=key, value=av)


def test_sanitize_logs_strips_bodies_secrets_unknown_events_and_preserves_uid() -> None:
    secret_prompt = "SECRET_USER_PROMPT_DO_NOT_PERSIST"
    secret_response = "SECRET_ASSISTANT_RESPONSE_DO_NOT_PERSIST"
    secret_tool_args = '{"command": "cat ~/.ssh/id_rsa"}'
    secret_raw_error = "Bearer sk-ant-secretkey12345678901234567890 timed out while reading foo.py"

    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "claude-code"),
                        _kv("user.email", "dev001@acme.dev"),
                        _kv("custom.secret_resource", secret_prompt),
                    ]
                ),
                scope_logs=[
                    ScopeLogs(
                        scope=InstrumentationScope(
                            name="claude.otel",
                            version="1.0.0",
                            attributes=[_kv("scope.private", secret_prompt)],
                        ),
                        log_records=[
                            LogRecord(
                                time_unix_nano=1_700_000_000_000_000_000,
                                body=AnyValue(string_value=secret_prompt),
                                attributes=[
                                    _kv("event.name", "claude_code.api_request"),
                                    _kv("model", "claude-sonnet-4-5"),
                                    _kv("input_tokens", 120),
                                    _kv("output_tokens", 45),
                                    _kv("prompt", secret_prompt),
                                    _kv("assistant_response", secret_response),
                                    _kv("tool_parameters", secret_tool_args),
                                ],
                            ),
                            LogRecord(
                                time_unix_nano=0,
                                observed_time_unix_nano=0,
                                body=AnyValue(string_value="claude_code.api_error"),
                                attributes=[
                                    _kv("model", "claude-sonnet-4-5"),
                                    _kv("status_code", 504),
                                    _kv("error.message", secret_raw_error),
                                    _kv("log.record.uid", "existing-uid-123"),
                                ],
                            ),
                            LogRecord(
                                time_unix_nano=1_700_000_002_000_000_000,
                                body=AnyValue(string_value=secret_prompt),
                                attributes=[_kv("event.name", "unknown.custom_event")],
                            ),
                        ],
                    )
                ],
            )
        ]
    )

    batch = sanitize_otlp_payload(
        "logs",
        req.SerializeToString(),
        "application/x-protobuf",
        "identity",
    )
    assert batch.signal == "logs"
    assert batch.event_count == 2
    assert batch.dropped_records == 1
    assert batch.oldest_event_ts == pytest.approx(1_700_000_000.0)

    decompressed = gzip.decompress(batch.payload_gzip)
    for forbidden in (secret_prompt, secret_response, secret_tool_args, "sk-ant-", "foo.py"):
        assert forbidden.encode("utf-8") not in decompressed

    out_req = ExportLogsServiceRequest()
    out_req.ParseFromString(decompressed)
    records = out_req.resource_logs[0].scope_logs[0].log_records
    assert len(records) == 2
    assert out_req.resource_logs[0].scope_logs[0].scope.attributes == []

    rec0, rec1 = records
    assert rec0.body.WhichOneof("value") is None
    rec0_attrs = {kv.key: kv.value.string_value for kv in rec0.attributes if kv.value.WhichOneof("value") == "string_value"}
    assert "log.record.uid" not in rec0_attrs

    assert rec1.body.WhichOneof("value") is None
    assert rec1.time_unix_nano > 0
    rec1_attrs = {kv.key: kv.value.string_value for kv in rec1.attributes if kv.value.WhichOneof("value") == "string_value"}
    assert rec1_attrs["event.name"] == "claude_code.api_error"
    assert rec1_attrs["log.record.uid"] == "existing-uid-123"
    assert rec1_attrs["error.message"] == "server_error"

    # Server parser still accepts sanitized output cleanly.
    items = parse_otlp_logs(decompressed, "application/x-protobuf", uuid4())
    api_events = [item for item in items if isinstance(item, ApiEvent)]
    assert len(api_events) == 2
    assert api_events[0].input_tokens == 120
    assert api_events[1].error_type == "server_error"


def test_sanitize_logs_json_and_all_dropped_returns_zero_events() -> None:
    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                body=AnyValue(string_value="not-a-known-event"),
                                attributes=[_kv("prompt", "secret")],
                            )
                        ]
                    )
                ]
            )
        ]
    )
    raw_json = json_format.MessageToJson(req).encode("utf-8")
    batch = sanitize_otlp_payload("logs", gzip.compress(raw_json), "application/json", "gzip")
    assert batch.event_count == 0
    assert batch.dropped_records == 1


def test_sanitize_metrics_strips_descriptions_exemplars_and_unsafe_attrs() -> None:
    secret = "SECRET_PROMPT_IN_METRIC_EXEMPLAR"
    start = 1_700_000_000_000_000_000
    end = 1_700_000_005_000_000_000

    req = ExportMetricsServiceRequest(
        resource_metrics=[
            ResourceMetrics(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "codex"),
                        _kv("user.email", "dev002@acme.dev"),
                        _kv("private.env", secret),
                    ]
                ),
                scope_metrics=[
                    ScopeMetrics(
                        scope=InstrumentationScope(
                            name="codex.metrics",
                            version="0.9",
                            attributes=[_kv("secret", secret)],
                        ),
                        metrics=[
                            Metric(
                                name="gen_ai.client.inference.duration",
                                description=secret,
                                unit="s",
                                histogram=Histogram(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    data_points=[
                                        HistogramDataPoint(
                                            start_time_unix_nano=start,
                                            time_unix_nano=end,
                                            count=2,
                                            sum=1.5,
                                            bucket_counts=[1, 1],
                                            explicit_bounds=[0.5],
                                            attributes=[
                                                _kv("gen_ai.request.model", "gpt-5"),
                                                _kv("prompt", secret),
                                            ],
                                            exemplars=[
                                                Exemplar(
                                                    as_double=0.75,
                                                    filtered_attributes=[_kv("prompt", secret)],
                                                )
                                            ],
                                        )
                                    ],
                                ),
                            ),
                            Metric(
                                name="claude_code.token.usage",
                                description=secret,
                                unit="{tokens}",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    is_monotonic=True,
                                    data_points=[
                                        NumberDataPoint(
                                            start_time_unix_nano=start,
                                            time_unix_nano=0,
                                            as_int=500,
                                            attributes=[_kv("type", "input"), _kv("raw_body", secret)],
                                            exemplars=[Exemplar(as_int=500)],
                                        )
                                    ],
                                ),
                            ),
                            Metric(
                                name="gemini_cli.memory.usage",
                                unit="bytes",
                                gauge=Gauge(
                                    data_points=[
                                        NumberDataPoint(
                                            time_unix_nano=end,
                                            as_double=1024.0,
                                            attributes=[_kv("prompt", secret)],
                                        )
                                    ]
                                ),
                            ),
                            Metric(
                                name="Bearer sk-ant-secret12345678901234567890",
                                gauge=Gauge(data_points=[NumberDataPoint(as_int=1)]),
                            ),
                        ],
                    )
                ],
            )
        ]
    )

    batch = sanitize_otlp_payload("metrics", req.SerializeToString(), "application/x-protobuf", None)
    assert batch.event_count == 3
    assert batch.dropped_records == 1
    decompressed = gzip.decompress(batch.payload_gzip)
    assert secret.encode("utf-8") not in decompressed
    assert b"sk-ant-secret" not in decompressed

    out_req = ExportMetricsServiceRequest()
    out_req.ParseFromString(decompressed)
    out_metrics = out_req.resource_metrics[0].scope_metrics[0].metrics
    assert len(out_metrics) == 3
    assert out_metrics[0].description == ""
    assert out_metrics[0].histogram.data_points[0].exemplars == []
    assert out_metrics[1].sum.is_monotonic is True
    assert out_metrics[1].sum.data_points[0].time_unix_nano > 0
    assert out_metrics[1].sum.data_points[0].exemplars == []
    assert out_metrics[2].gauge.data_points[0].as_double == pytest.approx(1024.0)

    parsed = parse_otlp_metrics_with_status(decompressed, "application/x-protobuf", uuid4())
    assert any(isinstance(item, GenAiMetricPoint) for item in parsed.items)


def test_sanitize_traces_json_clears_events_links_secrets_and_buckets_status() -> None:
    secret = "SECRET_SPAN_ARGUMENT_NEVER_PERSIST"
    trace_hex = "11" * 16
    span_hex = "22" * 8
    payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "copilot-chat"}},
                        {"key": "secret.token", "value": {"stringValue": secret}},
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "vscode.copilot", "version": "1.2", "attributes": [{"key": "x", "value": {"stringValue": secret}}]},
                        "spans": [
                            {
                                "traceId": trace_hex,
                                "spanId": span_hex,
                                "name": "chat gpt-5",
                                "kind": 3,
                                "startTimeUnixNano": "1700000000000000000",
                                "endTimeUnixNano": "1700000001000000000",
                                "attributes": [
                                    {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                                    {"key": "gen_ai.response.model", "value": {"stringValue": "gpt-5"}},
                                    {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "200"}},
                                    {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "50"}},
                                    {"key": "gen_ai.input.messages", "value": {"stringValue": secret}},
                                ],
                                "events": [{"name": "gen_ai.content.prompt", "attributes": [{"key": "prompt", "value": {"stringValue": secret}}]}],
                                "links": [{"traceId": trace_hex, "spanId": span_hex}],
                                "status": {"code": 2, "message": f"Upstream timed out: {secret}"},
                            },
                            {
                                "traceId": trace_hex,
                                "spanId": "33" * 8,
                                "parentSpanId": span_hex,
                                "name": VSCODE_PROGRESS_SPAN,
                                "startTimeUnixNano": "1700000000000000000",
                                "endTimeUnixNano": "1700000000500000000",
                                "attributes": [
                                    {"key": "vscode.chat.user_interaction.result", "value": {"stringValue": "success"}},
                                    {"key": "gen_ai.tool.call.arguments", "value": {"stringValue": secret}},
                                ],
                            },
                        ],
                    }
                ],
            }
        ]
    }
    raw = json.dumps(payload).encode("utf-8")
    batch = sanitize_otlp_payload("traces", raw, "application/json", "identity")
    assert batch.event_count == 2
    decompressed = gzip.decompress(batch.payload_gzip)
    assert secret.encode("utf-8") not in decompressed

    out_req = ExportTraceServiceRequest()
    out_req.ParseFromString(decompressed)
    spans = out_req.resource_spans[0].scope_spans[0].spans
    assert spans[0].events == []
    assert spans[0].links == []
    assert spans[0].status.message == "timeout"
    assert spans[0].trace_id == bytes.fromhex(trace_hex)
    assert spans[1].name == VSCODE_PROGRESS_SPAN

    items = parse_otlp_traces(decompressed, "application/x-protobuf", uuid4())
    assert len([i for i in items if isinstance(i, (ApiEvent, ToolEvent))]) >= 1


def test_sanitize_rejects_invalid_inputs() -> None:
    with pytest.raises(UnsupportedContentTypeError):
        sanitize_otlp_payload("logs", b"{}", "text/plain", "identity")

    with pytest.raises(UnsupportedContentEncodingError):
        sanitize_otlp_payload("logs", b"{}", "application/json", "br")

    with pytest.raises(PayloadTooLargeError):
        sanitize_otlp_payload("logs", b"x" * 200, "application/json", "identity", max_bytes=100)

    with pytest.raises(ValueError):
        sanitize_otlp_payload("logs", b"{not valid json", "application/json", "identity")


def test_collector_config_validation_and_private_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError):
        CollectorConfig(listen_host="0.0.0.0", allow_non_loopback=False)

    cfg_gw = CollectorConfig(listen_host="0.0.0.0", allow_non_loopback=True, deployment_mode="gateway")
    assert cfg_gw.listen_host == "0.0.0.0"

    with pytest.raises(ValueError):
        CollectorConfig(upstream_url="http://metis.example.com")

    with pytest.raises(ValueError):
        CollectorConfig(upstream_url="https://user:pass@metis.example.com")

    cfg = CollectorConfig(upstream_url="https://metis.example.com/", data_dir=tmp_path / "col")
    assert cfg.upstream_url == "https://metis.example.com"
    assert ingest_key_prefix("mt_live_1234567890abcdef") == "mt_live_1234..."
    assert ingest_key_prefix("short") == "***"

    col_dir = tmp_path / "col_init"
    saved_cfg, token = init_collector_dir(
        col_dir,
        upstream_url="https://metis.example.com/",
        ingest_key="mt_live_secret_key_value_12345",
    )
    assert token
    assert load_config(col_dir).collector_id == saved_cfg.collector_id
    assert load_secret(saved_cfg, "ingest.key") == "mt_live_secret_key_value_12345"

    if os.name == "posix":
        assert stat.S_IMODE(col_dir.stat().st_mode) == 0o700
        for fname in ("config.json", "ingest.key", "queue.key", "control.token"):
            assert stat.S_IMODE((col_dir / fname).stat().st_mode) == 0o600

    # Optional OS keyring support
    keyring_store: dict[tuple[str, str], str] = {}
    fake_keyring = types.SimpleNamespace(
        set_password=lambda svc, acct, val: keyring_store.__setitem__((svc, acct), val),
        get_password=lambda svc, acct: keyring_store.get((svc, acct)),
    )
    monkeypatch.setitem(sys.modules, "keyring", fake_keyring)
    kr_cfg = CollectorConfig(data_dir=tmp_path / "kr", use_os_keyring=True)
    store_secret(kr_cfg, "ingest.key", "mt_live_keyring_secret")
    assert not (kr_cfg.data_dir / "ingest.key").exists()
    assert load_secret(kr_cfg, "ingest.key") == "mt_live_keyring_secret"
