from __future__ import annotations

import hashlib
import math
import zlib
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
from opentelemetry.proto.trace.v1.trace_pb2 import Status

from metis.config import settings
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

    encoding = (content_encoding or "identity").strip().lower()
    if encoding == "identity":
        return raw_body
    if encoding != "gzip":
        raise ValueError("Unsupported OTLP content encoding")

    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    decompressed = decompressor.decompress(raw_body, max_length=max_bytes + 1)
    if len(decompressed) > max_bytes or decompressor.unconsumed_tail:
        raise PayloadTooLargeError(f"Decompressed gzip body exceeds {max_bytes} bytes")
    if not decompressor.eof or decompressor.unused_data:
        raise ValueError("Incomplete or trailing data in OTLP gzip payload")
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
    return datetime.fromtimestamp(time_unix_nano / 1_000_000_000, tz=UTC)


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


def _resolve_trace_agent_type(attrs: dict[str, Any], res_attrs: dict[str, Any]) -> str:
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
    if "gemini" in svc or "antigravity" in svc:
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
    return "openrouter"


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
    remaining = _consume_event_budget(settings.ingest_max_events_per_request, len(req.resource_logs))

    for resource_logs in req.resource_logs:
        res_attrs = extract_allowed_attrs(
            list(resource_logs.resource.attributes), ALLOWED_RESOURCE_ATTRS
        )
        client_version = _resolve_client_version(res_attrs)

        remaining = _consume_event_budget(remaining, len(resource_logs.scope_logs))
        for scope_logs in resource_logs.scope_logs:
            remaining = _consume_event_budget(remaining, len(scope_logs.log_records))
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
                session_id = _resolve_session(attrs)

                first_item = len(items)

                # ── 1. Claude Code (CLI & Desktop) ────────────────────────────
                if event_name == "claude_code.api_request":
                    input_tok = _to_int(attrs.get("input_tokens"))
                    output_tok = _to_int(attrs.get("output_tokens"))
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cache_read_tokens"),
                            attrs.get("cache_read_input_tokens"),
                        )
                    )
                    cache_create = _to_int(
                        _first_non_none(
                            attrs.get("cache_creation_tokens"),
                            attrs.get("cache_creation_input_tokens"),
                        )
                    )
                    reasoning_tok = _to_int(
                        _first_non_none(
                            attrs.get("reasoning_tokens"),
                            attrs.get("reasoning_token_count"),
                            attrs.get("thoughts_token_count"),
                            attrs.get("gen_ai.usage.reasoning_tokens"),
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
                        )
                    )
                    output_tok = min(
                        _MAX_INT32,
                        _to_int(
                            _first_non_none(
                                attrs.get("output_token_count"),
                                attrs.get("output_tokens"),
                                attrs.get("gen_ai.usage.output_tokens"),
                            )
                        )
                        + reasoning_tok,
                    )
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cached_token_count"),
                            attrs.get("cache_read_tokens"),
                            attrs.get("gen_ai.usage.cache_read_input_tokens"),
                        )
                    )
                    has_tokens = (input_tok + output_tok + cache_read) > 0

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
                                duration_ms=_to_int(attrs.get("duration_ms")),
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
                                input_tokens=input_tok,
                                output_tokens=output_tok,
                                cache_read_tokens=cache_read,
                                cache_creation_tokens=0,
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
                            attrs.get("gen_ai.usage.input_tokens"),
                        )
                    )
                    thoughts_tok = _to_int(
                        _first_non_none(
                            attrs.get("thoughts_token_count"),
                            attrs.get("reasoning_tokens"),
                        )
                    )
                    output_tok = min(
                        _MAX_INT32,
                        _to_int(
                            _first_non_none(
                                attrs.get("output_token_count"),
                                attrs.get("output_tokens"),
                                attrs.get("gen_ai.usage.output_tokens"),
                            )
                        )
                        + thoughts_tok,
                    )
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cached_content_token_count"),
                            attrs.get("cached_token_count"),
                            attrs.get("cache_read_tokens"),
                        )
                    )
                    # Skip bare gemini_cli.api_request logs that carry no token counts
                    # (gemini_cli.api_response carries the actual usage).
                    if event_name == "gemini_cli.api_request" and (
                        input_tok + output_tok + cache_read
                    ) == 0:
                        continue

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
                            input_tokens=input_tok,
                            output_tokens=output_tok,
                            cache_read_tokens=cache_read,
                            cache_creation_tokens=0,
                            cost_usd=_to_decimal(
                                _first_non_none(
                                    attrs.get("cost_usd"),
                                    attrs.get("gen_ai.usage.cost"),
                                )
                            ),
                            duration_ms=_to_int(attrs.get("duration_ms")),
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
                        "api_request": _resolve_trace_agent_type(attrs, res_attrs)
                        if res_attrs.get("service.name")
                        else "opencode",
                        "cursor.api_request": "cursor",
                        "cline.api_request": "cline",
                    }
                    input_tok = _to_int(
                        _first_non_none(
                            attrs.get("input_tokens"),
                            attrs.get("input_token_count"),
                            attrs.get("gen_ai.usage.input_tokens"),
                            attrs.get("gen_ai.usage.prompt_tokens"),
                        )
                    )
                    output_tok = _to_int(
                        _first_non_none(
                            attrs.get("output_tokens"),
                            attrs.get("output_token_count"),
                            attrs.get("gen_ai.usage.output_tokens"),
                            attrs.get("gen_ai.usage.completion_tokens"),
                        )
                    )
                    cache_read = _to_int(
                        _first_non_none(
                            attrs.get("cache_read_tokens"),
                            attrs.get("cache_read_input_tokens"),
                            attrs.get("cached_token_count"),
                            attrs.get("gen_ai.usage.cache_read_input_tokens"),
                            attrs.get("gen_ai.usage.cached_tokens"),
                        )
                    )
                    cache_create = _to_int(
                        _first_non_none(
                            attrs.get("cache_creation_tokens"),
                            attrs.get("cache_creation_input_tokens"),
                            attrs.get("gen_ai.usage.cache_creation_input_tokens"),
                        )
                    )
                    reasoning_tok = _to_int(
                        _first_non_none(
                            attrs.get("reasoning_tokens"),
                            attrs.get("reasoning_token_count"),
                            attrs.get("thoughts_token_count"),
                            attrs.get("gen_ai.usage.reasoning_tokens"),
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
                            agent_type=agent_map[event_name],
                            client_surface=(
                                "ide"
                                if agent_map[event_name] in ("github_copilot", "cursor", "cline")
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
                        "api_error": _resolve_trace_agent_type(attrs, res_attrs)
                        if res_attrs.get("service.name")
                        else "opencode",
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
                                if err_agent_map[event_name] in ("github_copilot", "cursor", "cline")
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
                        "tool_result": _resolve_trace_agent_type(attrs, res_attrs)
                        if res_attrs.get("service.name")
                        else "opencode",
                        "tool_decision": _resolve_trace_agent_type(attrs, res_attrs)
                        if res_attrs.get("service.name")
                        else "opencode",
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
                            client_surface=surface,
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

                if len(items) > settings.ingest_max_events_per_request:
                    raise PayloadTooLargeError("OTLP batch exceeds the maximum number of items")
                uid = attrs.get("log.record.uid")
                if isinstance(uid, str) and 0 < len(uid) <= 256:
                    for item in items[first_item:]:
                        item.event_id = hashlib.sha256(
                            f"log:{type(item).__name__}:{uid}".encode()
                        ).digest()

    return items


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


@dataclass(slots=True)
class MetricsParseResult:
    items: list[IngestItem]
    rejected_data_points: int = 0
    error_message: str = ""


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

    items: list[IngestItem] = []
    rejected_data_points = 0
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
            remaining = _consume_event_budget(remaining, len(scope_metrics.metrics))
            for metric in scope_metrics.metrics:
                data_kind = metric.WhichOneof("data")
                if data_kind:
                    remaining = _consume_event_budget(
                        remaining, len(getattr(metric, data_kind).data_points)
                    )
                raw_name = metric.name
                if raw_name not in METRIC_NAME_MAP and raw_name not in LOC_METRIC_NAMES:
                    continue

                if data_kind == "sum":
                    if (
                        metric.sum.aggregation_temporality
                        != AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA
                    ):
                        count = len(metric.sum.data_points)
                        if count > 0:
                            rejected_data_points += count
                            rejected_reasons.add(
                                "Cumulative or unspecified sum temporality is unsupported; "
                                "configure OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta"
                            )
                        continue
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

                    if raw_name.startswith("claude_code."):
                        metric_agent = "claude_code"
                    elif raw_name.startswith("gemini_cli."):
                        metric_agent = "gemini_cli"
                    elif raw_name.startswith("codex."):
                        metric_agent = "codex"
                    elif raw_name.startswith("github.copilot."):
                        metric_agent = "github_copilot"
                    elif raw_name.startswith("opencode."):
                        metric_agent = "opencode"
                    elif raw_name.startswith("cursor."):
                        metric_agent = "cursor"
                    elif raw_name.startswith("cline."):
                        metric_agent = "cline"
                    else:
                        metric_agent = _resolve_trace_agent_type(attrs, res_attrs)

                    items.append(
                        ActivityMetric(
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
                    )

    return MetricsParseResult(
        items=items,
        rejected_data_points=rejected_data_points,
        error_message="; ".join(sorted(rejected_reasons)),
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


def parse_otlp_traces(
    payload: bytes,
    content_type: str,
    org_id: UUID,
    default_team: str | None = None,
) -> list[IngestItem]:
    """Extract privacy-filtered GenAI / OpenRouter usage from OTLP trace spans.

    Supports OpenRouter Broadcast (`/v1/traces`) and standard OTel GenAI spans.
    Prompt/completion bodies and non-allowlisted attributes are dropped in memory.
    To prevent double-counting when OpenRouter emits a parent generation span plus
    child provider-attempt spans in the same trace, root spans are prioritized and
    child spans in a trace that already produced a root ApiEvent are skipped.
    """
    req = ExportTraceServiceRequest()
    if "json" in content_type.lower():
        json_format.Parse(payload.decode("utf-8"), req, ignore_unknown_fields=True)
    else:
        req.ParseFromString(payload)

    items: list[IngestItem] = []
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
            if span.parent_span_id and span.trace_id in emitted_traces:
                continue

            attrs = extract_allowed_attrs(list(span.attributes), ALLOWED_EVENT_ATTRS)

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
                    attrs.get("gen_ai.usage.cache_read_input_tokens"),
                    attrs.get("gen_ai.usage.cached_tokens"),
                    attrs.get("cache_read_tokens"),
                    attrs.get("cached_token_count"),
                )
            )
            cache_create = _to_int(
                _first_non_none(
                    attrs.get("gen_ai.usage.cache_creation_input_tokens"),
                    attrs.get("cache_creation_tokens"),
                )
            )
            reasoning_tok = _to_int(
                _first_non_none(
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
            status_code = _resolve_status_code(attrs)
            is_error = (
                span.status.code == Status.STATUS_CODE_ERROR
                or (status_code is not None and status_code >= 400)
            )
            has_usage = (input_tok + output_tok + cache_read + cache_create) > 0 or cost_usd is not None

            # Ignore non-GenAI spans cleanly
            if not has_usage and not (is_error and model != "unknown"):
                continue

            occurred_at = _ns_to_datetime(span.end_time_unix_nano or span.start_time_unix_nano)
            duration_ms = _to_int(attrs.get("duration_ms"))
            if duration_ms <= 0 and span.end_time_unix_nano > span.start_time_unix_nano > 0:
                duration_ms = _to_int((span.end_time_unix_nano - span.start_time_unix_nano) // 1_000_000)

            user_identifier, account_uuid = _resolve_user(attrs, res_attrs)
            team_name = _resolve_team(attrs, res_attrs, default_team)
            surface = _resolve_surface(attrs, res_attrs)
            trace_hex = span.trace_id.hex() if span.trace_id else "unknown"
            session_id = _resolve_session(attrs, fallback=trace_hex)
            agent_type = _resolve_trace_agent_type(attrs, res_attrs)

            event_id = None
            if len(span.trace_id) == 16 and len(span.span_id) == 8 and any(span.trace_id) and any(span.span_id):
                event_id = hashlib.sha256(b"span:" + span.trace_id + span.span_id).digest()

            if is_error and not has_usage:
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
                        input_tokens=0,
                        output_tokens=0,
                        cache_read_tokens=0,
                        cache_creation_tokens=0,
                        cost_usd=None,
                        duration_ms=duration_ms,
                        status_code=status_code,
                        error_type=sanitize_error_type(
                            _resolve_error_raw(attrs) or span.status.message, status_code
                        ),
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

            if span.trace_id:
                emitted_traces.add(span.trace_id)

    return items
