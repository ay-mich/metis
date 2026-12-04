"""Auditable server-side privacy allowlist for OpenTelemetry ingestion.

Metis follows a strict default-deny policy at the ingestion boundary:
- ONLY attribute keys explicitly listed in ALLOWED_RESOURCE_ATTRS and
  ALLOWED_EVENT_ATTRS are extracted from incoming OTLP payloads.
- Raw log record bodies, user prompts (`prompt`), assistant responses
  (`assistant_response`), tool arguments (`tool_parameters`, `function_args`,
  `arguments`, `input`, `output`), GenAI message bodies (`gen_ai.prompt`,
  `gen_ai.completion`, `gen_ai.input.messages`, `gen_ai.output.messages`),
  source code snippets, and raw API bodies are NEVER extracted, logged, or stored.
- Error strings on api_error events are mapped to a fixed enum
  (`SAFE_ERROR_TYPES`) so free-text error messages cannot leak prompt/code fragments.
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any

from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue

# Resource-level OTel attributes permitted for team/surface/version metadata.
ALLOWED_RESOURCE_ATTRS: frozenset[str] = frozenset(
    {
        "service.name",
        "service.version",
        "service.instance.id",
        "app.version",
        "codex_version",
        "team.name",
        "team",
        "department",
        "organization.id",
        "user.email",
        "user.account_uuid",
        "user.account_id",
        "account_id",
        "user.id",
        "enduser.id",
        "installation.id",
        "terminal.type",
        "client.surface",
        "gen_ai.system",
        "gen_ai.provider.name",
    }
)

# Log-record, metric-datapoint, and trace-span attributes permitted for cost/usage analytics.
# Explicitly excludes: prompt, assistant_response, tool_parameters, function_args,
# arguments, raw_body, command, file_content, input, output, gen_ai.prompt,
# gen_ai.completion, gen_ai.input.messages, gen_ai.output.messages, etc.
ALLOWED_EVENT_ATTRS: frozenset[str] = frozenset(
    {
        # Event & session correlation
        "event.name",
        "log.record.uid",
        "event.kind",
        "termination_reason",
        "session.id",
        "sessionId",
        "conversation.id",
        "conversation_id",
        "gen_ai.conversation.id",
        # User & org attribution
        "user.email",
        "user.account_uuid",
        "user.account_id",
        "account_id",
        "user.id",
        "enduser.id",
        "openrouter.user_id",
        "installation.id",
        "organization.id",
        "team.name",
        "team",
        "terminal.type",
        "client.surface",
        # Model & provider identifiers
        "model",
        "gen_ai.request.model",
        "gen_ai.response.model",
        "gen_ai.system",
        "gen_ai.provider.name",
        "gen_ai.operation.name",
        "gen_ai.tool.name",
        "gen_ai.tool.type",
        "github.copilot.tool.parameters.mcp_server_name_hash",
        "github.copilot.nano_aiu",
        "gen_ai.token.type",
        # Token counts (Claude Code, Codex CLI, Gemini CLI, OTel GenAI / OpenRouter)
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_read_input_tokens",
        "cache_creation_tokens",
        "cache_creation_input_tokens",
        "input_token_count",
        "output_token_count",
        "prompt_tokens",
        "completion_tokens",
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
        "usage.input_tokens",
        "usage.output_tokens",
        "usage.cached_tokens",
        "cached_token_count",
        "cached_content_token_count",
        "reasoning_token_count",
        "reasoning_tokens",
        "thoughts_token_count",
        "tool_token_count",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "gen_ai.usage.reasoning_tokens",
        "gen_ai.usage.reasoning.output_tokens",
        "gen_ai.usage.cache_read.input_tokens",
        "gen_ai.usage.cache_creation.input_tokens",
        "gen_ai.usage.prompt_tokens",
        "gen_ai.usage.completion_tokens",
        "gen_ai.usage.cache_read_input_tokens",
        "gen_ai.usage.cached_tokens",
        "gen_ai.usage.cache_creation_input_tokens",
        # Cost & latency
        "cost_usd",
        "gen_ai.usage.cost",
        "openrouter.cost",
        "duration_ms",
        "vscode.chat.user_interaction.result",
        "vscode.chat.user_interaction.timeToFirstProgress",
        "vscode.chat.user_interaction.timeToTermination",
        "total_tokens",
        "total_cost_usd",
        "total_messages",
        "latency_ms",
        "response_time_ms",
        "duration",
        "gen_ai.server.time_to_first_token",
        "gen_ai.response.time_to_first_chunk",
        "http.server.request.duration",
        # HTTP / error categorization (error strings are bucketed via sanitize_error_type)
        "status_code",
        "http.response.status_code",
        "error",
        "error_type",
        "error.type",
        "error.message",
        # Tool metadata (names & outcomes only — never arguments or output)
        "tool_name",
        "tool",
        "function_name",
        "decision",
        "success",
        "type",
    }
)

# Only these structured log events are accepted; all others are ignored.
KNOWN_LOG_EVENTS: frozenset[str] = frozenset(
    {
        # Claude Code (CLI & Desktop)
        "claude_code.api_request",
        "claude_code.api_error",
        "claude_code.tool_result",
        "claude_code.tool_decision",
        "claude_code.user_prompt",
        # OpenAI Codex (CLI & Desktop local runs)
        "codex.api_request",
        "codex.sse_event",
        "codex.tool_decision",
        "codex.tool_result",
        "codex.user_prompt",
        "codex.conversation_starts",
        # Gemini / Antigravity (AGY)
        "gemini_cli.api_response",
        "gemini_cli.api_request",
        "gemini_cli.api_error",
        "gemini_cli.agent.recovery_attempt",
        "gemini_cli.tool_call",
        "gemini_cli.user_prompt",
        "gemini_cli.config",
        "agy.api_invocation",
        "agy.tool_call",
        "agy.session_start",
        "agy.run_ended",
        # VS Code (GitHub Copilot)
        "github.copilot.api_request",
        "github.copilot.api_error",
        "github.copilot.tool_call",
        "github.copilot.user_feedback",
        # OpenCode (supports both prefixed and @devtheops/opencode-plugin-otel bare names)
        "opencode.api_request",
        "opencode.api_error",
        "opencode.tool_call",
        "opencode.tool_result",
        "opencode.user_prompt",
        "api_request",
        "api_error",
        "tool_result",
        "tool_decision",
        "user_prompt",
        "session.created",
        "session.idle",
        "session.error",
        "commit",
        # Cursor
        "cursor.api_request",
        "cursor.api_error",
        "cursor.tool_call",
        "cursor.tool_result",
        "cursor.agent_session",
        # Cline
        "cline.api_request",
        "cline.api_error",
        "cline.tool_call",
        "cline.tool_result",
        "cline.task_started",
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

_IDENTIFIER_ATTRS = frozenset(
    {
        "user.email", "user.account_uuid", "user.account_id", "account_id", "user.id",
        "enduser.id", "installation.id", "organization.id", "openrouter.user_id", "session.id",
        "sessionId", "conversation.id", "conversation_id", "gen_ai.conversation.id",
        "log.record.uid", "tool_name", "function_name", "model", "gen_ai.request.model",
        "gen_ai.response.model",
    }
)
REDACTED_CREDENTIAL_MARKER = "[REDACTED_CREDENTIAL]"

_CREDENTIAL_TEXT = re.compile(
    r"(?:"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"(?:(?:\r?\n(?:Proc-Type|DEK-Info):[^\r\n]*)+\r?\n)?"
    r"(?:(?:\r?\n[A-Za-z0-9+/]{4,}={0,2})*\r?\n-----END [A-Z ]*PRIVATE KEY-----"
    r"|(?:\r?\n[A-Za-z0-9+/]{16,}={0,2}(?=\r?\n|\Z))*)"
    r"|(?i:mt_live_[A-Za-z0-9_-]{8,})"
    r"|(?i:mts_[A-Za-z0-9_-]{16,})"
    r"|(?P<auth>(?i:\b(?:proxy-)?authorization)[\"']?[ \t]*:[ \t]*[\"']?)"
    r"(?i:(?:Bearer|Basic)[ \t]+)[A-Za-z0-9._~+/-]+=*"
    r"|(?i:\bBearer[ \t]+)(?=[A-Za-z0-9._~+/-]{12,})"
    r"(?=[A-Za-z0-9._~+/-]*[0-9._~+/-])[A-Za-z0-9._~+/-]+=*"
    r"|(?i:\b(?:github_pat_|gh[pousr]_|xox[baprs]-)[A-Za-z0-9_-]{8,})"
    r"|(?i:\bsk-(?:[A-Za-z0-9]+-[A-Za-z0-9_-]{8,}|[A-Za-z0-9_-]{20,}))(?![A-Za-z0-9_-])"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\b(?:(?:sk|rk)_(?:live|test)_|whsec_|glpat-|hf_|pypi-|npm_)[A-Za-z0-9_-]{16,}"
    r"|\bAIza[0-9A-Za-z_-]{30,}\b"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|(?P<scheme>://)[^:/\s\"'@]+:[^/\s\"'@]+@"
    r")"
)
_BASIC_CREDENTIAL_TEXT = re.compile(r"(?i:\bBasic[ \t]+)([A-Za-z0-9+/]{4,}={0,2})(?![\w+/=-])")
_SECRET_FIELDS = frozenset({
    "authorization", "proxyauthorization", "apikey", "xapikey", "accesstoken", "refreshtoken",
    "clientsecret", "password", "privatekey", "secretaccesskey", "token",
})
_FIELD_SEPARATORS = str.maketrans("", "", "-_")
_MAX_ENCODED_JSON_DEPTH = 4


class _JSONObject(list[tuple[str, Any]]):
    """Keep duplicate names visible until each member has been inspected."""


def _replace_credential(match: re.Match[str]) -> str:
    if scheme := match["scheme"]:
        return scheme + REDACTED_CREDENTIAL_MARKER + "@"
    return (match["auth"] or "") + REDACTED_CREDENTIAL_MARKER


def _is_basic_credential(encoded: str) -> bool:
    try:
        decoded = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
    except ValueError:
        return False
    return b":" in decoded and all(byte >= 32 and byte != 127 for byte in decoded)


def _redact_unstructured_text(text: str) -> str:
    redacted = _CREDENTIAL_TEXT.sub(_replace_credential, text)
    return _BASIC_CREDENTIAL_TEXT.sub(
        lambda match: REDACTED_CREDENTIAL_MARKER if _is_basic_credential(match[1]) else match[0],
        redacted,
    )


def _redact_structured_text(text: str, encoded_depth: int = 0) -> str | None:
    """Use field names for structured secrets and preserve valid JSON."""
    if not text.lstrip().startswith(("{", "[")):
        return None
    changed = False

    if encoded_depth == _MAX_ENCODED_JSON_DEPTH:
        # Discard opaque nested structures once further decoding would exceed the work budget.
        return REDACTED_CREDENTIAL_MARKER

    def is_secret_field(value: Any) -> bool:
        return isinstance(value, str) and value.lower().translate(_FIELD_SEPARATORS) in _SECRET_FIELDS

    def redact_values(value: Any) -> Any:
        nonlocal changed
        if isinstance(value, str):
            redacted = _redact_structured_text(value, encoded_depth + 1)
            if redacted is None:
                redacted = _redact_unstructured_text(value)
            changed |= redacted != value
            return redacted
        if isinstance(value, _JSONObject):
            secret_attribute = any(key == "key" and is_secret_field(item) for key, item in value)
            record = {}
            for key, item in value:
                secret_field = is_secret_field(key) or (key == "value" and secret_attribute)
                if secret_field and item and item != REDACTED_CREDENTIAL_MARKER:
                    changed = True
                    item = REDACTED_CREDENTIAL_MARKER
                record[redact_values(key)] = redact_values(item)
            return record
        if isinstance(value, list):
            if len(value) == 2 and is_secret_field(value[0]) and value[1] and value[1] != REDACTED_CREDENTIAL_MARKER:
                changed = True
                return [value[0], REDACTED_CREDENTIAL_MARKER]
            return [redact_values(item) for item in value]
        return value

    try:
        parsed = json.loads(text, object_pairs_hook=_JSONObject)
        value = redact_values(parsed)
        if not changed:
            return text
        serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        # Preserve escaped lone surrogates from JSON string values as JSON escapes.
        return serialized.encode("utf-8", errors="backslashreplace").decode("utf-8")
    except RecursionError:
        return REDACTED_CREDENTIAL_MARKER
    except ValueError:
        return None


def redact_credential_text(text: str) -> str:
    """Replace recognized secret/credential substrings with a non-sensitive placeholder."""
    structured = _redact_structured_text(text)
    if structured is not None:
        return structured
    return _redact_unstructured_text(text)


def contains_credential(text: str) -> bool:
    structured = _redact_structured_text(text)
    if structured is not None:
        return structured != text
    return _CREDENTIAL_TEXT.search(text) is not None or any(
        _is_basic_credential(match[1]) for match in _BASIC_CREDENTIAL_TEXT.finditer(text)
    )


def safe_metadata_text(raw: str, *, identifier: bool = False) -> str | None:
    """Keep short, single-line metadata and discard recognizable credential material."""
    value = raw.strip()
    if not value or len(value) > 4096 or not value.isprintable() or contains_credential(value):
        return None
    if identifier and not all(ch.isalnum() or ch in "@._:/+-%=" for ch in value):
        return None
    return value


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
            value = any_value_to_python(kv.value)
            if isinstance(value, str):
                value = safe_metadata_text(value, identifier=kv.key in _IDENTIFIER_ATTRS)
            if value is not None:
                out[kv.key] = value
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
    if "rate" in text or "429" in text or "quota" in text or "resource_exhausted" in text:
        return "rate_limit"
    if "overload" in text or "529" in text:
        return "overloaded"
    if "timeout" in text or "timed out" in text or "deadline" in text:
        return "timeout"
    if "auth" in text or "401" in text or "403" in text or "unauthenticated" in text:
        return "auth_error"
    if "network" in text or "connect" in text or "econn" in text:
        return "network_error"
    if "400" in text or "invalid" in text:
        return "bad_request"
    return "unknown"
