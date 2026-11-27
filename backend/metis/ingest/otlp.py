from __future__ import annotations

import zlib
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from google.protobuf import json_format
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)

from metis.ingest.allowlist import (
    ALLOWED_EVENT_ATTRS,
    ALLOWED_RESOURCE_ATTRS,
    KNOWN_LOG_EVENTS,
    extract_allowed_attrs,
    sanitize_error_type,
)
from metis.models import ActivityMetric, ApiEvent, IngestItem, SeatPing, ToolEvent

DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MB


class PayloadTooLargeError(Exception):
    """Raised when raw or decompressed OTLP payload exceeds the max size limit."""


def decompress_body(
    raw_body: bytes,
    content_encoding: str | None,
    max_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> bytes:
    """Safely decompress gzip payloads with a strict decompressed size cap (anti-gzip-bomb)."""
    if len(raw_body) > max_bytes:
        raise PayloadTooLargeError(f"Request body exceeds {max_bytes} bytes")

    if not content_encoding or "gzip" not in content_encoding.lower():
        return raw_body

    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    decompressed = decompressor.decompress(raw_body, max_length=max_bytes + 1)
    if len(decompressed) > max_bytes or decompressor.unconsumed_tail:
        raise PayloadTooLargeError(f"Decompressed gzip body exceeds {max_bytes} bytes")
    tail = decompressor.flush()
    if len(decompressed) + len(tail) > max_bytes:
        raise PayloadTooLargeError(f"Decompressed gzip body exceeds {max_bytes} bytes")
    return decompressed + tail


def _ns_to_datetime(time_unix_nano: int) -> datetime:
    if not time_unix_nano or time_unix_nano <= 0:
        return datetime.now(UTC)
    return datetime.fromtimestamp(time_unix_nano / 1_000_000_000, tz=UTC)


def _to_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _to_decimal(val: Any) -> Decimal:
    if val is None:
        return Decimal(0)
    try:
        d = Decimal(str(val))
        return d if d >= 0 else Decimal(0)
    except (InvalidOperation, ValueError):
        return Decimal(0)


def _to_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
    return None


def _resolve_surface(attrs: dict[str, Any], res_attrs: dict[str, Any]) -> str:
    candidates = [
        str(attrs.get("client.surface") or ""),
        str(res_attrs.get("client.surface") or ""),
        str(attrs.get("terminal.type") or ""),
        str(res_attrs.get("terminal.type") or ""),
        str(res_attrs.get("service.name") or ""),
    ]
    joined = " ".join(candidates).lower()
    if "desktop" in joined:
        return "desktop"
    if any(ide in joined for ide in ("vscode", "jetbrains", "cursor", "ide")):
        return "ide"
    return "cli"


def _resolve_user(attrs: dict[str, Any], res_attrs: dict[str, Any]) -> tuple[str, str | None]:
    # Phase 1 uses raw user.email so we match directly against the 120-seat roster.
    email = attrs.get("user.email") or res_attrs.get("user.email")
    account_uuid = attrs.get("user.account_uuid") or res_attrs.get("user.account_uuid")
    user_id = attrs.get("user.id") or res_attrs.get("user.id")

    identifier = str(email or account_uuid or user_id or "unknown").strip().lower()
    uuid_str = str(account_uuid).strip() if account_uuid else None
    return identifier, uuid_str


def _resolve_team(
    attrs: dict[str, Any], res_attrs: dict[str, Any], default_team: str | None
) -> str:
    team = (
        attrs.get("team.name")
        or attrs.get("team")
        or res_attrs.get("team.name")
        or res_attrs.get("team")
        or res_attrs.get("department")
        or default_team
        or "Unassigned"
    )
    return str(team).strip() or "Unassigned"


def parse_otlp_logs(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
) -> list[IngestItem]:
    req = ExportLogsServiceRequest()
    if "json" in content_type.lower():
        json_format.Parse(payload.decode("utf-8"), req, ignore_unknown_fields=True)
    else:
        req.ParseFromString(payload)

    items: list[IngestItem] = []

    for resource_logs in req.resource_logs:
        res_attrs = extract_allowed_attrs(
            list(resource_logs.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )
        client_version = (
            str(res_attrs["service.version"]) if res_attrs.get("service.version") else None
        )

        for scope_logs in resource_logs.scope_logs:
            for record in scope_logs.log_records:
                attrs = extract_allowed_attrs(list(record.attributes), ALLOWED_EVENT_ATTRS)

                # Determine event name safely; never store record.body text.
                event_name = str(attrs.get("event.name") or "").strip()
                if not event_name and record.body.WhichOneof("value") == "string_value":
                    candidate = record.body.string_value.strip()
                    if candidate in KNOWN_LOG_EVENTS:
                        event_name = candidate

                if event_name not in KNOWN_LOG_EVENTS:
                    continue

                occurred_at = _ns_to_datetime(
                    record.time_unix_nano or record.observed_time_unix_nano
                )
                user_identifier, account_uuid = _resolve_user(attrs, res_attrs)
                team_name = _resolve_team(attrs, res_attrs, default_team)
                surface = _resolve_surface(attrs, res_attrs)
                session_id = str(attrs.get("session.id") or "unknown")

                if event_name == "claude_code.api_request":
                    input_tok = _to_int(attrs.get("input_tokens"))
                    output_tok = _to_int(attrs.get("output_tokens"))
                    cache_read = _to_int(
                        attrs.get("cache_read_tokens")
                        if attrs.get("cache_read_tokens") is not None
                        else attrs.get("cache_read_input_tokens")
                    )
                    cache_create = _to_int(
                        attrs.get("cache_creation_tokens")
                        if attrs.get("cache_creation_tokens") is not None
                        else attrs.get("cache_creation_input_tokens")
                    )
                    items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type="claude_code",
                            client_surface=surface,
                            client_version=client_version,
                            model=str(attrs.get("model") or "unknown"),
                            event_type="api_request",
                            input_tokens=input_tok,
                            output_tokens=output_tok,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=cache_create,
                            cost_usd=_to_decimal(attrs.get("cost_usd")),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                        )
                    )

                elif event_name == "claude_code.api_error":
                    status_code = (
                        _to_int(attrs.get("status_code"))
                        if attrs.get("status_code") is not None
                        else None
                    )
                    items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type="claude_code",
                            client_surface=surface,
                            client_version=client_version,
                            model=str(attrs.get("model") or "unknown"),
                            event_type="api_error",
                            input_tokens=0,
                            output_tokens=0,
                            cache_read_tokens=0,
                            cache_creation_tokens=0,
                            cost_usd=Decimal(0),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                            status_code=status_code,
                            error_type=sanitize_error_type(
                                attrs.get("error_type") or attrs.get("error"), status_code
                            ),
                        )
                    )

                elif event_name in ("claude_code.tool_result", "claude_code.tool_decision"):
                    decision_raw = attrs.get("decision")
                    decision = (
                        str(decision_raw).strip().lower()
                        if decision_raw is not None
                        else None
                    )
                    if decision not in ("accept", "reject", None):
                        decision = None
                    items.append(
                        ToolEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            client_surface=surface,
                            tool_name=str(attrs.get("tool_name") or "unknown")[:128],
                            decision=decision,
                            success=_to_bool(attrs.get("success")),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                        )
                    )

                elif event_name == "claude_code.user_prompt":
                    # Privacy-first: prompt content is NEVER read or stored.
                    items.append(
                        SeatPing(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                        )
                    )

    return items


