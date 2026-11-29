from __future__ import annotations

import gzip
import json
from decimal import Decimal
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
    AggregationTemporality,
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

from metis.ingest.otlp import (
    decompress_body,
    parse_otlp_logs,
    parse_otlp_metrics,
    parse_otlp_traces,
    sanitize_error_type,
)
from metis.models import ActivityMetric, ApiEvent, SeatPing, ToolEvent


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


def test_privacy_allowlist_strips_prompts_and_tool_args_protobuf() -> None:
    org_id = uuid4()
    secret_prompt = "SECRET_SOURCE_CODE_AND_API_KEY_12345"

    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "claude-code-desktop"),
                        _kv("service.version", "1.2.3"),
                        _kv("team.name", "Platform"),
                        _kv("secret.env.var", secret_prompt),
                    ]
                ),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            # 1. api_request with disallowed prompt/body fields
                            LogRecord(
                                body=AnyValue(string_value=secret_prompt),
                                attributes=[
                                    _kv("event.name", "claude_code.api_request"),
                                    _kv("user.email", "Alice@Acme.Dev"),
                                    _kv("session.id", "sess-1"),
                                    _kv("model", "claude-sonnet-4-20250514"),
                                    _kv("input_tokens", 1200),
                                    _kv("output_tokens", 450),
                                    _kv("cache_read_tokens", 9000),
                                    _kv("cache_creation_tokens", 500),
                                    _kv("cost_usd", 0.01425),
                                    _kv("duration_ms", 1800),
                                    _kv("prompt", secret_prompt),
                                    _kv("assistant_response", secret_prompt),
                                ],
                            ),
                            # 2. user_prompt event -> must become SeatPing with zero prompt text
                            LogRecord(
                                body=AnyValue(string_value=secret_prompt),
                                attributes=[
                                    _kv("event.name", "claude_code.user_prompt"),
                                    _kv("user.email", "alice@acme.dev"),
                                    _kv("prompt", secret_prompt),
                                ],
                            ),
                            # 3. tool_result with tool_parameters -> must drop parameters
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "claude_code.tool_result"),
                                    _kv("user.email", "alice@acme.dev"),
                                    _kv("session.id", "sess-1"),
                                    _kv("tool_name", "Bash"),
                                    _kv("decision", "accept"),
                                    _kv("success", True),
                                    _kv("duration_ms", 320),
                                    _kv("tool_parameters", f"curl -H {secret_prompt}"),
                                ],
                            ),
                            # 4. api_error with sensitive error text -> mapped to safe enum
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "claude_code.api_error"),
                                    _kv("user.email", "alice@acme.dev"),
                                    _kv("session.id", "sess-1"),
                                    _kv("model", "claude-sonnet-4-20250514"),
                                    _kv("status_code", 429),
                                    _kv("error", f"Rate limit exceeded for {secret_prompt}"),
                                ],
                            ),
                        ]
                    )
                ],
            )
        ]
    )

    compressed = gzip.compress(req.SerializeToString())
    raw = decompress_body(compressed, "gzip")
    items = parse_otlp_logs(raw, "application/x-protobuf", org_id=org_id)

    assert len(items) == 4
    # Ensure secret string does not appear anywhere in any parsed item
    for item in items:
        assert secret_prompt not in repr(item)

    api_req = items[0]
    assert isinstance(api_req, ApiEvent)
    assert api_req.user_identifier == "alice@acme.dev"
    assert api_req.team_name == "Platform"
    assert api_req.client_surface == "desktop"
    assert api_req.input_tokens == 1200
    assert api_req.cache_read_tokens == 9000
    assert api_req.cost_usd == Decimal("0.01425")

    ping = items[1]
    assert isinstance(ping, SeatPing)
    assert ping.user_identifier == "alice@acme.dev"

    tool = items[2]
    assert isinstance(tool, ToolEvent)
    assert tool.tool_name == "Bash"
    assert tool.decision == "accept"
    assert tool.success is True

    api_err = items[3]
    assert isinstance(api_err, ApiEvent)
    assert api_err.event_type == "api_error"
    assert api_err.error_type == "rate_limit"


