"""Auditable server-side privacy allowlist for OpenTelemetry ingestion.

Metis follows a strict default-deny policy at the ingestion boundary:
- ONLY attribute keys explicitly listed in ALLOWED_RESOURCE_ATTRS and
  ALLOWED_EVENT_ATTRS are extracted from incoming OTLP payloads.
- Raw log record bodies, user prompts (`prompt`), assistant responses
  (`assistant_response`), tool arguments (`tool_parameters`, `input`, `output`),
  source code snippets, and raw API bodies are NEVER extracted, logged, or stored.
- Error strings on `claude_code.api_error` are mapped to a fixed enum
  (`SAFE_ERROR_TYPES`) so free-text error messages cannot leak prompt/code fragments.
"""
from __future__ import annotations

from typing import Any

from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue

# Resource-level OTel attributes permitted for team/surface/version metadata.
ALLOWED_RESOURCE_ATTRS: frozenset[str] = frozenset(
    {
        "service.name",
        "service.version",
        "team.name",
        "team",
        "department",
        "organization.id",
        "user.email",
        "user.account_uuid",
        "user.id",
        "terminal.type",
        "client.surface",
    }
)

# Log-record and metric-datapoint attributes permitted for cost/usage analytics.
# Explicitly excludes: prompt, assistant_response, tool_parameters, raw_body,
# command, file_content, input, output, etc.
ALLOWED_EVENT_ATTRS: frozenset[str] = frozenset(
    {
        "event.name",
        "session.id",
        "user.email",
        "user.account_uuid",
        "user.id",
        "organization.id",
        "team.name",
        "team",
        "terminal.type",
        "client.surface",
        "model",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_read_input_tokens",
        "cache_creation_tokens",
        "cache_creation_input_tokens",
        "cost_usd",
        "duration_ms",
        "status_code",
        "error",
        "error_type",
        "tool_name",
        "decision",
        "success",
        "type",
    }
)

# Only these Claude Code structured log events are accepted; all others are ignored.
KNOWN_LOG_EVENTS: frozenset[str] = frozenset(
    {
        "claude_code.api_request",
        "claude_code.api_error",
        "claude_code.tool_result",
        "claude_code.tool_decision",
        "claude_code.user_prompt",
    }
)

# Fixed safe enum for api_error categorization.
SAFE_ERROR_TYPES: frozenset[str] = frozenset(
    {
        "rate_limit",
        "overloaded",
        "auth_error",
        "timeout",
        "server_error",
        "network_error",
        "bad_request",
        "unknown",
    }
)


def any_value_to_python(val: AnyValue) -> Any:
    kind = val.WhichOneof("value")
    if kind == "string_value":
        return val.string_value
    if kind == "int_value":
        return int(val.int_value)
    if kind == "double_value":
        return float(val.double_value)
    if kind == "bool_value":
        return bool(val.bool_value)
    return None


def extract_allowed_attrs(
    kv_list: list[KeyValue], allowlist: frozenset[str]
) -> dict[str, Any]:
    """Extract only allowlisted KeyValue pairs; drop everything else in memory."""
    out: dict[str, Any] = {}
    for kv in kv_list:
        if kv.key in allowlist:
            out[kv.key] = any_value_to_python(kv.value)
    return out


def sanitize_error_type(raw_error: Any, status_code: int | None) -> str:
    """Map raw error strings to a fixed safe enum so prompt/code fragments never leak."""
    if status_code == 429:
        return "rate_limit"
    if status_code == 529:
        return "overloaded"
    if status_code in (401, 403):
        return "auth_error"
    if status_code == 400:
        return "bad_request"
    if status_code and status_code >= 500:
        return "server_error"

    text = str(raw_error or "").lower()
    if "rate" in text or "429" in text:
        return "rate_limit"
    if "overload" in text or "529" in text:
        return "overloaded"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if "auth" in text or "401" in text or "403" in text:
        return "auth_error"
    if "network" in text or "connect" in text or "econn" in text:
        return "network_error"
    if "400" in text or "invalid" in text:
        return "bad_request"
    return "unknown"
