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

from metis.ingest.otlp import (
    decompress_body,
    parse_otlp_logs,
    parse_otlp_metrics,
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