def test_parse_otlp_logs_json() -> None:
    org_id = uuid4()
    payload = json.dumps(
        {
            "resourceLogs": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "claude-code"}}
                        ]
                    },
                    "scopeLogs": [
                        {
                            "logRecords": [
                                {
                                    "attributes": [
                                        {
                                            "key": "event.name",
                                            "value": {"stringValue": "claude_code.api_request"},
                                        },
                                        {
                                            "key": "user.email",
                                            "value": {"stringValue": "bob@acme.dev"},
                                        },
                                        {
                                            "key": "model",
                                            "value": {"stringValue": "claude-opus-4-20250514"},
                                        },
                                        {"key": "input_tokens", "value": {"intValue": "500"}},
                                        {"key": "output_tokens", "value": {"intValue": "200"}},
                                    ]
                                }
                            ]
                        }
                    ],
                }
            ]
        }
    ).encode("utf-8")

    items = parse_otlp_logs(payload, "application/json", org_id=org_id, default_team="Infra")
    assert len(items) == 1
    ev = items[0]
    assert isinstance(ev, ApiEvent)
    assert ev.user_identifier == "bob@acme.dev"
    assert ev.team_name == "Infra"
    assert ev.client_surface == "cli"
    assert ev.input_tokens == 500
    assert ev.output_tokens == 200