METRIC_NAME_MAP = {
    "claude_code.session.count": "sessions",
    "claude_code.active_time.total": "active_time_sec",
    "claude_code.commit.count": "commits",
    "claude_code.pull_request.count": "prs",
}


def parse_otlp_metrics(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
) -> list[IngestItem]:
    req = ExportMetricsServiceRequest()
    if "json" in content_type.lower():
        json_format.Parse(payload.decode("utf-8"), req, ignore_unknown_fields=True)
    else:
        req.ParseFromString(payload)

    items: list[IngestItem] = []

    for resource_metrics in req.resource_metrics:
        res_attrs = extract_allowed_attrs(
            list(resource_metrics.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )

        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                raw_name = metric.name
                if raw_name not in METRIC_NAME_MAP and raw_name != "claude_code.lines_of_code.count":
                    continue

                data_kind = metric.WhichOneof("data")
                if data_kind == "sum":
                    data_points = metric.sum.data_points
                elif data_kind == "gauge":
                    data_points = metric.gauge.data_points
                else:
                    continue

                for dp in data_points:
                    attrs = extract_allowed_attrs(list(dp.attributes), ALLOWED_EVENT_ATTRS)
                    val_kind = dp.WhichOneof("value")
                    if val_kind == "as_int":
                        val = float(dp.as_int)
                    elif val_kind == "as_double":
                        val = float(dp.as_double)
                    else:
                        continue
                    if val <= 0:
                        continue

                    if raw_name == "claude_code.lines_of_code.count":
                        loc_type = str(attrs.get("type") or "added").lower()
                        mapped_name = "loc_removed" if loc_type == "removed" else "loc_added"
                    else:
                        mapped_name = METRIC_NAME_MAP[raw_name]

                    occurred_at = _ns_to_datetime(dp.time_unix_nano)
                    user_identifier, account_uuid = _resolve_user(attrs, res_attrs)
                    team_name = _resolve_team(attrs, res_attrs, default_team)
                    surface = _resolve_surface(attrs, res_attrs)
                    session_id = str(attrs["session.id"]) if attrs.get("session.id") else None

                    items.append(
                        ActivityMetric(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            client_surface=surface,
                            metric_name=mapped_name,
                            value=val,
                        )
                    )

    return items
