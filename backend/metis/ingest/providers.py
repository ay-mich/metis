"""Provider OpenTelemetry signal catalog and dry-run test scenario runner.

Defines the exact OTLP endpoints, signals, capabilities, and Metis dashboard
mappings for every supported coding agent provider, plus a dry-run test runner
that exercises the real OTLP parser and server-side privacy allowlist.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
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

from metis.ingest.otlp import parse_otlp_logs, parse_otlp_metrics, parse_otlp_traces

VIEW_SPEND = {"tab": "spend", "label": "Spend & Tokens"}
VIEW_CACHE = {"tab": "cache", "label": "Cache Efficiency"}
VIEW_SEATS = {"tab": "seats", "label": "Seat Utilization"}
VIEW_ADOPTION = {"tab": "adoption", "label": "Weekly Adoption"}


PROVIDER_SPECS: dict[str, dict[str, Any]] = {
    "claude_code": {
        "id": "claude_code",
        "name": "Claude Code",
        "vendor": "Anthropic",
        "surfaces": "Terminal CLI & Claude Desktop",
        "transport": "OTLP/HTTP (Logs + Metrics)",
        "endpoints": ["/v1/logs", "/v1/metrics"],
        "summary": (
            "Full native OpenTelemetry support across CLI and Desktop. Emits per-request "
            "tokens, exact USD cost, prompt cache read/write tokens, tool decisions, and "
            "session/productivity metrics."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "native",
            "prompt_cache": "native",
            "tools": "native",
            "errors": "native",
            "sessions": "native",
            "active_time": "native",
            "loc_commits": "native",
        },
        "signals": [
            {
                "signal_name": "claude_code.api_request",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Requests & Tokens",
                "support": "native",
                "capture_key": "api_requests",
                "description": "Per-request model, input/output tokens, cache read/write tokens, cost_usd, and latency.",
                "metis_views": [VIEW_SPEND, VIEW_CACHE, VIEW_SEATS],
            },
            {
                "signal_name": "claude_code.api_request (cache_read / cache_creation)",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Prompt Cache",
                "support": "native",
                "capture_key": "cache_read",
                "description": "Prompt cache read and cache creation token counts used to compute hit ratio and savings.",
                "metis_views": [VIEW_CACHE, VIEW_SPEND],
            },
            {
                "signal_name": "claude_code.api_error",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "HTTP status code and sanitized error category (rate_limit, overloaded, timeout, etc.).",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "claude_code.tool_result / tool_decision",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "native",
                "capture_key": "tool_calls",
                "description": "Tool name, accept/reject decision, success state, and execution duration (args stripped).",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "claude_code.session.count",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "sessions",
                "description": "Delta session counter per developer and surface.",
                "metis_views": [VIEW_SEATS, VIEW_ADOPTION],
            },
            {
                "signal_name": "claude_code.active_time.total",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "active_time",
                "description": "Active coding seconds accumulated during CLI/Desktop sessions.",
                "metis_views": [VIEW_ADOPTION, VIEW_SEATS],
            },
            {
                "signal_name": "claude_code.lines_of_code.count",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Productivity",
                "support": "native",
                "capture_key": "loc",
                "description": "Delta lines added and removed during coding sessions.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "claude_code.commit.count / pull_request.count",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Productivity",
                "support": "native",
                "capture_key": "commits",
                "description": "Git commits and pull requests created via Claude Code.",
                "metis_views": [VIEW_ADOPTION],
            },
        ],
    },
    "codex": {
        "id": "codex",
        "name": "OpenAI Codex",
        "vendor": "OpenAI",
        "surfaces": "Codex CLI & ChatGPT Desktop (Local Codex)",
        "transport": "OTLP/HTTP (Logs + Metrics + Trace Timing)",
        "endpoints": ["/v1/logs", "/v1/metrics", "/v1/traces"],
        "summary": (
            "Native OTLP export configured via ~/.codex/config.toml. Emits streaming token "
            "usage (including reasoning & cached tokens) and tool approvals. USD cost is "
            "estimated from Metis's model_pricing table when cost_usd is omitted."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "estimated",
            "prompt_cache": "native",
            "tools": "native",
            "errors": "native",
            "sessions": "native",
            "active_time": "native",
            "loc_commits": "unsupported",
        },
        "signals": [
            {
                "signal_name": "codex.sse_event",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Requests & Tokens",
                "support": "native",
                "capture_key": "api_requests",
                "description": "Response completion event with input, output, reasoning, and cached token counts.",
                "metis_views": [VIEW_SPEND, VIEW_SEATS],
            },
            {
                "signal_name": "codex.sse_event (cached_token_count)",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Prompt Cache",
                "support": "native",
                "capture_key": "cache_read",
                "description": "OpenAI prompt cache read tokens mapped to Cache Efficiency.",
                "metis_views": [VIEW_CACHE],
            },
            {
                "signal_name": "model_pricing fallback (cost_usd)",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Cost",
                "support": "estimated",
                "capture_key": "cost",
                "description": "Codex does not emit cost_usd directly; Metis estimates USD spend using OpenAI model rates.",
                "metis_views": [VIEW_SPEND],
            },
            {
                "signal_name": "codex.api_request (HTTP >= 400)",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "Failed API attempts with status code and sanitized error bucket.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "codex.tool_decision / codex.tool_result",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "native",
                "capture_key": "tool_calls",
                "description": "Tool name, approval decision (approved/denied), success flag, and duration.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "codex.session.count / codex.active_time.total",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "sessions",
                "description": "Session and active time counters (distinct conversation.id fallback also supported).",
                "metis_views": [VIEW_SEATS, VIEW_ADOPTION],
            },
            {
                "signal_name": "LOC / Commits / PRs",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Productivity",
                "support": "unsupported",
                "capture_key": "loc",
                "description": "Not currently emitted by OpenAI Codex OTLP.",
                "metis_views": [VIEW_ADOPTION],
            },
        ],
    },
    "gemini_cli": {
        "id": "gemini_cli",
        "name": "Gemini / Antigravity (AGY)",
        "vendor": "Google",
        "surfaces": "AGY CLI, Antigravity App, IDE & Legacy Gemini CLI",
        "transport": "AGY Global Hooks + OTLP/HTTP",
        "endpoints": ["/v1/logs", "/v1/metrics"],
        "summary": (
            "Antigravity (AGY) streams sessions, model invocations with elapsed time, and tool calls via global "
            "hooks (~/.gemini/config/hooks.json). Token counts and USD cost are captured when "
            "using native Gemini CLI OTLP (gemini_cli.api_response), while AGY hooks currently "
            "report invocation/session/tool activity without per-call token counts."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "estimated",
            "prompt_cache": "native",
            "tools": "native",
            "errors": "native",
            "sessions": "native",
            "active_time": "native",
            "loc_commits": "native",
        },
        "signals": [
            {
                "signal_name": "agy.api_invocation / gemini_cli.api_response",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Requests & Tokens",
                "support": "via_hooks",
                "capture_key": "api_requests",
                "description": "Paired AGY invocation hooks record model, session, surface, and elapsed time. Native Gemini CLI OTLP also includes input, output, and reasoning tokens.",
                "metis_views": [VIEW_SPEND, VIEW_SEATS],
            },
            {
                "signal_name": "gemini_cli.api_response (cached_content_token_count)",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Prompt Cache",
                "support": "native",
                "capture_key": "cache_read",
                "description": "Gemini CLI reports cache token counts on API responses. Capture is observed when a request reports reused tokens. Antigravity invocation hooks do not supply these counts.",
                "metis_views": [VIEW_CACHE],
            },
            {
                "signal_name": "agy.tool_call / gemini_cli.tool_call",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "native",
                "capture_key": "tool_calls",
                "description": "Tool/function name and success status, with duration when the exporter provides it. Tool arguments are discarded.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "gemini_cli.api_error",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "API errors mapped to safe categories (rate_limit, auth_error, timeout, etc.).",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "agy.session_start / gemini_cli.session.count",
                "endpoint": "/v1/metrics",
                "additional_endpoints": ["/v1/logs"],
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "sessions",
                "description": "Antigravity SessionStart hooks and Gemini CLI session counters are recorded. Request session IDs provide coverage when a separate session counter has not arrived.",
                "metis_views": [VIEW_SEATS, VIEW_ADOPTION],
            },
            {
                "signal_name": "gemini_cli.active_time / gemini_cli.lines.changed",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Productivity",
                "support": "native",
                "capture_key": "active_time_or_loc",
                "description": "Tracks stored active-time or lines-changed measurements from compatible exporters. Antigravity invocation elapsed time is a separate request measure.",
                "metis_views": [{"tab": "productivity", "label": "Productivity"}],
            },
        ],
    },
    "openrouter": {
        "id": "openrouter",
        "name": "OpenRouter Broadcast",
        "vendor": "OpenRouter",
        "surfaces": "Any Client / API (Server-Side Broadcast)",
        "transport": "OTLP/HTTP Traces (/v1/traces)",
        "endpoints": ["/v1/traces"],
        "summary": (
            "Server-side OTLP trace broadcast pushed from OpenRouter's cloud to Metis /v1/traces. "
            "Provides exact billed USD cost, prompt/completion tokens, and cache reads across any "
            "model with zero developer laptop configuration. Does not emit local IDE tool calls."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "native",
            "prompt_cache": "native",
            "tools": "unsupported",
            "errors": "native",
            "sessions": "native",
            "active_time": "unsupported",
            "loc_commits": "unsupported",
        },
        "signals": [
            {
                "signal_name": "gen_ai.usage.input_tokens / output_tokens",
                "endpoint": "/v1/traces",
                "signal_type": "trace_span",
                "category": "Requests & Tokens",
                "support": "native",
                "capture_key": "api_requests",
                "description": "Root generation span tokens & latency (child provider-retry spans auto-deduplicated).",
                "metis_views": [VIEW_SPEND, VIEW_SEATS],
            },
            {
                "signal_name": "gen_ai.usage.cost / openrouter.cost",
                "endpoint": "/v1/traces",
                "signal_type": "trace_span",
                "category": "Cost",
                "support": "native",
                "capture_key": "cost",
                "description": "Exact USD cost billed by OpenRouter (requires Cost metadata toggle enabled in OpenRouter).",
                "metis_views": [VIEW_SPEND],
            },
            {
                "signal_name": "gen_ai.usage.cache_read_input_tokens",
                "endpoint": "/v1/traces",
                "signal_type": "trace_span",
                "category": "Prompt Cache",
                "support": "native",
                "capture_key": "cache_read",
                "description": "Cached prompt tokens returned by upstream providers.",
                "metis_views": [VIEW_CACHE],
            },
            {
                "signal_name": "Span Status ERROR / http.response.status_code",
                "endpoint": "/v1/traces",
                "signal_type": "trace_span",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "Failed generation spans bucketed into safe error categories.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "Local Tool Calls / Active Coding Time",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "unsupported",
                "capture_key": "tool_calls",
                "description": "OpenRouter is an API gateway and does not observe local IDE/CLI tool executions.",
                "metis_views": [VIEW_ADOPTION],
            },
        ],
    },
    "github_copilot": {
        "id": "github_copilot",
        "name": "VS Code (GitHub Copilot)",
        "vendor": "GitHub / Microsoft",
        "surfaces": "VS Code IDE (Copilot Chat & Agent)",
        "transport": "OTLP/HTTP (Traces + Logs + Metrics)",
        "endpoints": ["/v1/traces", "/v1/logs", "/v1/metrics"],
        "summary": (
            "Native OpenTelemetry in VS Code Copilot Chat configured via User settings.json or "
            "enterprise managed-settings.json. Streams GenAI spans with token usage and tool calls; "
            "USD spend is estimated via Metis's model_pricing table."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "estimated",
            "prompt_cache": "native",
            "tools": "native",
            "errors": "native",
            "sessions": "native",
            "active_time": "unsupported",
            "loc_commits": "unsupported",
        },
        "signals": [
            {
                "signal_name": "gen_ai.* spans / github.copilot.api_request",
                "endpoint": "/v1/traces",
                "signal_type": "trace_span",
                "category": "Requests & Tokens",
                "support": "native",
                "capture_key": "api_requests",
                "description": "Model name, input/output tokens, and request duration from Copilot Chat & Agent.",
                "metis_views": [VIEW_SPEND, VIEW_SEATS],
            },
            {
                "signal_name": "gen_ai.usage.cache_read_input_tokens",
                "endpoint": "/v1/traces",
                "signal_type": "trace_span",
                "category": "Prompt Cache",
                "support": "native",
                "capture_key": "cache_read",
                "description": "Prompt cache read tokens when reported by the backing model.",
                "metis_views": [VIEW_CACHE],
            },
            {
                "signal_name": "model_pricing fallback (cost_usd)",
                "endpoint": "/v1/traces",
                "signal_type": "trace_span",
                "category": "Cost",
                "support": "estimated",
                "capture_key": "cost",
                "description": "Estimated API equivalent cost computed from token counts and model pricing.",
                "metis_views": [VIEW_SPEND],
            },
            {
                "signal_name": "github.copilot.tool_call",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "native",
                "capture_key": "tool_calls",
                "description": "Agent tool invocations (readFile, runCommand, etc.) with success and duration.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "github.copilot.api_error",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "Copilot API errors mapped to safe error types.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "github.copilot.session.count",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "sessions",
                "description": "Chat/agent session counter.",
                "metis_views": [VIEW_SEATS, VIEW_ADOPTION],
            },
        ],
    },
    "opencode": {
        "id": "opencode",
        "name": "OpenCode",
        "vendor": "OpenCode",
        "surfaces": "OpenCode V2 CLI & Background Service",
        "transport": "OTLP/HTTP (Logs + Metrics via @devtheops/opencode-plugin-otel)",
        "endpoints": ["/v1/logs", "/v1/metrics"],
        "summary": (
            "Full Claude-Code-grade telemetry via OpenCode V2 inline plugin options in "
            "~/.config/opencode/opencode.json. Streams per-step tokens, exact USD cost, "
            "cache reads, tool results/decisions, and session counters."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "native",
            "prompt_cache": "native",
            "tools": "native",
            "errors": "native",
            "sessions": "native",
            "active_time": "native",
            "loc_commits": "unsupported",
        },
        "signals": [
            {
                "signal_name": "api_request (service.name=opencode)",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Requests & Tokens",
                "support": "native",
                "capture_key": "api_requests",
                "description": "Per-step model, input/output/reasoning tokens, cost_usd, and latency.",
                "metis_views": [VIEW_SPEND, VIEW_SEATS],
            },
            {
                "signal_name": "api_request (cache_read / cache_creation)",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Prompt Cache",
                "support": "native",
                "capture_key": "cache_read",
                "description": "Prompt cache hits and writes across OpenCode turns.",
                "metis_views": [VIEW_CACHE],
            },
            {
                "signal_name": "api_error",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "Failed LLM steps with sanitized error category.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "tool_result / tool_decision",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "native",
                "capture_key": "tool_calls",
                "description": "Tool execution outcomes, permission decisions (accept/reject), and duration.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "opencode.session.count / session.created",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "sessions",
                "description": "Delta session counter per developer.",
                "metis_views": [VIEW_SEATS, VIEW_ADOPTION],
            },
        ],
    },
    "cursor": {
        "id": "cursor",
        "name": "Cursor",
        "vendor": "Cursor",
        "surfaces": "Cursor IDE (Enterprise OTLP Export)",
        "transport": "OTLP/HTTP (Logs + Metrics)",
        "endpoints": ["/v1/logs", "/v1/metrics"],
        "summary": (
            "Configured once in Cursor Enterprise Team Settings → OpenTelemetry Export. "
            "Streams org-wide API requests, cost, tool calls, and session counts with zero "
            "developer laptop setup."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "native",
            "prompt_cache": "native",
            "tools": "native",
            "errors": "native",
            "sessions": "native",
            "active_time": "native",
            "loc_commits": "unsupported",
        },
        "signals": [
            {
                "signal_name": "cursor.api_request",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Requests & Tokens",
                "support": "native",
                "capture_key": "api_requests",
                "description": "Model, input/output tokens, cache tokens, and cost per Cursor request.",
                "metis_views": [VIEW_SPEND, VIEW_SEATS],
            },
            {
                "signal_name": "cursor.api_error",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "Cursor API errors bucketed into safe categories.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "cursor.tool_call / cursor.tool_result",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "native",
                "capture_key": "tool_calls",
                "description": "Agent tool and MCP calls with duration and success status.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "cursor.session.count / active_time.total",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "sessions",
                "description": "Session and active time counters.",
                "metis_views": [VIEW_SEATS, VIEW_ADOPTION],
            },
        ],
    },
    "cline": {
        "id": "cline",
        "name": "Cline",
        "vendor": "Cline",
        "surfaces": "VS Code, JetBrains & Cline CLI",
        "transport": "OTLP/HTTP (Logs + Metrics)",
        "endpoints": ["/v1/logs", "/v1/metrics"],
        "summary": (
            "Native built-in OpenTelemetry exporter enabled via CLINE_OTEL_* environment "
            "variables. Exports token counts, cache hit rates, tool calls, and API errors."
        ),
        "capabilities": {
            "tokens": "native",
            "cost": "estimated",
            "prompt_cache": "native",
            "tools": "native",
            "errors": "native",
            "sessions": "native",
            "active_time": "native",
            "loc_commits": "unsupported",
        },
        "signals": [
            {
                "signal_name": "cline.api_request",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Requests & Tokens",
                "support": "native",
                "capture_key": "api_requests",
                "description": "Per-request model, input/output tokens, cache read tokens, and latency.",
                "metis_views": [VIEW_SPEND, VIEW_CACHE, VIEW_SEATS],
            },
            {
                "signal_name": "cline.api_error",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Errors",
                "support": "native",
                "capture_key": "api_errors",
                "description": "Provider API error diagnostics mapped to safe error types.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "cline.tool_call / cline.tool_result",
                "endpoint": "/v1/logs",
                "signal_type": "log_event",
                "category": "Tool Calls",
                "support": "native",
                "capture_key": "tool_calls",
                "description": "Tool invocations with success status and duration.",
                "metis_views": [VIEW_ADOPTION],
            },
            {
                "signal_name": "cline.session.count / active_time.total",
                "endpoint": "/v1/metrics",
                "signal_type": "metric",
                "category": "Sessions & Activity",
                "support": "native",
                "capture_key": "sessions",
                "description": "Task/session counters and active coding duration.",
                "metis_views": [VIEW_SEATS, VIEW_ADOPTION],
            },
        ],
    },
}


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


def _serialize_item(item: Any) -> dict[str, Any]:
    raw = asdict(item)
    out: dict[str, Any] = {"item_type": type(item).__name__}
    for k, v in raw.items():
        if k in {"org_id", "event_id"}:
            continue
        if isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def run_provider_test_scenario(agent_id: str) -> dict[str, Any]:
    """Run an in-memory dry-run OTLP scenario for `agent_id` through the real parser.

    Injects canary secrets into disallowed fields (`prompt`, `tool_parameters`,
    `function_args`, `gen_ai.prompt`, `gen_ai.completion`) and asserts that
    Metis's server-side allowlist strips every single one before persistence.
    """
    if agent_id not in PROVIDER_SPECS:
        raise ValueError(f"Unknown provider: {agent_id}")

    org_id = uuid4()
    canary = "METIS_PRIVACY_CANARY_SECRET_98765"
    now_ns = int(datetime.now(UTC).timestamp() * 1_000_000_000)

    endpoint = "/v1/logs"
    injected_sensitive_fields: list[str] = []
    parsed_items: list[Any] = []
    scenario_summary = ""

    if agent_id == "openrouter":
        endpoint = "/v1/traces"
        scenario_summary = "Simulated OpenRouter Broadcast OTLP trace (root generation + child retry span)"
        injected_sensitive_fields = ["gen_ai.prompt", "gen_ai.completion", "gen_ai.input.messages"]
        trace_id = b"\xaa" * 16
        req = ExportTraceServiceRequest(
            resource_spans=[
                ResourceSpans(
                    resource=Resource(attributes=[_kv("service.name", "openrouter")]),
                    scope_spans=[
                        ScopeSpans(
                            spans=[
                                Span(
                                    trace_id=trace_id,
                                    span_id=b"\xbb" * 8,
                                    name="openrouter.generation",
                                    start_time_unix_nano=now_ns - 1_200_000_000,
                                    end_time_unix_nano=now_ns,
                                    status=Status(code=Status.STATUS_CODE_OK),
                                    attributes=[
                                        _kv("gen_ai.response.model", "anthropic/claude-sonnet-4"),
                                        _kv("gen_ai.usage.input_tokens", 1400),
                                        _kv("gen_ai.usage.output_tokens", 320),
                                        _kv("gen_ai.usage.cache_read_input_tokens", 4200),
                                        _kv("gen_ai.usage.cost", 0.0094),
                                        _kv("user.id", "test-dev@example.com"),
                                        _kv("session.id", "dryrun-or-1"),
                                        _kv("gen_ai.prompt", canary),
                                        _kv("gen_ai.completion", canary),
                                        _kv("gen_ai.input.messages", canary),
                                    ],
                                )
                            ]
                        )
                    ],
                )
            ]
        )
        parsed_items = parse_otlp_traces(
            req.SerializeToString(), "application/x-protobuf", org_id=org_id
        )

    elif agent_id == "github_copilot":
        endpoint = "/v1/traces"
        scenario_summary = "Simulated VS Code GitHub Copilot Chat GenAI trace span"
        injected_sensitive_fields = ["gen_ai.prompt", "gen_ai.completion"]
        req = ExportTraceServiceRequest(
            resource_spans=[
                ResourceSpans(
                    resource=Resource(
                        attributes=[
                            _kv("service.name", "copilot-chat"),
                            _kv("user.email", "test-dev@example.com"),
                        ]
                    ),
                    scope_spans=[
                        ScopeSpans(
                            spans=[
                                Span(
                                    trace_id=b"\xcc" * 16,
                                    span_id=b"\xdd" * 8,
                                    name="copilot.chat.turn",
                                    start_time_unix_nano=now_ns - 950_000_000,
                                    end_time_unix_nano=now_ns,
                                    status=Status(code=Status.STATUS_CODE_OK),
                                    attributes=[
                                        _kv("gen_ai.request.model", "gpt-4.1"),
                                        _kv("gen_ai.usage.input_tokens", 1850),
                                        _kv("gen_ai.usage.output_tokens", 410),
                                        _kv("gen_ai.usage.cache_read_input_tokens", 1200),
                                        _kv("session.id", "dryrun-copilot-1"),
                                        _kv("gen_ai.prompt", canary),
                                        _kv("gen_ai.completion", canary),
                                    ],
                                )
                            ]
                        )
                    ],
                )
            ]
        )
        parsed_items = parse_otlp_traces(
            req.SerializeToString(), "application/x-protobuf", org_id=org_id
        )

    else:
        # Log-based providers (Claude Code, Codex, Gemini/AGY, OpenCode, Cursor, Cline)
        log_configs: dict[str, tuple[str, str, list[LogRecord]]] = {
            "claude_code": (
                "claude-code",
                "Simulated Claude Code OTLP api_request + tool_result + session metric",
                [
                    LogRecord(
                        time_unix_nano=now_ns,
                        body=AnyValue(string_value=canary),
                        attributes=[
                            _kv("event.name", "claude_code.api_request"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-claude-1"),
                            _kv("model", "claude-sonnet-4-20250514"),
                            _kv("input_tokens", 1600),
                            _kv("output_tokens", 480),
                            _kv("cache_read_tokens", 8400),
                            _kv("cache_creation_tokens", 600),
                            _kv("cost_usd", 0.0168),
                            _kv("duration_ms", 1420),
                            _kv("prompt", canary),
                            _kv("assistant_response", canary),
                        ],
                    ),
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "claude_code.tool_result"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-claude-1"),
                            _kv("tool_name", "Edit"),
                            _kv("decision", "accept"),
                            _kv("success", True),
                            _kv("duration_ms", 210),
                            _kv("tool_parameters", canary),
                        ],
                    ),
                ],
            ),
            "codex": (
                "codex",
                "Simulated OpenAI Codex sse_event (with reasoning & cached tokens) + tool_decision",
                [
                    LogRecord(
                        time_unix_nano=now_ns,
                        body=AnyValue(string_value=canary),
                        attributes=[
                            _kv("event.name", "codex.sse_event"),
                            _kv("event.kind", "response.completed"),
                            _kv("conversation.id", "dryrun-codex-1"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("model", "gpt-5"),
                            _kv("input_token_count", 2200),
                            _kv("output_token_count", 520),
                            _kv("reasoning_token_count", 310),
                            _kv("cached_token_count", 1500),
                            _kv("duration_ms", 1680),
                            _kv("prompt", canary),
                        ],
                    ),
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "codex.tool_decision"),
                            _kv("conversation.id", "dryrun-codex-1"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("tool_name", "shell"),
                            _kv("decision", "approved"),
                            _kv("arguments", canary),
                        ],
                    ),
                ],
            ),
            "gemini_cli": (
                "antigravity-desktop",
                "Simulated Google Gemini / Antigravity api_response + tool_call + session metric",
                [
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "gemini_cli.api_response"),
                            _kv("sessionId", "dryrun-gemini-1"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("model", "gemini-2.5-pro"),
                            _kv("input_token_count", 2800),
                            _kv("output_token_count", 540),
                            _kv("thoughts_token_count", 260),
                            _kv("cached_content_token_count", 1900),
                            _kv("duration_ms", 1120),
                            _kv("prompt", canary),
                        ],
                    ),
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "gemini_cli.tool_call"),
                            _kv("sessionId", "dryrun-gemini-1"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("function_name", "edit_file"),
                            _kv("decision", "accept"),
                            _kv("success", True),
                            _kv("duration_ms", 145),
                            _kv("function_args", canary),
                        ],
                    ),
                ],
            ),
            "opencode": (
                "opencode",
                "Simulated OpenCode V2 plugin api_request + tool_result + session metric",
                [
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "api_request"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-opencode-1"),
                            _kv("model", "deepseek/deepseek-v4-flash-0731"),
                            _kv("input_tokens", 3200),
                            _kv("output_tokens", 280),
                            _kv("cache_read_tokens", 1800),
                            _kv("cost_usd", 0.0012),
                            _kv("duration_ms", 890),
                            _kv("prompt", canary),
                        ],
                    ),
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "tool_result"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-opencode-1"),
                            _kv("tool_name", "bash"),
                            _kv("success", True),
                            _kv("duration_ms", 310),
                            _kv("tool_parameters", canary),
                        ],
                    ),
                ],
            ),
            "cursor": (
                "cursor",
                "Simulated Cursor Enterprise OTLP api_request + tool_call",
                [
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "cursor.api_request"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-cursor-1"),
                            _kv("model", "claude-sonnet-4"),
                            _kv("input_tokens", 1900),
                            _kv("output_tokens", 360),
                            _kv("cache_read_tokens", 4100),
                            _kv("cost_usd", 0.0114),
                            _kv("duration_ms", 1040),
                            _kv("prompt", canary),
                        ],
                    ),
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "cursor.tool_call"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-cursor-1"),
                            _kv("tool_name", "edit_file"),
                            _kv("success", True),
                            _kv("duration_ms", 180),
                            _kv("arguments", canary),
                        ],
                    ),
                ],
            ),
            "cline": (
                "cline",
                "Simulated Cline OTLP api_request + tool_result",
                [
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "cline.api_request"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-cline-1"),
                            _kv("model", "claude-sonnet-4"),
                            _kv("input_tokens", 2100),
                            _kv("output_tokens", 410),
                            _kv("cache_read_tokens", 3200),
                            _kv("duration_ms", 1250),
                            _kv("prompt", canary),
                        ],
                    ),
                    LogRecord(
                        time_unix_nano=now_ns,
                        attributes=[
                            _kv("event.name", "cline.tool_result"),
                            _kv("user.email", "test-dev@example.com"),
                            _kv("session.id", "dryrun-cline-1"),
                            _kv("tool_name", "write_to_file"),
                            _kv("success", True),
                            _kv("duration_ms", 160),
                            _kv("tool_parameters", canary),
                        ],
                    ),
                ],
            ),
        }

        svc_name, scenario_summary, records = log_configs[agent_id]
        injected_sensitive_fields = ["prompt", "assistant_response", "tool_parameters / arguments / function_args"]
        log_req = ExportLogsServiceRequest(
            resource_logs=[
                ResourceLogs(
                    resource=Resource(
                        attributes=[
                            _kv("service.name", svc_name),
                            _kv("team.name", "DryRun"),
                        ]
                    ),
                    scope_logs=[ScopeLogs(log_records=records)],
                )
            ]
        )
        parsed_items = parse_otlp_logs(
            log_req.SerializeToString(), "application/x-protobuf", org_id=org_id
        )

        # Also test a session metric for log+metric providers
        metric_name = {
            "claude_code": "claude_code.session.count",
            "codex": "codex.session.count",
            "gemini_cli": "gemini_cli.session.count",
            "opencode": "opencode.session.count",
            "cursor": "cursor.session.count",
            "cline": "cline.session.count",
        }[agent_id]
        m_req = ExportMetricsServiceRequest(
            resource_metrics=[
                ResourceMetrics(
                    resource=Resource(attributes=[_kv("service.name", svc_name)]),
                    scope_metrics=[
                        ScopeMetrics(
                            metrics=[
                                Metric(
                                    name=metric_name,
                                    sum=Sum(
                                        data_points=[
                                            NumberDataPoint(
                                                time_unix_nano=now_ns,
                                                attributes=[
                                                    _kv("user.email", "test-dev@example.com"),
                                                    _kv("session.id", f"dryrun-{agent_id}-1"),
                                                ],
                                                as_int=1,
                                            )
                                        ]
                                    ),
                                )
                            ]
                        )
                    ],
                )
            ]
        )
        parsed_items.extend(
            parse_otlp_metrics(m_req.SerializeToString(), "application/x-protobuf", org_id=org_id)
        )

    serialized = [_serialize_item(it) for it in parsed_items]
    privacy_verified = canary not in json.dumps(serialized)

    return {
        "provider_id": agent_id,
        "provider_name": PROVIDER_SPECS[agent_id]["name"],
        "mode": "dry_run",
        "endpoint": endpoint,
        "scenario": scenario_summary,
        "passed": len(serialized) > 0 and privacy_verified,
        "privacy_verified": privacy_verified,
        "canary_stripped_fields": injected_sensitive_fields,
        "parsed_count": len(serialized),
        "parsed_items": serialized,
    }
