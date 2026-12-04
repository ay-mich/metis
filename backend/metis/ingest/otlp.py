from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import zlib
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.metrics.v1.metrics_pb2 import AggregationTemporality
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status

from metis.config import settings
from metis.ingest.allowlist import (
    ALLOWED_EVENT_ATTRS,
    ALLOWED_RESOURCE_ATTRS,
    KNOWN_LOG_EVENTS,
    REDACTED_CREDENTIAL_MARKER,
    any_value_to_python,
    extract_allowed_attrs,
    redact_credential_text,
    safe_metadata_text,
    sanitize_error_type,
)
from metis.ingest.genai_metrics import (
    CODEX_DIAGNOSTIC_METRICS,
    GAUGE_METRICS,
    LATENCY_TYPES,
    MODEL_OPERATIONS,
    RUN_DISTRIBUTIONS,
    SCORE_METRICS,
    SUPPORTED_METRICS,
    TRACE_METRICS,
    VSCODE_PROGRESS_SPAN,
    make_metric_point,
    metric_type,
)
from metis.models import (
    ActivityMetric,
    ApiEvent,
    ContentCapture,
    GenAiMetricPoint,
    IngestItem,
    SchemaObservation,
    SeatPing,
    ToolEvent,
)

DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MB
_MAX_CAPTURE_FIELD_CHARS = 16_384
_MAX_CAPTURE_FIELD_BYTES = 32_768
_PROMPT_ATTR_KEYS = ("prompt", "user.prompt", "gen_ai.prompt", "gen_ai.input.messages", "input", "input.value")
_RESPONSE_ATTR_KEYS = ("assistant_response", "gen_ai.completion", "gen_ai.output.messages", "output", "output.value")
_TOOL_ARG_ATTR_KEYS = ("tool_parameters", "function_args", "arguments", "gen_ai.tool.call.arguments")
_PROMPT_LOG_AGENTS = {
    "claude_code.user_prompt": "claude_code",
    "codex.user_prompt": "codex",
    "gemini_cli.user_prompt": "gemini_cli",
    "opencode.user_prompt": "opencode",
}
_USER_PROMPT_LOG_EVENTS = frozenset((*_PROMPT_LOG_AGENTS, "user_prompt"))
_IDE_AGENTS = frozenset({"github_copilot", "cursor", "cline"})
_OPENCODE_LOG_EVENTS = frozenset({
    "api_request", "api_error", "tool_result", "tool_decision", "user_prompt",
    "session.error", "commit", "session.created", "session.idle",
})


class PayloadTooLargeError(Exception):
    """Raised when raw or decompressed OTLP payload exceeds the max size limit."""


class UnsupportedContentEncodingError(ValueError):
    """Raised when OTLP Content-Encoding is not identity or gzip."""


class InvalidGzipPayloadError(ValueError):
    """Raised when an OTLP gzip payload is corrupt, truncated, or has trailing data."""


class InvalidEventTimestampError(ValueError):
    """Raised when an OTLP event timestamp is unrepresentable or outside the allowed window."""