def test_parse_otlp_metrics_sessions_and_active_time() -> None:
    org_id = uuid4()
    req = ExportMetricsServiceRequest(
        resource_metrics=[
            ResourceMetrics(
                resource=Resource(attributes=[_kv("team.name", "Core")]),
                scope_metrics=[
                    ScopeMetrics(
                        metrics=[
                            Metric(
                                name="claude_code.session.count",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    data_points=[
                                        NumberDataPoint(
                                            attributes=[
                                                _kv("user.email", "dev1@acme.dev"),
                                                _kv("session.id", "s-99"),
                                            ],
                                            as_int=1,
                                        )
                                    ]
                                ),
                            ),
                            Metric(
                                name="claude_code.active_time.total",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    data_points=[
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev1@acme.dev")],
                                            as_double=420.5,
                                        )
                                    ]
                                ),
                            ),
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_metrics(req.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert len(items) == 2
    assert isinstance(items[0], ActivityMetric)
    assert items[0].metric_name == "sessions"
    assert items[0].value == 1.0
    assert isinstance(items[1], ActivityMetric)
    assert items[1].metric_name == "active_time_sec"
    assert items[1].value == 420.5


def test_sanitize_error_type_buckets() -> None:
    assert sanitize_error_type("anything", 429) == "rate_limit"
    assert sanitize_error_type("anything", 529) == "overloaded"
    assert sanitize_error_type("request timed out after 30s", None) == "timeout"
    assert sanitize_error_type("random sensitive stacktrace", None) == "unknown"


def test_codex_cli_and_desktop_otlp_logs_and_privacy() -> None:
    org_id = uuid4()
    secret = "CODEX_SECRET_CODE_SNIPPET_999"

    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "codex-desktop"),
                        _kv("app.version", "0.42.0"),
                        _kv("user.email", "dev@openai-user.test"),
                        _kv("team.name", "Core"),
                    ]
                ),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            # Bare api_request (200 OK, 0 tokens) should be skipped to avoid double count
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "codex.api_request"),
                                    _kv("conversation.id", "conv-1"),
                                    _kv("model", "gpt-5"),
                                    _kv("http.response.status_code", 200),
                                ]
                            ),
                            # Token-bearing sse_event -> ApiEvent(agent_type='codex')
                            LogRecord(
                                body=AnyValue(string_value=secret),
                                attributes=[
                                    _kv("event.name", "codex.sse_event"),
                                    _kv("event.kind", "response.completed"),
                                    _kv("conversation.id", "conv-1"),
                                    _kv("model", "gpt-5"),
                                    _kv("input_token_count", 2000),
                                    _kv("output_token_count", 500),
                                    _kv("reasoning_token_count", 300),
                                    _kv("cached_token_count", 1200),
                                    _kv("duration_ms", 1450),
                                    _kv("prompt", secret),
                                ],
                            ),
                            # Error api_request -> ApiEvent(event_type='api_error')
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "codex.api_request"),
                                    _kv("conversation.id", "conv-1"),
                                    _kv("model", "gpt-5"),
                                    _kv("http.response.status_code", 429),
                                    _kv("error.message", f"Rate limit hit: {secret}"),
                                ]
                            ),
                            # Tool decision with disallowed arguments
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "codex.tool_decision"),
                                    _kv("conversation.id", "conv-1"),
                                    _kv("tool_name", "shell"),
                                    _kv("decision", "approved"),
                                    _kv("arguments", f"cat {secret}"),
                                ]
                            ),
                            # User prompt -> SeatPing only
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "codex.user_prompt"),
                                    _kv("prompt", secret),
                                ]
                            ),
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_logs(req.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert len(items) == 4
    for item in items:
        assert secret not in repr(item)

    api_req = items[0]
    assert isinstance(api_req, ApiEvent)
    assert api_req.agent_type == "codex"
    assert api_req.client_surface == "desktop"
    assert api_req.session_id == "conv-1"
    assert api_req.input_tokens == 2000
    assert api_req.output_tokens == 800  # 500 output + 300 reasoning
    assert api_req.cache_read_tokens == 1200

    api_err = items[1]
    assert isinstance(api_err, ApiEvent)
    assert api_err.event_type == "api_error"
    assert api_err.error_type == "rate_limit"

    tool = items[2]
    assert isinstance(tool, ToolEvent)
    assert tool.tool_name == "shell"
    assert tool.decision == "accept"

    assert isinstance(items[3], SeatPing)


def test_gemini_cli_otlp_logs_metrics_and_privacy() -> None:
    org_id = uuid4()
    secret = "GEMINI_SECRET_PROMPT_888"

    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "gemini-cli"),
                        _kv("service.version", "0.9.1"),
                        _kv("user.email", "gdev@acme.dev"),
                    ]
                ),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "gemini_cli.api_response"),
                                    _kv("sessionId", "gem-sess-1"),
                                    _kv("model", "gemini-2.5-pro"),
                                    _kv("input_token_count", 3100),
                                    _kv("output_token_count", 600),
                                    _kv("thoughts_token_count", 250),
                                    _kv("cached_content_token_count", 1500),
                                    _kv("duration_ms", 980),
                                    _kv("prompt", secret),
                                ]
                            ),
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "gemini_cli.tool_call"),
                                    _kv("sessionId", "gem-sess-1"),
                                    _kv("function_name", "edit_file"),
                                    _kv("function_args", f'{{"content": "{secret}"}}'),
                                    _kv("decision", "accept"),
                                    _kv("success", True),
                                    _kv("duration_ms", 120),
                                ]
                            ),
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "gemini_cli.api_error"),
                                    _kv("sessionId", "gem-sess-1"),
                                    _kv("model", "gemini-2.5-pro"),
                                    _kv("status_code", 429),
                                    _kv("error", f"RESOURCE_EXHAUSTED {secret}"),
                                ]
                            ),
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_logs(req.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert len(items) == 3
    for item in items:
        assert secret not in repr(item)

    api_req = items[0]
    assert isinstance(api_req, ApiEvent)
    assert api_req.agent_type == "gemini_cli"
    assert api_req.session_id == "gem-sess-1"
    assert api_req.input_tokens == 3100
    assert api_req.output_tokens == 850  # 600 + 250 thoughts
    assert api_req.cache_read_tokens == 1500

    tool = items[1]
    assert isinstance(tool, ToolEvent)
    assert tool.tool_name == "edit_file"
    assert tool.decision == "accept"
    assert tool.success is True

    api_err = items[2]
    assert isinstance(api_err, ApiEvent)
    assert api_err.event_type == "api_error"
    assert api_err.error_type == "rate_limit"


def test_openrouter_broadcast_otlp_traces_dedup_and_privacy() -> None:
    org_id = uuid4()
    secret = "OPENROUTER_SECRET_COMPLETION_777"
    trace_id = b"\x01" * 16
    root_span_id = b"\x02" * 8
    child_span_id = b"\x03" * 8

    req = ExportTraceServiceRequest(
        resource_spans=[
            ResourceSpans(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "openrouter"),
                    ]
                ),
                scope_spans=[
                    ScopeSpans(
                        spans=[
                            # Child provider-attempt span listed FIRST to verify root-priority dedup
                            Span(
                                trace_id=trace_id,
                                span_id=child_span_id,
                                parent_span_id=root_span_id,
                                name="provider.attempt",
                                start_time_unix_nano=1_700_000_000_000_000_000,
                                end_time_unix_nano=1_700_000_001_000_000_000,
                                attributes=[
                                    _kv("gen_ai.request.model", "anthropic/claude-sonnet-4"),
                                    _kv("gen_ai.usage.input_tokens", 1000),
                                    _kv("gen_ai.usage.output_tokens", 200),
                                ],
                            ),
                            # Root generation span with full usage, cost, and disallowed prompt/completion
                            Span(
                                trace_id=trace_id,
                                span_id=root_span_id,
                                name="openrouter.generation",
                                start_time_unix_nano=1_700_000_000_000_000_000,
                                end_time_unix_nano=1_700_000_001_500_000_000,
                                status=Status(code=Status.STATUS_CODE_OK),
                                attributes=[
                                    _kv("gen_ai.response.model", "anthropic/claude-sonnet-4"),
                                    _kv("gen_ai.usage.input_tokens", 1000),
                                    _kv("gen_ai.usage.output_tokens", 250),
                                    _kv("gen_ai.usage.cache_read_input_tokens", 4000),
                                    _kv("gen_ai.usage.cost", 0.0085),
                                    _kv("user.id", "home-dev@example.com"),
                                    _kv("session.id", "or-sess-42"),
                                    _kv("gen_ai.prompt", secret),
                                    _kv("gen_ai.completion", secret),
                                    _kv("gen_ai.input.messages", secret),
                                ],
                            ),
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_traces(req.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert len(items) == 1
    ev = items[0]
    assert secret not in repr(ev)
    assert isinstance(ev, ApiEvent)
    assert ev.agent_type == "openrouter"
    assert ev.client_surface == "api"
    assert ev.model == "anthropic/claude-sonnet-4"
    assert ev.user_identifier == "home-dev@example.com"
    assert ev.session_id == "or-sess-42"
    assert ev.input_tokens == 1000
    assert ev.output_tokens == 250
    assert ev.cache_read_tokens == 4000
    assert ev.cost_usd == Decimal("0.0085")
    assert ev.duration_ms == 1500


def test_render_install_script_is_valid_bash() -> None:
    import subprocess

    from metis.ingest.installer import render_install_script

    script = render_install_script("https://metis.example.com/")
    assert script.startswith("#!/usr/bin/env bash")
    assert "https://metis.example.com" in script
    assert "claude_code" in script
    assert "gemini_cli" in script
    assert "codex" in script
    assert "--mdm" in script
    assert "--uninstall" in script
    # Verify bash syntax cleanly parses with `bash -n`
    proc = subprocess.run(["bash", "-n"], check=False, input=script, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stderr


def test_copilot_opencode_cursor_and_cline_otlp_logs_and_privacy() -> None:
    org_id = uuid4()
    secret = "MULTI_AGENT_SECRET_PROMPT_444"

    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[
                        _kv("user.email", "eng@company.dev"),
                        _kv("team.name", "Product"),
                    ]
                ),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "github.copilot.api_request"),
                                    _kv("session.id", "cop-1"),
                                    _kv("gen_ai.request.model", "gpt-4.1"),
                                    _kv("gen_ai.usage.input_tokens", 800),
                                    _kv("gen_ai.usage.output_tokens", 200),
                                    _kv("prompt", secret),
                                ]
                            ),
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "opencode.api_request"),
                                    _kv("session.id", "oc-1"),
                                    _kv("model", "claude-sonnet-4"),
                                    _kv("input_tokens", 1200),
                                    _kv("output_tokens", 350),
                                    _kv("prompt", secret),
                                ]
                            ),
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "cursor.api_request"),
                                    _kv("session.id", "cur-1"),
                                    _kv("model", "claude-sonnet-4"),
                                    _kv("input_tokens", 900),
                                    _kv("output_tokens", 150),
                                    _kv("cost_usd", 0.005),
                                ]
                            ),
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "cline.api_request"),
                                    _kv("session.id", "cl-1"),
                                    _kv("model", "gemini-2.5-pro"),
                                    _kv("input_tokens", 1500),
                                    _kv("output_tokens", 400),
                                ]
                            ),
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "cursor.tool_call"),
                                    _kv("session.id", "cur-1"),
                                    _kv("tool_name", "edit_file"),
                                    _kv("success", True),
                                    _kv("arguments", secret),
                                ]
                            ),
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_logs(req.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert len(items) == 5
    for item in items:
        assert secret not in repr(item)

    assert [i.agent_type for i in items[:4] if isinstance(i, ApiEvent)] == [
        "github_copilot",
        "opencode",
        "cursor",
        "cline",
    ]
    assert isinstance(items[0], ApiEvent) and items[0].client_surface == "ide"
    assert isinstance(items[2], ApiEvent) and items[2].client_surface == "ide"
    assert isinstance(items[3], ApiEvent) and items[3].client_surface == "ide"
    assert isinstance(items[4], ToolEvent) and items[4].tool_name == "edit_file"


def test_log_record_identity_and_unavailable_cost_are_preserved() -> None:
    def make_record(cost=None):
        attributes = [
            {"key": "event.name", "value": {"stringValue": "claude_code.api_request"}},
            {"key": "log.record.uid", "value": {"stringValue": "fixture-log-uid"}},
            {"key": "input_tokens", "value": {"intValue": "-50"}},
        ]
        if cost is not None:
            attributes.append({"key": "cost_usd", "value": {"stringValue": cost}})
        return {"timeUnixNano": "1795843200000000000", "attributes": attributes}

    def parse(record):
        return parse_otlp_logs(
            json.dumps({"resourceLogs": [{"scopeLogs": [{"logRecords": [record]}]}]}).encode(),
            "application/json", uuid4(),
        )[0]

    missing = parse(make_record())
    zero = parse(make_record("0"))
    invalid = parse(make_record("Infinity"))
    assert isinstance(missing, ApiEvent)
    assert missing.cost_usd is None
    assert zero.cost_usd == Decimal(0)
    assert invalid.cost_usd is None
    assert missing.input_tokens == 0
    assert missing.event_id == zero.event_id == invalid.event_id
    assert len(missing.event_id) == 32 and b"fixture-log-uid" not in missing.event_id


def test_to_int_rejects_booleans() -> None:
    from metis.ingest.otlp import _to_int

    assert _to_int(True) == 0
    assert _to_int(False) == 0
    assert _to_int(True, default=7) == 7
    assert _to_int(42) == 42
    assert _to_int("123") == 123
    assert _to_int(-5) == 0
    assert _to_int(2_147_483_648) == 0


def test_parse_otlp_metrics_rejects_unbounded_values() -> None:
    org_id = uuid4()
    req = ExportMetricsServiceRequest(
        resource_metrics=[
            ResourceMetrics(
                resource=Resource(attributes=[_kv("service.name", "claude-code")]),
                scope_metrics=[
                    ScopeMetrics(
                        metrics=[
                            Metric(
                                name="claude_code.session.count",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    data_points=[
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                            as_int=1_000_001,  # exceeds 1_000_000 cap
                                        ),
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                            as_int=5,
                                        ),
                                    ]
                                ),
                            ),
                            Metric(
                                name="claude_code.commit.count",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    data_points=[
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                            as_int=2_000_000,  # exceeds 1_000_000 cap
                                        ),
                                    ]
                                ),
                            ),
                            Metric(
                                name="claude_code.pull_request.count",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    data_points=[
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                            as_int=1_500_000,  # exceeds 1_000_000 cap
                                        ),
                                    ]
                                ),
                            ),
                            Metric(
                                name="claude_code.active_time.total",
                                sum=Sum(
                                    aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                    data_points=[
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                            as_double=1e12,  # exceeds 1_000_000_000 cap
                                        ),
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                            as_double=float("inf"),
                                        ),
                                        NumberDataPoint(
                                            attributes=[_kv("user.email", "dev@acme.dev")],
                                            as_double=360.0,
                                        ),
                                    ]
                                ),
                            ),
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_metrics(req.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert len(items) == 2
    assert isinstance(items[0], ActivityMetric)
    assert items[0].metric_name == "sessions"
    assert items[0].value == 5.0
    assert isinstance(items[1], ActivityMetric)
    assert items[1].metric_name == "active_time_sec"
    assert items[1].value == 360.0


def test_parse_otlp_logs_truncates_unbounded_strings_and_rejects_bool_tokens() -> None:
    org_id = uuid4()
    long_email = "a" * 400 + "@acme.dev"
    long_team = "T" * 300
    long_session = "s" * 500
    long_model = "m" * 250

    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[
                        _kv("service.name", "claude-code"),
                        _kv("team.name", long_team),
                    ]
                ),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "claude_code.api_request"),
                                    _kv("user.email", long_email),
                                    _kv("session.id", long_session),
                                    _kv("model", long_model),
                                    _kv("input_tokens", True),
                                    _kv("output_tokens", 100),
                                ]
                            )
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_logs(req.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert len(items) == 1
    ev = items[0]
    assert isinstance(ev, ApiEvent)
    assert len(ev.user_identifier) == 256
    assert len(ev.team_name) == 120
    assert len(ev.session_id) == 256
    assert len(ev.model) == 128
    assert ev.input_tokens == 0
    assert ev.output_tokens == 100