def decompress_body(
    raw_body: bytes,
    content_encoding: str | None,
    max_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> bytes:
    """Safely decompress gzip payloads with a strict decompressed size cap (anti-gzip-bomb)."""
    if len(raw_body) > max_bytes:
        raise PayloadTooLargeError(f"Request body exceeds {max_bytes} bytes")

    encoding = (content_encoding or "identity").strip().lower()
    if encoding == "identity":
        return raw_body
    if encoding != "gzip":
        raise UnsupportedContentEncodingError("Unsupported OTLP content encoding")

    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        decompressed = decompressor.decompress(raw_body, max_length=max_bytes + 1)
    except zlib.error as exc:
        raise InvalidGzipPayloadError("Corrupt OTLP gzip payload") from exc
    if len(decompressed) > max_bytes or decompressor.unconsumed_tail:
        raise PayloadTooLargeError(f"Decompressed gzip body exceeds {max_bytes} bytes")
    if not decompressor.eof or decompressor.unused_data:
        raise InvalidGzipPayloadError("Incomplete or trailing data in OTLP gzip payload")
    return decompressed


def _consume_event_budget(remaining: int, count: int) -> int:
    if count > remaining:
        raise PayloadTooLargeError("OTLP batch exceeds the maximum number of records")
    return remaining - count


def event_time_window(now: datetime) -> tuple[datetime, datetime]:
    return (
        now - timedelta(days=settings.ingest_max_event_age_days),
        now + timedelta(seconds=settings.ingest_max_event_future_seconds),
    )


def _ns_to_datetime(time_unix_nano: int) -> datetime:
    if not time_unix_nano or time_unix_nano <= 0:
        return datetime.now(UTC)
    try:
        return datetime.fromtimestamp(time_unix_nano / 1_000_000_000, tz=UTC)
    except (ValueError, OverflowError, OSError):
        raise InvalidEventTimestampError("Invalid OTLP event timestamp") from None


_MAX_INT32 = 2_147_483_647


def _to_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        n = val if isinstance(val, int) else Decimal(str(val))
        return int(n) if 0 <= n <= _MAX_INT32 else default
    except (InvalidOperation, OverflowError, TypeError, ValueError):
        return default


def _to_decimal(val: Any) -> Decimal | None:
    if val is None:
        return None
    try:
        d = Decimal(str(val))
        return d if d.is_finite() and 0 <= d < Decimal("999999.9999995") else None
    except (InvalidOperation, ValueError):
        return None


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


def _first_non_none(*values: Any) -> Any:
    for v in values:
        if v is not None:
            return v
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
    if "desktop" in joined or "chatgpt" in joined:
        return "desktop"
    if any(ide in joined for ide in ("vscode", "jetbrains", "cursor", "copilot", "cline", "ide")):
        return "ide"
    if "openrouter" in joined:
        return "api"
    return "cli"


def _resolve_user(attrs: dict[str, Any], res_attrs: dict[str, Any]) -> tuple[str, str | None]:
    # Phase 1 uses raw user.email so we match directly against the seat roster.
    email = attrs.get("user.email") or res_attrs.get("user.email")
    account_uuid = (
        attrs.get("user.account_uuid")
        or res_attrs.get("user.account_uuid")
        or attrs.get("user.account_id")
        or res_attrs.get("user.account_id")
        or attrs.get("account_id")
        or res_attrs.get("account_id")
    )
    user_id = (
        attrs.get("user.id")
        or res_attrs.get("user.id")
        or attrs.get("enduser.id")
        or res_attrs.get("enduser.id")
        or attrs.get("openrouter.user_id")
        or attrs.get("installation.id")
        or res_attrs.get("installation.id")
    )

    identifier = str(email or account_uuid or user_id or "unknown").strip().lower()[:256]
    uuid_str = str(account_uuid).strip()[:256] if account_uuid else None
    return identifier or "unknown", uuid_str or None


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
    return (str(team).strip() or "Unassigned")[:120]


def _resolve_session(attrs: dict[str, Any], fallback: str = "unknown") -> str:
    sid = (
        attrs.get("session.id")
        or attrs.get("sessionId")
        or attrs.get("conversation.id")
        or attrs.get("conversation_id")
        or attrs.get("gen_ai.conversation.id")
    )
    return (str(sid).strip() if sid else fallback)[:256]


def _normalize_decision(raw: Any) -> str | None:
    if raw is None:
        return None
    val = str(raw).strip().lower()
    if val in ("accept", "accepted", "approve", "approved", "approved_for_session", "modify"):
        return "accept"
    if val in ("reject", "rejected", "deny", "denied", "abort", "aborted"):
        return "reject"
    return None


def _resolve_client_version(res_attrs: dict[str, Any]) -> str | None:
    ver = (
        res_attrs.get("service.version")
        or res_attrs.get("app.version")
        or res_attrs.get("codex_version")
    )
    return str(ver).strip()[:64] if ver else None


def _log_output_tokens(
    attrs: dict[str, Any], reasoning: int, *native_fields: str, split_native: bool = False,
) -> int:
    native = _first_non_none(*(attrs.get(field) for field in native_fields))
    conventional = _first_non_none(attrs.get("gen_ai.usage.output_tokens"), attrs.get("gen_ai.usage.completion_tokens"))
    if native is None and conventional is not None:
        # The GenAI output total already includes reasoning.
        return _to_int(conventional)
    return min(_MAX_INT32, _to_int(native) + (reasoning if split_native else 0))


def _resolve_model(attrs: dict[str, Any]) -> str:
    model = (
        attrs.get("model")
        or attrs.get("gen_ai.response.model")
        or attrs.get("gen_ai.request.model")
    )
    return (str(model).strip() if model else "unknown")[:128]


def _resolve_status_code(attrs: dict[str, Any]) -> int | None:
    raw = _first_non_none(attrs.get("status_code"), attrs.get("http.response.status_code"))
    if raw is None:
        return None
    code = _to_int(raw)
    return code if 100 <= code <= 599 else None


def _resolve_error_raw(attrs: dict[str, Any]) -> Any:
    return (
        attrs.get("error_type")
        or attrs.get("error.type")
        or attrs.get("error")
        or attrs.get("error.message")
    )


def _resolve_trace_agent_type(
    attrs: dict[str, Any], res_attrs: dict[str, Any], *, fallback: str = "openrouter",
) -> str:
    # Check explicit coding agent service.name first so an agent calling models via
    # OpenRouter (e.g. OpenCode -> OpenRouter) is attributed to the coding agent.
    svc = str(res_attrs.get("service.name") or "").lower()
    if "opencode" in svc:
        return "opencode"
    if "copilot" in svc or "vscode" in svc:
        return "github_copilot"
    if "cursor" in svc:
        return "cursor"
    if "cline" in svc:
        return "cline"
    if "codex" in svc:
        return "codex"
    if "gemini" in svc or "antigravity" in svc or svc == "agy":
        return "gemini_cli"
    if "claude" in svc:
        return "claude_code"

    hints = " ".join(
        str(v or "")
        for v in (
            svc,
            attrs.get("gen_ai.system"),
            res_attrs.get("gen_ai.system"),
            attrs.get("gen_ai.provider.name"),
            res_attrs.get("gen_ai.provider.name"),
        )
    ).lower()
    if "opencode" in hints:
        return "opencode"
    if "copilot" in hints or "vscode" in hints:
        return "github_copilot"
    if "cursor" in hints:
        return "cursor"
    if "cline" in hints:
        return "cline"
    if "codex" in hints:
        return "codex"
    if "gemini" in hints or "antigravity" in hints:
        return "gemini_cli"
    if "claude" in hints:
        return "claude_code"
    if (
        "openrouter" in hints
        or attrs.get("openrouter.cost") is not None
        or attrs.get("openrouter.user_id") is not None
    ):
        return "openrouter"
    return fallback


def _extract_raw_attr_text(kv_list: Any, candidate_keys: tuple[str, ...]) -> str | None:
    """Extract first non-empty string/JSON representation for opt-in content capture."""
    by_key: dict[str, str] = {}
    for kv in kv_list:
        if kv.key not in candidate_keys or kv.key in by_key:
            continue
        kind = kv.value.WhichOneof("value")
        if kind == "string_value":
            text = kv.value.string_value
        elif kind in ("array_value", "kvlist_value"):
            text = json_format.MessageToJson(kv.value, indent=None)
        else:
            scalar = any_value_to_python(kv.value)
            text = str(scalar) if scalar is not None else ""
        stripped = text.strip()
        if stripped:
            by_key[kv.key] = stripped
    for key in candidate_keys:
        if key in by_key:
            return by_key[key]
    return None


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate text to at most max_bytes in UTF-8 without splitting multibyte chars."""
    encoded = text.encode("utf-8", errors="replace")
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def clean_capture_field(value: str | None) -> tuple[str | None, bool]:
    if not value:
        return None, False
    # PostgreSQL text cannot store NUL. Remove it before scanning for credentials.
    value = value.replace("\x00", "")
    redacted = redact_credential_text(value)
    sensitive = redacted != value or REDACTED_CREDENTIAL_MARKER in redacted
    bounded = _truncate_utf8(redacted[:_MAX_CAPTURE_FIELD_CHARS], _MAX_CAPTURE_FIELD_BYTES)
    if sensitive and len(bounded) < len(redacted):
        marker_start = redacted.rfind(
            REDACTED_CREDENTIAL_MARKER, 0, len(bounded) + len(REDACTED_CREDENTIAL_MARKER) - 1
        )
        if 0 <= marker_start < len(bounded) < marker_start + len(REDACTED_CREDENTIAL_MARKER):
            bounded = bounded[:marker_start]
    return bounded.strip() or None, sensitive


def _extract_content_capture(
    *,
    org_id: UUID,
    occurred_at: datetime,
    session_id: str,
    user_identifier: str,
    team_name: str,
    agent_type: str,
    model: str,
    tool_name: str | None,
    kv_list: Any,
    body_text: str | None = None,
    event_id: bytes | None = None,
) -> ContentCapture | None:
    prompt_text = _extract_raw_attr_text(kv_list, _PROMPT_ATTR_KEYS)
    if not prompt_text and body_text:
        stripped_body = body_text.strip()
        if stripped_body and stripped_body not in _USER_PROMPT_LOG_EVENTS:
            prompt_text = stripped_body
    prompt_text, sensitive_prompt = clean_capture_field(prompt_text)
    response_text, sensitive_response = clean_capture_field(_extract_raw_attr_text(kv_list, _RESPONSE_ATTR_KEYS))
    tool_arguments, sensitive_arguments = clean_capture_field(_extract_raw_attr_text(kv_list, _TOOL_ARG_ATTR_KEYS))
    if not (prompt_text or response_text or tool_arguments):
        return None
    if tool_arguments:
        capture_type = "tool_call"
    elif prompt_text and response_text:
        capture_type = "exchange"
    elif prompt_text:
        capture_type = "prompt"
    else:
        capture_type = "response"
    content_bytes = sum(
        len(part.encode("utf-8"))
        for part in (prompt_text, response_text, tool_arguments)
        if part
    )
    return ContentCapture(
        org_id=org_id,
        occurred_at=occurred_at,
        session_id=session_id,
        user_identifier=user_identifier,
        team_name=team_name,
        agent_type=agent_type,
        model=model,
        capture_type=capture_type,
        tool_name=tool_name,
        prompt_text=prompt_text,
        response_text=response_text,
        tool_arguments=tool_arguments,
        content_bytes=content_bytes,
        event_id=event_id,
        has_sensitive_pattern=sensitive_prompt or sensitive_response or sensitive_arguments,
    )


class _SourceItems(list[IngestItem]):
    """Track which OTLP record produced each normalized item."""

    def __init__(self) -> None:
        super().__init__()
        self.source = -1
        self.source_indexes: list[int] = []
        self.fallbacks: list[tuple[IngestItem, bytes]] = []

    def append(self, item: IngestItem) -> None:
        super().append(item)
        self.source_indexes.append(self.source)

    def finalize_fallback_identities(self) -> None:
        if not self.fallbacks:
            return
        # A timestamp and normalized fields are evidence of a retry in the same export,
        # but two records in that export can legitimately have identical metadata.
        # Keep capture fingerprints apart so capture consent cannot change usage IDs.
        usage_signatures: list[bytes] = []
        capture_signatures: list[bytes] = []
        for item in self:
            if item.event_id is not None:
                signatures = capture_signatures if isinstance(item, ContentCapture) else usage_signatures
                signatures.append(item.event_id)
        for item, identity in self.fallbacks:
            signatures = capture_signatures if isinstance(item, ContentCapture) else usage_signatures
            signatures.append(identity)
        usage_export = hashlib.sha256(b"".join(sorted(usage_signatures))).digest()
        capture_export = hashlib.sha256(b"".join(sorted(capture_signatures))).digest()
        occurrences: Counter[tuple[bytes, bytes]] = Counter()
        for item, identity in self.fallbacks:
            export = capture_export if isinstance(item, ContentCapture) else usage_export
            key = (export, identity)
            occurrences[key] += 1
            item.event_id = hashlib.sha256(
                b"otlp-export-fallback:" + export + identity + occurrences[key].to_bytes(8, "big")
            ).digest()
        self.fallbacks.clear()


def parse_otlp_logs(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
    *,
    observations: list[SchemaObservation] | None = None,
    capture_content: bool = False,
) -> _SourceItems:
    req = ExportLogsServiceRequest()
    if "json" in content_type.lower():
        json_format.Parse(payload.decode("utf-8"), req, ignore_unknown_fields=True)
    else:
        req.ParseFromString(payload)

    items = _SourceItems()
    remaining = _consume_event_budget(settings.ingest_max_events_per_request, len(req.resource_logs))

    for resource_logs in req.resource_logs:
        res_attrs = extract_allowed_attrs(
            list(resource_logs.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )
        client_version = _resolve_client_version(res_attrs)

        remaining = _consume_event_budget(remaining, len(resource_logs.scope_logs))
        for scope_logs in resource_logs.scope_logs:
            exporter = json.dumps(
                (res_attrs, safe_metadata_text(scope_logs.scope.name), safe_metadata_text(scope_logs.scope.version)),
                sort_keys=True, separators=(",", ":"),
            )
            remaining = _consume_event_budget(remaining, len(scope_logs.log_records))
            for record in scope_logs.log_records:
                items.source += 1
                attrs = extract_allowed_attrs(list(record.attributes), ALLOWED_EVENT_ATTRS)

                # Determine event name safely; record.body is only read for prompt capture
                # when capture_content=True and the body is not a literal event name.
                event_name = str(attrs.get("event.name") or "").strip()
                if not event_name and record.body.WhichOneof("value") == "string_value":
                    candidate = record.body.string_value.strip()
                    if candidate in KNOWN_LOG_EVENTS:
                        event_name = candidate

                if event_name not in KNOWN_LOG_EVENTS:
                    if event_name and observations is not None and len(observations) < 100:
                        observations.append(SchemaObservation(
                            org_id=org_id, signal="logs", item_name="other", status="unmapped",
                            agent_type=_resolve_trace_agent_type(attrs, res_attrs, fallback="unknown"),
                        ))
                    continue

                occurred_at = _ns_to_datetime(
                    record.time_unix_nano or record.observed_time_unix_nano
                )
                user_identifier, account_uuid = _resolve_user(attrs, res_attrs)
                team_name = _resolve_team(attrs, res_attrs, default_team)
                surface = _resolve_surface(attrs, res_attrs)
                session_id = _resolve_session(attrs)

                fallback_agent = "opencode" if event_name in _OPENCODE_LOG_EVENTS else "unknown"
                log_agent = _PROMPT_LOG_AGENTS.get(event_name) or _resolve_trace_agent_type(
                    attrs, res_attrs, fallback=fallback_agent,
                )
                first_item = len(items)

                # ── 1. Claude Code (CLI & Desktop) ────────────────────────────
                if event_name == "claude_code.api_request":
                    input_tok = _to_int(attrs.get("input_tokens"))
                    output_tok = _to_int(attrs.get("output_tokens"))
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cache_read_tokens"),
                            attrs.get("cache_read_input_tokens"),
                            attrs.get("gen_ai.usage.cache_read_input_tokens"),
                            attrs.get("gen_ai.usage.cache_read.input_tokens"),
                        )
                    )
                    cache_create = _to_int(
                        _first_non_none(
                            attrs.get("cache_creation_tokens"),
                            attrs.get("cache_creation_input_tokens"),
                            attrs.get("gen_ai.usage.cache_creation_input_tokens"),
                            attrs.get("gen_ai.usage.cache_creation.input_tokens"),
                        )
                    )
                    reasoning_tok = _to_int(
                        _first_non_none(
                            attrs.get("reasoning_tokens"),
                            attrs.get("reasoning_token_count"),
                            attrs.get("thoughts_token_count"),
                            attrs.get("gen_ai.usage.reasoning_tokens"),
                            attrs.get("gen_ai.usage.reasoning.output_tokens"),
                        )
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
                            model=_resolve_model(attrs),
                            event_type="api_request",
                            input_tokens=input_tok,
                            output_tokens=output_tok,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=cache_create,
                            cost_usd=_to_decimal(attrs.get("cost_usd")),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                            reasoning_tokens=reasoning_tok,
                        )
                    )

                elif event_name == "claude_code.api_error":
                    status_code = _resolve_status_code(attrs)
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
                            model=_resolve_model(attrs),
                            event_type="api_error",
                            input_tokens=0,
                            output_tokens=0,
                            cache_read_tokens=0,
                            cache_creation_tokens=0,
                            cost_usd=None,
                            duration_ms=_to_int(attrs.get("duration_ms")),
                            status_code=status_code,
                            error_type=sanitize_error_type(_resolve_error_raw(attrs), status_code),
                        )
                    )

                elif event_name in ("claude_code.tool_result", "claude_code.tool_decision"):
                    items.append(
                        ToolEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type="claude_code",
                            client_surface=surface,
                            tool_name=str(attrs.get("tool_name") or "unknown")[:128],
                            decision=_normalize_decision(attrs.get("decision")),
                            success=_to_bool(attrs.get("success")),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                        )
                    )

                elif event_name == "claude_code.user_prompt":
                    # Privacy-first by default: only capture prompt text below if capture_content=True.
                    items.append(
                        SeatPing(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                        )
                    )

                # ── 2. OpenAI Codex (CLI & Desktop local runs) ────────────────
                elif event_name in ("codex.sse_event", "codex.api_request"):
                    status_code = _resolve_status_code(attrs)
                    err_raw = _resolve_error_raw(attrs)
                    is_error = (status_code is not None and status_code >= 400) or (
                        err_raw is not None and str(err_raw).strip() != ""
                    )

                    input_tok = _to_int(
                        _first_non_none(
                            attrs.get("input_token_count"),
                            attrs.get("input_tokens"),
                            attrs.get("gen_ai.usage.input_tokens"),
                        )
                    )
                    reasoning_tok = _to_int(
                        _first_non_none(
                            attrs.get("reasoning_token_count"),
                            attrs.get("reasoning_tokens"),
                            attrs.get("gen_ai.usage.reasoning_tokens"),
                            attrs.get("gen_ai.usage.reasoning.output_tokens"),
                        )
                    )
                    output_tok = _log_output_tokens(
                        attrs, reasoning_tok, "output_token_count", "output_tokens", split_native=True,
                    )
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cached_token_count"),
                            attrs.get("cache_read_tokens"),
                            attrs.get("gen_ai.usage.cache_read_input_tokens"),
                            attrs.get("gen_ai.usage.cache_read.input_tokens"),
                            attrs.get("gen_ai.usage.cached_tokens"),
                            attrs.get("usage.cached_tokens"),
                        )
                    )
                    cache_create = _to_int(attrs.get("gen_ai.usage.cache_creation.input_tokens"))
                    # OpenAI/Codex reports input_token_count inclusive of cached tokens.
                    # Normalize to uncached input tokens so cache-hit and cost math match
                    # Metis's uncached-input convention without double-counting cached reads.
                    uncached_input = max(0, input_tok - cache_read - cache_create)
                    duration_ms = _to_int(
                        _first_non_none(
                            attrs.get("duration_ms"),
                            attrs.get("latency_ms"),
                            attrs.get("response_time_ms"),
                            attrs.get("duration"),
                        )
                    )
                    if duration_ms <= 0 and attrs.get("http.server.request.duration") is not None:
                        try:
                            seconds = float(attrs["http.server.request.duration"])
                            if math.isfinite(seconds) and seconds > 0:
                                duration_ms = int(min(_MAX_INT32, seconds * 1000))
                        except (ValueError, TypeError, OverflowError):
                            duration_ms = 0
                    has_tokens = (uncached_input + output_tok + cache_read + cache_create) > 0

                    if is_error:
                        items.append(
                            ApiEvent(
                                org_id=org_id,
                                occurred_at=occurred_at,
                                session_id=session_id,
                                user_identifier=user_identifier,
                                account_uuid=account_uuid,
                                team_name=team_name,
                                agent_type="codex",
                                client_surface=surface,
                                client_version=client_version,
                                model=_resolve_model(attrs),
                                event_type="api_error",
                                input_tokens=0,
                                output_tokens=0,
                                cache_read_tokens=0,
                                cache_creation_tokens=0,
                                cost_usd=None,
                                duration_ms=duration_ms,
                                status_code=status_code,
                                error_type=sanitize_error_type(err_raw, status_code),
                            )
                        )
                    elif has_tokens:
                        # Only record token-bearing completion events so codex.api_request +
                        # codex.sse_event for the same turn are not double-counted.
                        items.append(
                            ApiEvent(
                                org_id=org_id,
                                occurred_at=occurred_at,
                                session_id=session_id,
                                user_identifier=user_identifier,
                                account_uuid=account_uuid,
                                team_name=team_name,
                                agent_type="codex",
                                client_surface=surface,
                                client_version=client_version,
                                model=_resolve_model(attrs),
                                event_type="api_request",
                                input_tokens=uncached_input,
                                output_tokens=output_tok,
                                cache_read_tokens=cache_read,
                                cache_creation_tokens=cache_create,
                                cost_usd=_to_decimal(
                                    _first_non_none(
                                        attrs.get("cost_usd"),
                                        attrs.get("gen_ai.usage.cost"),
                                    )
                                ),
                                duration_ms=duration_ms,
                                reasoning_tokens=reasoning_tok,
                            )
                        )

                elif event_name in ("codex.tool_decision", "codex.tool_result"):
                    tool_name = str(
                        attrs.get("tool_name") or attrs.get("function_name") or "unknown"
                    )[:128]
                    items.append(
                        ToolEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type="codex",
                            client_surface=surface,
                            tool_name=tool_name,
                            decision=_normalize_decision(attrs.get("decision")),
                            success=_to_bool(attrs.get("success")),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                        )
                    )

                elif event_name in ("codex.user_prompt", "codex.conversation_starts"):
                    items.append(
                        SeatPing(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                        )
                    )

                # ── 3. Google Gemini CLI & Antigravity (AGY) ──────────────────
                elif event_name in (
                    "gemini_cli.api_response",
                    "gemini_cli.api_request",
                    "agy.api_invocation",
                ):
                    input_tok = _to_int(
                        _first_non_none(
                            attrs.get("input_token_count"),
                            attrs.get("input_tokens"),
                            attrs.get("prompt_token_count"),
                            attrs.get("prompt_tokens"),
                            attrs.get("usage.input_tokens"),
                            attrs.get("gen_ai.usage.input_tokens"),
                            attrs.get("gen_ai.usage.prompt_tokens"),
                        )
                    )
                    thoughts_tok = _to_int(
                        _first_non_none(
                            attrs.get("thoughts_token_count"),
                            attrs.get("reasoning_tokens"),
                            attrs.get("reasoning_token_count"),
                            attrs.get("gen_ai.usage.reasoning_tokens"),
                            attrs.get("gen_ai.usage.reasoning.output_tokens"),
                        )
                    )
                    output_tok = _log_output_tokens(
                        attrs, thoughts_tok, "output_token_count", "output_tokens", "candidates_token_count",
                        "completion_tokens", "usage.output_tokens", split_native=True,
                    )
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cached_content_token_count"),
                            attrs.get("cached_token_count"),
                            attrs.get("cache_read_tokens"),
                            attrs.get("usage.cached_tokens"),
                            attrs.get("gen_ai.usage.cache_read_input_tokens"),
                            attrs.get("gen_ai.usage.cache_read.input_tokens"),
                            attrs.get("gen_ai.usage.cached_tokens"),
                        )
                    )
                    cache_create = _to_int(attrs.get("gen_ai.usage.cache_creation.input_tokens"))
                    uncached_input = max(0, input_tok - cache_read - cache_create)
                    duration_ms = _to_int(
                        _first_non_none(
                            attrs.get("duration_ms"),
                            attrs.get("latency_ms"),
                            attrs.get("response_time_ms"),
                            attrs.get("duration"),
                        )
                    )
                    # Skip bare gemini_cli.api_request logs that carry no token counts
                    # (gemini_cli.api_response carries the actual usage).
                    if event_name == "gemini_cli.api_request" and (
                        uncached_input + output_tok + cache_read + cache_create
                    ) == 0:
                        continue
                    if (
                        event_name == "agy.api_invocation" and observations is not None
                        and len(observations) < 100
                    ):
                        if input_tok + output_tok + cache_read == 0:
                            observations.append(SchemaObservation(
                                org_id=org_id, signal="logs", item_name=event_name,
                                status="zero_token_event", agent_type="gemini_cli",
                            ))
                        if duration_ms == 0 and len(observations) < 100:
                            observations.append(SchemaObservation(
                                org_id=org_id, signal="logs", item_name=event_name,
                                status="zero_duration_event", agent_type="gemini_cli",
                            ))

                    items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type="gemini_cli",
                            client_surface=surface,
                            client_version=client_version,
                            model=_resolve_model(attrs),
                            event_type="api_request",
                            input_tokens=uncached_input,
                            output_tokens=output_tok,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=cache_create,
                            cost_usd=_to_decimal(
                                _first_non_none(
                                    attrs.get("cost_usd"),
                                    attrs.get("gen_ai.usage.cost"),
                                )
                            ),
                            duration_ms=duration_ms,
                            reasoning_tokens=thoughts_tok,
                        )
                    )

                elif event_name == "gemini_cli.api_error":
                    status_code = _resolve_status_code(attrs)
                    items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type="gemini_cli",
                            client_surface=surface,
                            client_version=client_version,
                            model=_resolve_model(attrs),
                            event_type="api_error",
                            input_tokens=0,
                            output_tokens=0,
                            cache_read_tokens=0,
                            cache_creation_tokens=0,
                            cost_usd=None,
                            duration_ms=_to_int(attrs.get("duration_ms")),
                            status_code=status_code,
                            error_type=sanitize_error_type(_resolve_error_raw(attrs), status_code),
                        )
                    )

                elif event_name in ("agy.run_ended", "gemini_cli.agent.recovery_attempt") or (
                    event_name in ("session.error", "commit", "session.idle")
                    and log_agent == "opencode"
                ):
                    reason = attrs.get("termination_reason")
                    kind = TRACE_METRICS[event_name]
                    if event_name == "agy.run_ended":
                        kind = {"model_stop": "desktop_runs_completed", "error": "desktop_runs_failed",
                                "max_steps_exceeded": "desktop_runs_limited"}.get(str(reason), kind)
                    elif event_name == "gemini_cli.agent.recovery_attempt":
                        kind = {True: "gemini_recoveries_succeeded", False: "gemini_recoveries_failed"}.get(
                            _to_bool(attrs.get("success")), kind,
                        )
                    timestamp = record.time_unix_nano or record.observed_time_unix_nano
                    opencode_event = event_name in ("session.error", "commit", "session.idle")
                    values: list[tuple[str, float | None]] = [(kind, 1)]
                    if event_name == "session.idle":
                        items.append(SeatPing(org_id, occurred_at, user_identifier, account_uuid, team_name))
                        values = [
                            (kind, _nonnegative_numeric(attrs.get("total_messages"))),
                            ("session_tokens", _nonnegative_numeric(attrs.get("total_tokens"))),
                            ("reported_session_cost_usd", _nonnegative_numeric(attrs.get("total_cost_usd"))),
                        ]
                    for metric_name, amount in values:
                        if amount is None:
                            continue
                        item = make_metric_point(
                            org_id=org_id, occurred_at=occurred_at, started_at=occurred_at, end_ns=timestamp,
                            start_ns=timestamp, agent="opencode" if opencode_event else "gemini_cli",
                            team=team_name, model=_resolve_model(attrs), metric_name=metric_name, raw_name=event_name,
                            identity=(session_id, user_identifier, str(attrs.get("log.record.uid") or "")),
                            cumulative=False, total=amount, bounds=(), buckets=(1,) if event_name == "session.idle" else (),
                        )
                        if item is not None:
                            items.append(item)

                elif event_name in ("gemini_cli.tool_call", "agy.tool_call"):
                    tool_name = str(
                        attrs.get("function_name") or attrs.get("tool_name") or "unknown"
                    )[:128]
                    items.append(
                        ToolEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type="gemini_cli",
                            client_surface=surface,
                            tool_name=tool_name,
                            decision=_normalize_decision(attrs.get("decision")),
                            success=_to_bool(attrs.get("success")),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                        )
                    )

                elif event_name in (
                    "gemini_cli.user_prompt",
                    "gemini_cli.config",
                    "agy.session_start",
                ):
                    items.append(
                        SeatPing(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                        )
                    )

                # ── 4. VS Code Copilot, OpenCode, Cursor & Cline ──────────────
                elif event_name in (
                    "github.copilot.api_request",
                    "opencode.api_request",
                    "api_request",
                    "cursor.api_request",
                    "cline.api_request",
                ):
                    agent_map = {
                        "github.copilot.api_request": "github_copilot",
                        "opencode.api_request": "opencode",
                        "api_request": log_agent,
                        "cursor.api_request": "cursor",
                        "cline.api_request": "cline",
                    }
                    native_input = _first_non_none(attrs.get("input_tokens"), attrs.get("input_token_count"))
                    input_tok = _to_int(_first_non_none(
                        native_input, attrs.get("gen_ai.usage.input_tokens"), attrs.get("gen_ai.usage.prompt_tokens"),
                    ))
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cache_read_tokens"),
                            attrs.get("cache_read_input_tokens"),
                            attrs.get("cached_token_count"),
                            attrs.get("gen_ai.usage.cache_read_input_tokens"),
                            attrs.get("gen_ai.usage.cache_read.input_tokens"),
                            attrs.get("gen_ai.usage.cached_tokens"),
                        )
                    )
                    cache_create = _to_int(
                        _first_non_none(
                            attrs.get("cache_creation_tokens"),
                            attrs.get("cache_creation_input_tokens"),
                            attrs.get("gen_ai.usage.cache_creation_input_tokens"),
                            attrs.get("gen_ai.usage.cache_creation.input_tokens"),
                        )
                    )
                    reasoning_tok = _to_int(
                        _first_non_none(
                            attrs.get("reasoning_tokens"),
                            attrs.get("reasoning_token_count"),
                            attrs.get("thoughts_token_count"),
                            attrs.get("gen_ai.usage.reasoning_tokens"),
                            attrs.get("gen_ai.usage.reasoning.output_tokens"),
                        )
                    )
                    if native_input is None and (
                        attrs.get("gen_ai.usage.cache_read.input_tokens") is not None
                        or attrs.get("gen_ai.usage.cache_creation.input_tokens") is not None
                    ):
                        input_tok = max(0, input_tok - cache_read - cache_create)
                    output_tok = _log_output_tokens(
                        attrs, reasoning_tok, "output_tokens", "output_token_count",
                        split_native=event_name == "api_request" and log_agent == "opencode",
                    )
                    items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type=agent_map[event_name],
                            client_surface=(
                                "ide"
                                if agent_map[event_name] in _IDE_AGENTS
                                else surface
                            ),
                            client_version=client_version,
                            model=_resolve_model(attrs),
                            event_type="api_request",
                            input_tokens=input_tok,
                            output_tokens=output_tok,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=cache_create,
                            cost_usd=_to_decimal(
                                _first_non_none(
                                    attrs.get("cost_usd"),
                                    attrs.get("gen_ai.usage.cost"),
                                )
                            ),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                            reasoning_tokens=reasoning_tok,
                        )
                    )

                elif event_name in (
                    "github.copilot.api_error",
                    "opencode.api_error",
                    "api_error",
                    "cursor.api_error",
                    "cline.api_error",
                ):
                    err_agent_map = {
                        "github.copilot.api_error": "github_copilot",
                        "opencode.api_error": "opencode",
                        "api_error": log_agent,
                        "cursor.api_error": "cursor",
                        "cline.api_error": "cline",
                    }
                    status_code = _resolve_status_code(attrs)
                    items.append(
                        ApiEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type=err_agent_map[event_name],
                            client_surface=(
                                "ide"
                                if err_agent_map[event_name] in _IDE_AGENTS
                                else surface
                            ),
                            client_version=client_version,
                            model=_resolve_model(attrs),
                            event_type="api_error",
                            input_tokens=0,
                            output_tokens=0,
                            cache_read_tokens=0,
                            cache_creation_tokens=0,
                            cost_usd=None,
                            duration_ms=_to_int(attrs.get("duration_ms")),
                            status_code=status_code,
                            error_type=sanitize_error_type(_resolve_error_raw(attrs), status_code),
                        )
                    )

                elif event_name in (
                    "github.copilot.tool_call",
                    "opencode.tool_call",
                    "opencode.tool_result",
                    "tool_result",
                    "tool_decision",
                    "cursor.tool_call",
                    "cursor.tool_result",
                    "cline.tool_call",
                    "cline.tool_result",
                ):
                    tool_agent_map = {
                        "github.copilot.tool_call": "github_copilot",
                        "opencode.tool_call": "opencode",
                        "opencode.tool_result": "opencode",
                        "tool_result": log_agent,
                        "tool_decision": log_agent,
                        "cursor.tool_call": "cursor",
                        "cursor.tool_result": "cursor",
                        "cline.tool_call": "cline",
                        "cline.tool_result": "cline",
                    }
                    tool_name = str(
                        attrs.get("tool_name") or attrs.get("function_name") or "unknown"
                    )[:128]
                    items.append(
                        ToolEvent(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            session_id=session_id,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                            agent_type=tool_agent_map[event_name],
                            client_surface="ide" if tool_agent_map[event_name] in _IDE_AGENTS else surface,
                            tool_name=tool_name,
                            decision=_normalize_decision(attrs.get("decision")),
                            success=_to_bool(attrs.get("success")),
                            duration_ms=_to_int(attrs.get("duration_ms")),
                        )
                    )

                elif event_name in (
                    "github.copilot.user_feedback",
                    "opencode.user_prompt",
                    "user_prompt",
                    "session.created",
                    "session.idle",
                    "cursor.agent_session",
                    "cline.task_started",
                ):
                    items.append(
                        SeatPing(
                            org_id=org_id,
                            occurred_at=occurred_at,
                            user_identifier=user_identifier,
                            account_uuid=account_uuid,
                            team_name=team_name,
                        )
                    )

                if capture_content:
                    emitted_slice = items[first_item:]
                    capture_agent = next(
                        (item.agent_type for item in emitted_slice if not isinstance(item, SeatPing)),
                        log_agent,
                    )
                    capture_tool = next(
                        (item.tool_name for item in emitted_slice if isinstance(item, ToolEvent)),
                        None,
                    )
                    if capture_tool is None and (attrs.get("tool_name") or attrs.get("function_name")):
                        capture_tool = str(attrs.get("tool_name") or attrs.get("function_name"))[:128]
                    raw_body = (
                        record.body.string_value
                        if event_name in _USER_PROMPT_LOG_EVENTS
                        and record.body.WhichOneof("value") == "string_value"
                        else None
                    )
                    stripped_raw_body = raw_body.strip() if raw_body else ""
                    body_text = (
                        raw_body
                        if stripped_raw_body
                        and stripped_raw_body != event_name
                        and stripped_raw_body not in _USER_PROMPT_LOG_EVENTS
                        else None
                    )
                    capture = _extract_content_capture(
                        org_id=org_id,
                        occurred_at=occurred_at,
                        session_id=session_id,
                        user_identifier=user_identifier,
                        team_name=team_name,
                        agent_type=capture_agent,
                        model=_resolve_model(attrs),
                        tool_name=capture_tool,
                        kv_list=record.attributes,
                        body_text=body_text,
                    )
                    if capture is not None:
                        items.append(capture)

                if len(items) > settings.ingest_max_events_per_request:
                    raise PayloadTooLargeError("OTLP batch exceeds the maximum number of items")
                if observations is not None and len(observations) < 100:
                    emitted = items[first_item:]
                    source = next((item.agent_type for item in emitted if not isinstance(item, SeatPing)),
                                  log_agent)
                    observations.append(SchemaObservation(
                        org_id=org_id, signal="logs", item_name=event_name, agent_type=source,
                        status="captured" if any(not isinstance(item, SeatPing) for item in emitted)
                        else "identity_only" if emitted else "unmapped",
                    ))
                uid = attrs.get("log.record.uid")
                if isinstance(uid, str) and 0 < len(uid) <= 256:
                    for item in items[first_item:]:
                        suffix = f":{item.metric_name}" if event_name == "session.idle" and isinstance(item, GenAiMetricPoint) else ""
                        item.event_id = hashlib.sha256(
                            f"log:{type(item).__name__}{suffix}:{uid}".encode()
                        ).digest()
                elif (raw_ts_ns := record.time_unix_nano or record.observed_time_unix_nano) > 0:
                    trace_hex = record.trace_id.hex() if record.trace_id else ""
                    span_hex = record.span_id.hex() if record.span_id else ""
                    for item in items[first_item:]:
                        if item.event_id is None and not isinstance(item, SeatPing):
                            identity = _fallback_log_event_id(
                                item,
                                raw_ts_ns=raw_ts_ns,
                                event_name=event_name,
                                trace_hex=trace_hex,
                                span_hex=span_hex,
                                exporter=exporter,
                            )
                            if identity is not None:
                                items.fallbacks.append((item, identity))

    items.finalize_fallback_identities()
    return items


def _fallback_log_event_id(
    item: IngestItem,
    *,
    raw_ts_ns: int,
    event_name: str,
    trace_hex: str,
    span_hex: str,
    exporter: str,
) -> bytes | None:
    """Derive a deterministic SHA-256 event_id from allowlisted fields when log.record.uid is absent."""
    base = [exporter, str(raw_ts_ns), event_name, trace_hex, span_hex]
    if isinstance(item, ApiEvent):
        parts = [
            "log_fallback",
            "ApiEvent",
            *base,
            item.agent_type,
            item.event_type,
            item.user_identifier,
            item.session_id,
            item.model,
            item.client_surface,
            str(item.input_tokens),
            str(item.output_tokens),
            str(item.cache_read_tokens),
            str(item.cache_creation_tokens),
            str(item.reasoning_tokens),
            str(item.cost_usd),
            str(item.duration_ms),
            str(item.status_code),
            str(item.error_type or ""),
        ]
    elif isinstance(item, ToolEvent):
        parts = [
            "log_fallback",
            "ToolEvent",
            *base,
            item.agent_type,
            item.user_identifier,
            item.session_id,
            item.tool_name,
            str(item.decision),
            str(item.success),
            str(item.duration_ms),
        ]
    elif isinstance(item, ContentCapture):
        content_digest = hashlib.sha256(
            "\x1f".join(
                (item.prompt_text or "", item.response_text or "", item.tool_arguments or "")
            ).encode("utf-8")
        ).hexdigest()
        parts = [
            "log_fallback",
            "ContentCapture",
            *base,
            item.agent_type,
            item.user_identifier,
            item.session_id,
            item.capture_type,
            item.model,
            item.tool_name or "",
            str(item.content_bytes),
            content_digest,
        ]
    else:
        return None
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()


def _nonnegative_numeric(value: Any) -> float | None:
    if type(value) in (int, float) and 0 <= value <= 1e15:
        return float(value)
    return None


METRIC_NAME_MAP = {
    # Claude Code
    "claude_code.session.count": "sessions",
    "claude_code.active_time.total": "active_time_sec",
    "claude_code.commit.count": "commits",
    "claude_code.pull_request.count": "prs",
    # Gemini CLI
    "gemini_cli.session.count": "sessions",
    "gemini_cli.active_time": "active_time_sec",
    "gemini_cli.active_time.total": "active_time_sec",
    # Codex CLI
    "codex.session.count": "sessions",
    "codex.active_time.total": "active_time_sec",
    # VS Code Copilot, OpenCode, Cursor, Cline
    "github.copilot.session.count": "sessions",
    "opencode.session.count": "sessions",
    "opencode.active_time.total": "active_time_sec",
    "cursor.session.count": "sessions",
    "cursor.active_time.total": "active_time_sec",
    "cline.session.count": "sessions",
    "cline.active_time.total": "active_time_sec",
}

LOC_METRIC_NAMES = frozenset(
    {
        "claude_code.lines_of_code.count",
        "gemini_cli.lines.changed",
        "gemini_cli.lines_of_code.count",
    }
)

_METRIC_SOURCE_BY_PREFIX = {
    "claude_code.": "claude_code", "codex.": "codex", "gemini_cli.": "gemini_cli",
    "github.copilot.": "github_copilot", "copilot_chat.": "github_copilot",
    "opencode.": "opencode", "cursor.": "cursor", "cline.": "cline",
    "exec_server_": "codex",
}
SCHEMA_METRIC_NAMES = SUPPORTED_METRICS | METRIC_NAME_MAP.keys() | LOC_METRIC_NAMES
_TRACE_OPERATIONS = MODEL_OPERATIONS | {
    "invoke_agent", "execute_tool", "execute_hook", "invoke_workflow", "retrieval", VSCODE_PROGRESS_SPAN,
}
_VSCODE_PROGRESS_TERMINATIONS = frozenset({
    "cancelled", "error", "completedWithoutProgress", "notDispatched", "queued", "navigated", "hidden", "disposed",
})
SCHEMA_OBSERVED_NAMES = SCHEMA_METRIC_NAMES | {"agy.api_invocation", "other", *KNOWN_LOG_EVENTS, *_TRACE_OPERATIONS}
_SAFE_METRIC_UNITS = frozenset({
    "", "s", "ms", "us", "ns", "USD", "uUSD", "1", "%", "By", "bytes", "{token}", "{tokens}", "{request}",
    "{call}", "{tool_call}", "{inference_call}", "{turn}", "{session}", "{connection}", "{line}", "{edit}",
})
# Metric dimensions can distinguish samples within a single export. Only the fixed
# breakdown labels and a hash of the series identity survive parsing.
_METRIC_SERIES_ATTRS = (
    "turn.id", "turn.interrupted", "speed", "reasoning_effort", "gen_ai.agent.name", "agent_name",
    "copilot_chat.edit.source", "copilot_chat.language_id", "copilot_chat.has_remaining_edits",
    "github.copilot.edit.source", "github.copilot.language_id", "github.copilot.has_remaining_edits",
    "github.copilot.mcp.server.name_hash", "github.copilot.mcp.server_name_hash",
    "programming_language", "mimetype", "extension", "function_name", "tool_type", "decision",
)
_NEW_SERIES_ATTRS = {
    "codex.websocket.continuation": ("mode", "phase", "reason"),
    "codex.hooks.run": ("phase", "status"),
    "codex.hooks.run.duration_ms": ("phase", "status"),
    "codex.startup.phase.duration_ms": ("phase", "status"),
    "gemini_cli.startup.duration": ("phase",),
    "gemini_cli.tool.execution.breakdown": ("phase",),
    "gemini_cli.memory.usage": ("memory_type", "component"),
    "gemini_cli.cpu.usage": ("component",),
    "copilot_chat.user.action.count": ("action", "copilot_chat.user.action"),
    "github.copilot.user.action.count": ("action", "github.copilot.user.action"),
    "gemini_cli.chat_compression": ("tokens_before", "tokens_after"),
    "gemini_cli.model_routing.latency": ("routing.decision_source", "routing.approval_mode"),
    "gemini_cli.model_routing.failure.count": ("routing.decision_source", "routing.approval_mode"),
    "gemini_cli.agent.run.count": ("terminate_reason",),
    "opencode.message.count": ("status",),
    **{name: ("copilot_chat.time_delay_ms", "github.copilot.time_delay_ms") for name in SCORE_METRICS},
    **{f"mcp.{side}.{target}.duration": ("mcp.method.name", "network.transport")
       for side in ("client", "server") for target in ("operation", "session")},
}
_CODEX_DIAGNOSTIC_SERIES_ATTRS = ("stage", "phase", "status", "result", "reason", "mode", "kind", "action", "outcome",
                                 "size_class", "tool_mode", "truncated", "exposure")
_METRIC_POINT_ATTRS = ALLOWED_EVENT_ATTRS.union(_METRIC_SERIES_ATTRS, {
    "operation", "token_type", "copilot_chat.edit.outcome", "github.copilot.edit.outcome", "outcome", "rating",
}, _CODEX_DIAGNOSTIC_SERIES_ATTRS, *_NEW_SERIES_ATTRS.values())


def _metric_source(name: str, attrs: dict[str, Any], resource: dict[str, Any]) -> str:
    return next(
        (agent for prefix, agent in _METRIC_SOURCE_BY_PREFIX.items() if name.startswith(prefix)),
        _resolve_trace_agent_type(attrs, resource, fallback="unknown"),
    )


def registered_otlp_metrics() -> list[dict[str, str]]:
    return [
        {"name": name, "provider": _metric_source(name, {}, {})}
        for name in sorted(SCHEMA_METRIC_NAMES)
    ]


def _genai_metric_items(metric, data_kind: str, res_attrs: dict[str, Any], org_id: UUID, default_team: str | None):
    is_gauge = data_kind == "gauge"
    is_diagnostic = metric.name in CODEX_DIAGNOSTIC_METRICS
    if data_kind not in ("histogram", "sum", "gauge"):
        return []
    if not is_diagnostic and is_gauge != (metric.name in GAUGE_METRICS):
        return []
    data = getattr(metric, data_kind)
    if data_kind == "sum" and not data.is_monotonic:
        return []
    temporality = None if is_gauge else data.aggregation_temporality
    if not is_gauge and temporality not in (
        AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE,
        AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
    ):
        return []
    items = []
    for point_index, point in enumerate(data.data_points):
        if point.flags & 1:
            continue
        attrs = extract_allowed_attrs(list(point.attributes), _METRIC_POINT_ATTRS)
        operation = str(attrs.get("gen_ai.operation.name") or "")
        kind = metric_type(metric.name, metric.unit, attrs)
        agent = _metric_source(metric.name, attrs, res_attrs)
        if not kind or agent == "unknown":
            continue
        name, scale = kind
        bounds: tuple[float, ...] = ()
        buckets: tuple[int, ...] = ()
        if data_kind == "histogram":
            if not point.count:
                continue
            if name in LATENCY_TYPES or name in RUN_DISTRIBUTIONS:
                bounds = tuple(bound * scale for bound in point.explicit_bounds)
                buckets = tuple(point.bucket_counts) or (point.count,)
                if sum(buckets) != point.count:
                    continue
            elif is_diagnostic:
                buckets = (point.count,)
            if (name not in LATENCY_TYPES or name == "latency_session") and not point.HasField("sum"):
                continue
            total = point.sum * scale
            if metric.name in SCORE_METRICS and not 0 <= total <= point.count:
                continue
        else:
            if name in LATENCY_TYPES or metric.name in SCORE_METRICS or not (value_field := point.WhichOneof("value")):
                continue
            total = float(getattr(point, value_field)) * scale
            if is_gauge:
                buckets = (1,)

        user, account = _resolve_user(attrs, res_attrs)
        identity = (
            user, account or "", str(res_attrs.get("service.instance.id") or ""),
            _resolve_session(attrs, fallback=""), operation,
            str(_resolve_status_code(attrs) or ""), str(_to_bool(attrs.get("success"))),
            _resolve_client_version(res_attrs) or "",
        )
        if name in {"latency_tool", "tool_calls", "tool_calls_per_turn"}:
            tool = attrs.get("tool") or attrs.get("tool_name") or attrs.get("gen_ai.tool.name") or attrs.get("function_name")
            if tool:
                identity += (str(tool),)
        keys = (*_METRIC_SERIES_ATTRS, *_NEW_SERIES_ATTRS.get(metric.name, ()))
        if is_diagnostic:
            keys += _CODEX_DIAGNOSTIC_SERIES_ATTRS
        dimensions = tuple(f"{key}={attrs[key]}" for key in keys if key in attrs)
        identity += dimensions
        totals = [(name, total, bounds, buckets)]
        if name == "context_compressions":
            before, after = attrs.get("tokens_before"), attrs.get("tokens_after")
            if type(before) is int and type(after) is int and 0 < before <= _MAX_INT32 and 0 <= after <= _MAX_INT32:
                totals.extend((
                    ("compression_input_tokens", total * before, (), ()),
                    ("compression_output_tokens", total * after, (), ()),
                ))
        for kind, amount, edges, counts in totals:
            item = make_metric_point(
                org_id=org_id, occurred_at=_ns_to_datetime(point.time_unix_nano),
                started_at=_ns_to_datetime(point.start_time_unix_nano or point.time_unix_nano),
                end_ns=point.time_unix_nano, start_ns=point.start_time_unix_nano,
                agent=agent, team=_resolve_team(attrs, res_attrs, default_team),
                model=_resolve_model(attrs), metric_name=kind, raw_name=metric.name,
                identity=identity,
                cumulative=temporality == AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE,
                total=amount, bounds=edges, buckets=counts,
            )
            if item is not None:
                items.append((point_index, item))
    return items


@dataclass(slots=True)
class MetricsParseResult:
    items: list[IngestItem]
    rejected_data_points: int = 0
    error_message: str = ""
    observations: list[SchemaObservation] | None = None
    rejected_error_types: tuple[str, ...] = ()
    rejected_source_indexes: frozenset[int] = frozenset()
    encoded_items: list[bytes] | None = None


def parse_otlp_logs_with_observations(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
    *,
    capture_content: bool = False,
) -> MetricsParseResult:
    observations: list[SchemaObservation] = []
    items = parse_otlp_logs(
        payload,
        content_type,
        org_id,
        default_team,
        observations=observations,
        capture_content=capture_content,
    )
    return MetricsParseResult(items=items, observations=observations or None)


def parse_otlp_metrics_with_status(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
) -> MetricsParseResult:
    """Parse OTLP metrics, honoring DELTA sums and rejecting unsupported cumulative sums.

    Cumulative counters cannot be accurately converted on a stateless edge without
    durable per-process series tracking, so unsupported cumulative/unspecified Sum
    points are explicitly rejected via OTLP partial_success while valid delta/gauge
    points in the same request are still accepted.
    """
    req = ExportMetricsServiceRequest()
    if "json" in content_type.lower():
        json_format.Parse(payload.decode("utf-8"), req, ignore_unknown_fields=True)
    else:
        req.ParseFromString(payload)

    items = _SourceItems()
    observations: list[SchemaObservation] = []
    rejected_sources: set[int] = set()
    source_offset = 0
    rejected_reasons: set[str] = set()
    remaining = _consume_event_budget(
        settings.ingest_max_events_per_request, len(req.resource_metrics)
    )

    for resource_metrics in req.resource_metrics:
        res_attrs = extract_allowed_attrs(
            list(resource_metrics.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )

        remaining = _consume_event_budget(remaining, len(resource_metrics.scope_metrics))
        for scope_metrics in resource_metrics.scope_metrics:
            scope = scope_metrics.scope
            scope_identity = (
                safe_metadata_text(scope.name),
                safe_metadata_text(scope.version),
                extract_allowed_attrs(list(scope.attributes), _METRIC_POINT_ATTRS),
            )
            remaining = _consume_event_budget(remaining, len(scope_metrics.metrics))
            for metric in scope_metrics.metrics:
                data_kind = metric.WhichOneof("data")
                source_count = len(getattr(metric, data_kind).data_points) if data_kind else 0
                remaining = _consume_event_budget(remaining, source_count)
                source_start = source_offset
                source_offset += source_count
                raw_name = metric.name
                temporality_label = ""
                if data_kind in ("sum", "histogram"):
                    t_val = getattr(metric, data_kind).aggregation_temporality
                    if t_val == AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA:
                        temporality_label = "delta"
                    elif t_val == AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE:
                        temporality_label = "cumulative"
                    else:
                        temporality_label = "unspecified"
                elif data_kind:
                    temporality_label = data_kind
                unit_label = metric.unit if metric.unit in _SAFE_METRIC_UNITS else "other"

                aggregated = []
                if raw_name in SUPPORTED_METRICS and data_kind:
                    aggregated = _genai_metric_items(metric, data_kind, res_attrs, org_id, default_team)
                    for point_index, item in aggregated:
                        items.source = source_start + point_index
                        items.append(item)
                if raw_name not in METRIC_NAME_MAP and raw_name not in LOC_METRIC_NAMES:
                    if raw_name and len(observations) < 100:
                        source = aggregated[0][1].agent_type if aggregated else _metric_source(raw_name, {}, res_attrs)
                        observations.append(
                            SchemaObservation(
                                org_id=org_id,
                                signal="metrics",
                                item_name=raw_name if raw_name in SCHEMA_METRIC_NAMES else "other",
                                temporality=temporality_label,
                                status="captured" if aggregated else "unmapped",
                                agent_type=source,
                                unit=unit_label,
                                point_kind=data_kind or "",
                            )
                        )
                    continue

                if data_kind == "sum":
                    if (
                        metric.sum.aggregation_temporality
                        != AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA
                    ):
                        count = len(metric.sum.data_points)
                        if count > 0:
                            rejected_sources.update(range(source_start, source_start + count))
                            rejected_reasons.add(
                                "Cumulative or unspecified sum temporality is unsupported; "
                                "configure OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta"
                            )
                            if len(observations) < 100:
                                observations.append(
                                    SchemaObservation(
                                        org_id=org_id,
                                        signal="metrics",
                                        item_name=raw_name,
                                        temporality=temporality_label,
                                        status="cumulative_rejected",
                                        count=count,
                                        agent_type=_metric_source(raw_name, {}, res_attrs),
                                        unit=unit_label,
                                        point_kind=data_kind or "",
                                    )
                                )
                        continue
                    data_points = metric.sum.data_points
                elif data_kind == "gauge":
                    data_points = metric.gauge.data_points
                else:
                    continue

                prior_items = len(items)
                for point_index, dp in enumerate(data_points):
                    attrs = extract_allowed_attrs(list(dp.attributes), ALLOWED_EVENT_ATTRS)
                    val_kind = dp.WhichOneof("value")
                    if val_kind == "as_int":
                        val = float(dp.as_int)
                    elif val_kind == "as_double":
                        val = float(dp.as_double)
                    else:
                        continue
                    if not math.isfinite(val) or val <= 0 or val > 1_000_000_000:
                        continue

                    if raw_name in LOC_METRIC_NAMES:
                        loc_type = str(attrs.get("type") or "added").lower()
                        mapped_name = "loc_removed" if loc_type == "removed" else "loc_added"
                    else:
                        mapped_name = METRIC_NAME_MAP[raw_name]

                    if mapped_name in ("sessions", "commits", "prs") and val > 1_000_000:
                        continue

                    occurred_at = _ns_to_datetime(dp.time_unix_nano)
                    user_identifier, account_uuid = _resolve_user(attrs, res_attrs)
                    team_name = _resolve_team(attrs, res_attrs, default_team)
                    surface = _resolve_surface(attrs, res_attrs)
                    sid = _resolve_session(attrs, fallback="")
                    session_id = sid or None

                    metric_agent = _metric_source(raw_name, attrs, res_attrs)
                    metric_event_id: bytes | None = None
                    if dp.time_unix_nano > 0:
                        metric_parts = (
                            "activity_metric_v2",
                            res_attrs,
                            scope_identity,
                            raw_name,
                            data_kind,
                            temporality_label,
                            unit_label,
                            dp.start_time_unix_nano,
                            dp.time_unix_nano,
                            getattr(dp, val_kind),
                            attrs,
                        )
                        metric_event_id = hashlib.sha256(
                            json.dumps(metric_parts, sort_keys=True, separators=(",", ":")).encode("utf-8")
                        ).digest()

                    items.source = source_start + point_index
                    item = ActivityMetric(
                        org_id=org_id,
                        occurred_at=occurred_at,
                        session_id=session_id,
                        user_identifier=user_identifier,
                        account_uuid=account_uuid,
                        team_name=team_name,
                        agent_type=metric_agent,
                        client_surface=surface,
                        metric_name=mapped_name,
                        value=val,
                    )
                    items.append(item)
                    if metric_event_id is not None:
                        items.fallbacks.append((item, metric_event_id))
                if len(items) > prior_items and len(observations) < 100:
                    observations.append(SchemaObservation(
                        org_id=org_id, signal="metrics", item_name=raw_name, temporality=temporality_label,
                        status="captured", agent_type=items[prior_items].agent_type,
                        unit=unit_label, point_kind=data_kind or "",
                    ))

    items.finalize_fallback_identities()
    return MetricsParseResult(
        items=items,
        rejected_data_points=len(rejected_sources),
        error_message="; ".join(sorted(rejected_reasons)),
        observations=observations or None,
        rejected_source_indexes=frozenset(rejected_sources),
    )


def parse_otlp_metrics(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
) -> list[IngestItem]:
    return parse_otlp_metrics_with_status(
        payload, content_type, org_id=org_id, default_team=default_team
    ).items


def _decode_otlp_json_span_ids(span: Span) -> None:
    # Protobuf's JSON parser treats byte fields as base64. OTLP JSON sends these
    # IDs as hex. Reconstruct the wire value only for the longer decoded lengths.
    for field, size in (("trace_id", 16), ("span_id", 8), ("parent_span_id", 8)):
        value = getattr(span, field)
        if len(value) == 3 * size // 2:
            wire_value = base64.b64encode(value)
            if re.fullmatch(rb"[0-9a-fA-F]+", wire_value):
                setattr(span, field, bytes.fromhex(wire_value.decode("ascii")))


def parse_otlp_traces(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
    *,
    observations: list[SchemaObservation] | None = None,
    codex_timing_only: bool = False,
    capture_content: bool = False,
) -> _SourceItems:
    """Extract privacy-filtered GenAI / OpenRouter usage from OTLP trace spans.

    Supports OpenRouter Broadcast (`/v1/traces`) and standard OTel GenAI spans.
    Prompt/completion bodies and non-allowlisted attributes are dropped in memory.
    To prevent double-counting when OpenRouter emits a parent generation span plus
    child provider-attempt spans in the same trace, root spans are prioritized and
    child spans in a trace that already produced a root ApiEvent are skipped.
    """
    req = ExportTraceServiceRequest()
    json_payload = "json" in content_type.lower()
    if json_payload:
        json_format.Parse(payload.decode("utf-8"), req, ignore_unknown_fields=True)
    else:
        req.ParseFromString(payload)

    items = _SourceItems()
    remaining = _consume_event_budget(settings.ingest_max_events_per_request, len(req.resource_spans))

    for resource_spans in req.resource_spans:
        res_attrs = extract_allowed_attrs(
            list(resource_spans.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )
        client_version = _resolve_client_version(res_attrs)

        # Collect spans first so root spans are processed before child spans
        remaining = _consume_event_budget(remaining, len(resource_spans.scope_spans))
        remaining = _consume_event_budget(
            remaining, sum(len(scope.spans) for scope in resource_spans.scope_spans)
        )
        all_spans = [
            span
            for scope_spans in resource_spans.scope_spans
            for span in scope_spans.spans
        ]
        all_spans.sort(key=lambda s: 0 if not s.parent_span_id else 1)

        emitted_traces: set[bytes] = set()

        for span in all_spans:
            items.source += 1
            if json_payload:
                _decode_otlp_json_span_ids(span)
            attrs = extract_allowed_attrs(list(span.attributes), ALLOWED_EVENT_ATTRS)
            op = str(attrs.get("gen_ai.operation.name") or "")
            agent_type = _resolve_trace_agent_type(attrs, res_attrs)
            if span.name == VSCODE_PROGRESS_SPAN:
                if agent_type == "github_copilot" and not codex_timing_only:
                    item = _vscode_progress_timing(span, attrs, res_attrs, org_id, default_team)
                    if item is not None:
                        items.append(item)
                    if observations is not None and len(observations) < 100:
                        observations.append(SchemaObservation(
                            org_id, "traces", VSCODE_PROGRESS_SPAN, status="captured" if item else "unmapped",
                            agent_type=agent_type,
                        ))
                continue
            if observations is not None and len(observations) < 100:
                observations.append(SchemaObservation(
                    org_id=org_id, signal="traces", item_name=op if op in _TRACE_OPERATIONS else "other",
                    status="received", agent_type=_resolve_trace_agent_type(attrs, res_attrs, fallback="unknown"),
                ))
            if codex_timing_only:
                # Codex logs remain the source of request and tool counts on this exporter.
                if agent_type == "codex":
                    source = "codex.model_span.duration" if op in MODEL_OPERATIONS else "codex.span.duration"
                    item = _span_timing(span, attrs, res_attrs, org_id, default_team, agent_type, source,
                                        TRACE_METRICS[source], (span.end_time_unix_nano - span.start_time_unix_nano) / 1e6)
                    if item is not None:
                        items.append(item)
                continue
            if op in ("invoke_agent", "execute_hook"):
                # Root usage and hook timing are exporter measurements, never model requests.
                if (agent_type == "github_copilot" and len(span.trace_id) == 16 and any(span.trace_id)
                    and len(span.span_id) == 8 and any(span.span_id)
                    and 0 < span.start_time_unix_nano <= span.end_time_unix_nano):
                    source = "github.copilot.nano_aiu" if op == "invoke_agent" else "github.copilot.hook.duration"
                    units = attrs.get("github.copilot.nano_aiu")
                    if op == "execute_hook":
                        total = (span.end_time_unix_nano - span.start_time_unix_nano) / 1_000_000
                        bounds = (1.0, 5.0, 10.0, 25.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0)
                        bucket = sum(bound < total for bound in bounds)
                        counts = tuple(int(i == bucket) for i in range(len(bounds) + 1))
                    elif not span.parent_span_id and type(units) is int and units >= 0:
                        total, bounds, counts = units / 1_000_000_000, (), ()
                    else:
                        continue
                    item = make_metric_point(
                        org_id=org_id, occurred_at=_ns_to_datetime(span.end_time_unix_nano),
                        started_at=_ns_to_datetime(span.start_time_unix_nano), end_ns=span.end_time_unix_nano,
                        start_ns=span.start_time_unix_nano, agent=agent_type,
                        team=_resolve_team(attrs, res_attrs, default_team), model=_resolve_model(attrs),
                        metric_name=TRACE_METRICS[source], raw_name=source, cumulative=False,
                        identity=(span.trace_id.hex(), span.span_id.hex()), total=total, bounds=bounds, buckets=counts,
                    )
                    if item is not None:
                        items.append(item)
                # Session totals would be counted as individual model calls and mask child spans.
                continue
            status_code = _resolve_status_code(attrs)
            is_error = (
                span.status.code == Status.STATUS_CODE_ERROR
                or (status_code is not None and status_code >= 400)
                or bool(_resolve_error_raw(attrs))
            )
            occurred_at = _ns_to_datetime(span.end_time_unix_nano or span.start_time_unix_nano)
            duration_ms = _to_int(attrs.get("duration_ms"))
            if duration_ms <= 0 and span.end_time_unix_nano > span.start_time_unix_nano > 0:
                duration_ms = _to_int((span.end_time_unix_nano - span.start_time_unix_nano) // 1_000_000)
            event_id = None
            if len(span.trace_id) == 16 and len(span.span_id) == 8 and any(span.trace_id) and any(span.span_id):
                event_id = hashlib.sha256(b"span:" + span.trace_id + span.span_id).digest()
            if op == "execute_tool":
                tool_name = str(
                    attrs.get("gen_ai.tool.name") or attrs.get("tool_name") or attrs.get("function_name") or "unknown"
                )
                server_hash = str(attrs.get("github.copilot.tool.parameters.mcp_server_name_hash") or "")
                if attrs.get("gen_ai.tool.type") == "extension" and re.fullmatch(r"[0-9a-f]{64}", server_hash):
                    tool_name = f"mcp__{server_hash}__{tool_name}"
                user_identifier, account_uuid = _resolve_user(attrs, res_attrs)
                items.append(ToolEvent(
                    org_id=org_id, event_id=event_id, occurred_at=occurred_at,
                    session_id=_resolve_session(attrs, fallback=span.trace_id.hex() or "unknown"),
                    user_identifier=user_identifier, account_uuid=account_uuid,
                    team_name=_resolve_team(attrs, res_attrs, default_team),
                    agent_type=agent_type, client_surface=_resolve_surface(attrs, res_attrs),
                    tool_name=tool_name[:128], decision=None, success=not is_error, duration_ms=duration_ms,
                ))
                if capture_content:
                    content_eid = (
                        hashlib.sha256(b"content:" + event_id).digest() if event_id else None
                    )
                    capture = _extract_content_capture(
                        org_id=org_id,
                        occurred_at=occurred_at,
                        session_id=_resolve_session(attrs, fallback=span.trace_id.hex() or "unknown"),
                        user_identifier=user_identifier,
                        team_name=_resolve_team(attrs, res_attrs, default_team),
                        agent_type=agent_type,
                        model=_resolve_model(attrs),
                        tool_name=tool_name[:128],
                        kv_list=span.attributes,
                        event_id=content_eid,
                    )
                    if capture is not None:
                        items.append(capture)
                continue
            if agent_type == "openrouter" and span.parent_span_id and span.trace_id in emitted_traces:
                continue

            input_tok = _to_int(
                _first_non_none(
                    attrs.get("gen_ai.usage.input_tokens"),
                    attrs.get("gen_ai.usage.prompt_tokens"),
                    attrs.get("input_tokens"),
                    attrs.get("input_token_count"),
                )
            )
            output_tok = _to_int(
                _first_non_none(
                    attrs.get("gen_ai.usage.output_tokens"),
                    attrs.get("gen_ai.usage.completion_tokens"),
                    attrs.get("output_tokens"),
                    attrs.get("output_token_count"),
                )
            )
            cache_read = _to_int(
                _first_non_none(
                    attrs.get("gen_ai.usage.cache_read.input_tokens"),
                    attrs.get("gen_ai.usage.cache_read_input_tokens"),
                    attrs.get("gen_ai.usage.cached_tokens"),
                    attrs.get("cache_read_tokens"),
                    attrs.get("cached_token_count"),
                )
            )
            cache_create = _to_int(
                _first_non_none(
                    attrs.get("gen_ai.usage.cache_creation.input_tokens"),
                    attrs.get("gen_ai.usage.cache_creation_input_tokens"),
                    attrs.get("cache_creation_tokens"),
                )
            )
            reasoning_tok = _to_int(
                _first_non_none(
                    attrs.get("gen_ai.usage.reasoning.output_tokens"),
                    attrs.get("gen_ai.usage.reasoning_tokens"),
                    attrs.get("reasoning_tokens"),
                    attrs.get("reasoning_token_count"),
                    attrs.get("thoughts_token_count"),
                )
            )
            cost_usd = _to_decimal(
                _first_non_none(
                    attrs.get("gen_ai.usage.cost"),
                    attrs.get("openrouter.cost"),
                    attrs.get("cost_usd"),
                )
            )
            model = _resolve_model(attrs)
            has_usage = (input_tok + output_tok + cache_read + cache_create) > 0 or cost_usd is not None

            # A recognized model call can be useful for latency even when it has no token fields.
            if not has_usage and op not in MODEL_OPERATIONS and not (is_error and model != "unknown"):
                continue

            user_identifier, account_uuid = _resolve_user(attrs, res_attrs)
            team_name = _resolve_team(attrs, res_attrs, default_team)
            surface = _resolve_surface(attrs, res_attrs)
            trace_hex = span.trace_id.hex() if span.trace_id else "unknown"
            session_id = _resolve_session(attrs, fallback=trace_hex)

            first_chunk = attrs.get("gen_ai.response.time_to_first_chunk")
            visible_tokens = output_tok - reasoning_tok
            if (not is_error and op in MODEL_OPERATIONS and event_id and visible_tokens > 0
                and type(first_chunk) in (int, float) and 0 <= first_chunk < duration_ms / 1000
                and 0 < span.start_time_unix_nano < span.end_time_unix_nano):
                rate = make_metric_point(
                    org_id=org_id, occurred_at=occurred_at, started_at=_ns_to_datetime(span.start_time_unix_nano),
                    end_ns=span.end_time_unix_nano, start_ns=span.start_time_unix_nano,
                    agent=agent_type, team=team_name, model=model, metric_name="stream_output_rate",
                    raw_name="gen_ai.response.time_to_first_chunk", identity=(event_id.hex(),), cumulative=False,
                    total=visible_tokens / (duration_ms / 1000 - first_chunk), bounds=(), buckets=(1,),
                )
                if rate is not None:
                    items.append(rate)

            if (
                attrs.get("gen_ai.usage.cache_read.input_tokens") is not None
                or attrs.get("gen_ai.usage.cache_creation.input_tokens") is not None
                or agent_type in ("codex", "gemini_cli")
            ):
                input_tok = max(0, input_tok - cache_read - cache_create)
            if is_error:
                items.append(
                    ApiEvent(
                        org_id=org_id,
                        event_id=event_id,
                        occurred_at=occurred_at,
                        session_id=session_id,
                        user_identifier=user_identifier,
                        account_uuid=account_uuid,
                        team_name=team_name,
                        agent_type=agent_type,
                        client_surface=surface,
                        client_version=client_version,
                        model=model,
                        event_type="api_error",
                        input_tokens=input_tok,
                        output_tokens=output_tok,
                        cache_read_tokens=cache_read,
                        cache_creation_tokens=cache_create,
                        cost_usd=None,
                        duration_ms=duration_ms,
                        status_code=status_code,
                        error_type=sanitize_error_type(
                            _resolve_error_raw(attrs) or span.status.message, status_code
                        ),
                        reasoning_tokens=reasoning_tok,
                    )
                )
            else:
                items.append(
                    ApiEvent(
                        org_id=org_id,
                        event_id=event_id,
                        occurred_at=occurred_at,
                        session_id=session_id,
                        user_identifier=user_identifier,
                        account_uuid=account_uuid,
                        team_name=team_name,
                        agent_type=agent_type,
                        client_surface=surface,
                        client_version=client_version,
                        model=model,
                        event_type="api_request",
                        input_tokens=input_tok,
                        output_tokens=output_tok,
                        cache_read_tokens=cache_read,
                        cache_creation_tokens=cache_create,
                        cost_usd=cost_usd,
                        duration_ms=duration_ms,
                        reasoning_tokens=reasoning_tok,
                    )
                )

            if capture_content:
                content_eid = hashlib.sha256(b"content:" + event_id).digest() if event_id else None
                capture = _extract_content_capture(
                    org_id=org_id,
                    occurred_at=occurred_at,
                    session_id=session_id,
                    user_identifier=user_identifier,
                    team_name=team_name,
                    agent_type=agent_type,
                    model=model,
                    tool_name=None,
                    kv_list=span.attributes,
                    event_id=content_eid,
                )
                if capture is not None:
                    items.append(capture)

            if agent_type == "openrouter" and span.trace_id and not span.parent_span_id:
                emitted_traces.add(span.trace_id)

    return items


def _span_timing(span: Span, attrs: dict[str, Any], resource: dict[str, Any], org_id: UUID,
                 default_team: str | None, agent: str, source: str, metric: str,
                 total: float) -> GenAiMetricPoint | None:
    if (len(span.trace_id) != 16 or not any(span.trace_id) or len(span.span_id) != 8 or not any(span.span_id)
        or not 0 < span.start_time_unix_nano <= span.end_time_unix_nano):
        return None
    bounds = (10.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0, 15000.0, 60000.0)
    bucket = sum(bound < total for bound in bounds)
    return make_metric_point(
        org_id=org_id, occurred_at=_ns_to_datetime(span.end_time_unix_nano),
        started_at=_ns_to_datetime(span.start_time_unix_nano), end_ns=span.end_time_unix_nano,
        start_ns=span.start_time_unix_nano, agent=agent, team=_resolve_team(attrs, resource, default_team),
        model=_resolve_model(attrs), metric_name=metric, raw_name=source,
        identity=(span.trace_id.hex(), span.span_id.hex()), cumulative=False, total=total,
        bounds=bounds, buckets=tuple(int(index == bucket) for index in range(len(bounds) + 1)),
    )


def _vscode_progress_timing(span: Span, attrs: dict[str, Any], resource: dict[str, Any], org_id: UUID,
                            default_team: str | None) -> GenAiMetricPoint | None:
    result = attrs.get("vscode.chat.user_interaction.result")
    if result == "success":
        metric, field = "latency_vscode_first_progress", "timeToFirstProgress"
    elif result in _VSCODE_PROGRESS_TERMINATIONS:
        metric, field = "latency_vscode_progress_termination", "timeToTermination"
    else:
        return None
    total = attrs.get(f"vscode.chat.user_interaction.{field}")
    if type(total) not in (int, float) or not 0 <= total <= _MAX_INT32:
        return None
    return _span_timing(span, attrs, resource, org_id, default_team, "github_copilot", VSCODE_PROGRESS_SPAN, metric, total)


def parse_otlp_traces_with_observations(
    payload: bytes, content_type: str, org_id: UUID, default_team: str | None = None,
    *, codex_timing_only: bool = False, capture_content: bool = False,
) -> MetricsParseResult:
    observations: list[SchemaObservation] = []
    items = parse_otlp_traces(
        payload,
        content_type,
        org_id,
        default_team,
        observations=observations,
        codex_timing_only=codex_timing_only,
        capture_content=capture_content,
    )
    return MetricsParseResult(items=items, observations=observations)
