from __future__ import annotations

import gzip
import json
from decimal import Decimal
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

from metis.ingest.otlp import (
    decompress_body,
    parse_otlp_logs,
    parse_otlp_logs_with_observations,
    parse_otlp_metrics,
    parse_otlp_metrics_with_status,
    parse_otlp_traces,
    parse_otlp_traces_with_observations,
    sanitize_error_type,
)
from metis.ingest.stream import deserialize_item, serialize_item
from metis.models import (
    ActivityMetric,
    ApiEvent,
    ContentCapture,
    GenAiMetricPoint,
    SeatPing,
    ToolEvent,
)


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


def test_copilot_standard_trace_keeps_calls_tools_errors_and_usage_separate() -> None:
    private = "test-private-content-never-stored"
    trace_id, root_id = b"t" * 16, b"r" * 8

    def span(identifier: bytes, operation: str, attrs, *, parent=b"", error=False):
        return Span(
            trace_id=trace_id, span_id=identifier, parent_span_id=parent,
            start_time_unix_nano=1_700_000_000_000_000_000,
            end_time_unix_nano=1_700_000_001_000_000_000,
            status=Status(code=Status.STATUS_CODE_ERROR if error else Status.STATUS_CODE_OK),
            attributes=[_kv("gen_ai.operation.name", operation), _kv("gen_ai.response.model", "test-model"),
                        _kv("gen_ai.conversation.id", "test-session"), *attrs],
        )

    request_attrs = [
        _kv("gen_ai.usage.input_tokens", 1000), _kv("gen_ai.usage.output_tokens", 200),
        _kv("gen_ai.usage.cache_read.input_tokens", 800), _kv("gen_ai.usage.cache_creation.input_tokens", 50),
        _kv("gen_ai.usage.reasoning.output_tokens", 90), _kv("gen_ai.input.messages", private),
    ]
    request = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[_kv("service.name", "copilot-chat")]),
        scope_spans=[ScopeSpans(spans=[
            span(root_id, "invoke_agent", [_kv("gen_ai.usage.input_tokens", 2000)]),
            span(b"c" * 8, "chat", request_attrs, parent=root_id),
            span(b"e" * 8, "chat", request_attrs, parent=root_id, error=True),
            span(b"m" * 8, "execute_tool", [_kv("gen_ai.tool.name", "test_tool"),
                _kv("gen_ai.tool.type", "extension"),
                _kv("github.copilot.tool.parameters.mcp_server_name_hash", "a" * 64),
                _kv("gen_ai.tool.call.arguments", private)], parent=root_id),
        ])],
    )])
    items = parse_otlp_traces(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert [item.event_type for item in items if isinstance(item, ApiEvent)] == ["api_request", "api_error"]
    ok, failure, tool = items
    assert isinstance(ok, ApiEvent) and isinstance(failure, ApiEvent) and isinstance(tool, ToolEvent)
    assert (ok.input_tokens, ok.output_tokens, ok.cache_read_tokens, ok.cache_creation_tokens, ok.reasoning_tokens) == (
        150, 200, 800, 50, 90,
    )
    assert ok.duration_ms == failure.duration_ms == tool.duration_ms == 1000
    assert failure.reasoning_tokens == ok.reasoning_tokens
    assert tool.tool_name == "mcp__" + "a" * 64 + "__test_tool"
    assert private not in repr(items)


def test_observed_aggregate_metrics_validate_units_attribution_and_privacy() -> None:
    private = "test-private-content-in-metadata"
    start, end = 1_700_000_000_000_000_000, 1_700_000_001_000_000_000
    metric = Metric(name="gen_ai.client.inference.duration", unit="s", histogram=Histogram(
        aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE,
        data_points=[HistogramDataPoint(
            start_time_unix_nano=start, time_unix_nano=end, count=3, sum=1.2,
            bucket_counts=[1, 2], explicit_bounds=[0.2], attributes=[_kv("prompt", private)],
        )],
    ))
    req = ExportMetricsServiceRequest(resource_metrics=[ResourceMetrics(
        resource=Resource(attributes=[_kv("service.name", "antigravity"), _kv("service.instance.id", private)]),
        scope_metrics=[ScopeMetrics(metrics=[metric, Metric(name=private)])],
    )])
    result = parse_otlp_metrics_with_status(req.SerializeToString(), "application/x-protobuf", uuid4())
    assert len(result.items) == 1
    point = result.items[0]
    assert isinstance(point, GenAiMetricPoint)
    assert (point.agent_type, point.total, point.bounds, point.bucket_counts) == ("gemini_cli", 1200, (200,), (1, 2))
    assert point.cumulative and point.event_id
    assert deserialize_item(serialize_item(point)) == point
    assert result.observations is not None
    assert [(row.agent_type, row.item_name, row.status) for row in result.observations] == [
        ("gemini_cli", "gen_ai.client.inference.duration", "captured"),
        ("gemini_cli", "other", "unmapped"),
    ]
    assert private not in repr(result)


def test_antigravity_missing_usage_is_visible_without_log_content() -> None:
    private = "test-private-antigravity-content"
    request = ExportLogsServiceRequest(resource_logs=[ResourceLogs(scope_logs=[ScopeLogs(log_records=[
        LogRecord(attributes=[_kv("event.name", "agy.api_invocation"), _kv("model", "test-model"),
                              _kv("prompt", private)])
    ])])])
    result = parse_otlp_logs_with_observations(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert result.observations is not None
    assert [(row.agent_type, row.status) for row in result.observations] == [
        ("gemini_cli", "zero_token_event"), ("gemini_cli", "zero_duration_event"), ("gemini_cli", "captured"),
    ]
    assert private not in repr(result)


def test_resource_gauges_preserve_numeric_samples_and_zero_without_private_labels() -> None:
    timestamp = 1_700_000_001_000_000_000
    metric = Metric(name="gemini_cli.tool.queue.depth", unit="1", gauge=Gauge(data_points=[
        NumberDataPoint(time_unix_nano=timestamp, as_int=0, attributes=[_kv("file.path", "private-fixture")]),
    ]))
    request = ExportMetricsServiceRequest(resource_metrics=[ResourceMetrics(scope_metrics=[ScopeMetrics(metrics=[metric])])])
    result = parse_otlp_metrics_with_status(request.SerializeToString(), "application/x-protobuf", uuid4())
    point, = result.items
    assert isinstance(point, GenAiMetricPoint)
    assert (point.metric_name, point.total, point.bucket_counts, point.cumulative) == ("gauge_tool_queue", 0, (1,), False)
    assert deserialize_item(serialize_item(point)) == point
    assert "private-fixture" not in repr(result)


def test_open_code_session_snapshot_reports_three_distinct_metadata_values() -> None:
    timestamp = 1_700_000_001_000_000_000
    request = ExportLogsServiceRequest(resource_logs=[ResourceLogs(
        resource=Resource(attributes=[_kv("service.name", "opencode")]),
        scope_logs=[ScopeLogs(log_records=[LogRecord(time_unix_nano=timestamp, attributes=[
            _kv("event.name", "session.idle"), _kv("log.record.uid", "fixture"),
            _kv("total_messages", 2), _kv("total_tokens", 500), _kv("total_cost_usd", 0),
            _kv("prompt", "private-fixture"),
        ])])],
    )])
    result = parse_otlp_logs_with_observations(request.SerializeToString(), "application/x-protobuf", uuid4())
    snapshots = [item for item in result.items if isinstance(item, GenAiMetricPoint)]
    assert {row.metric_name: row.total for row in snapshots} == {
        "opencode_idle_messages": 2, "session_tokens": 500, "reported_session_cost_usd": 0,
    }
    assert len({row.event_id for row in snapshots}) == 3
    assert all(deserialize_item(serialize_item(row)) == row for row in snapshots)
    assert "private-fixture" not in repr(result)


def test_codex_timing_exporter_produces_histogram_without_duplicate_api_request() -> None:
    started = 1_700_000_000_000_000_000
    request = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[_kv("service.name", "codex")]), scope_spans=[ScopeSpans(spans=[Span(
            name="private-fixture-span-name", trace_id=b"t" * 16, span_id=b"s" * 8,
            start_time_unix_nano=started, end_time_unix_nano=started + 400_000_000,
            attributes=[_kv("gen_ai.operation.name", "chat"), _kv("gen_ai.usage.input_tokens", 50)],
        )])],
    )])
    payload, org = request.SerializeToString(), uuid4()
    assert isinstance(parse_otlp_traces(payload, "application/x-protobuf", org)[0], ApiEvent)
    result = parse_otlp_traces_with_observations(payload, "application/x-protobuf", org, codex_timing_only=True)
    point, = result.items
    assert isinstance(point, GenAiMetricPoint)
    assert point.metric_name == "latency_codex_model_span" and point.total == 400
    assert result.observations and result.observations[0].item_name == "chat"
    assert deserialize_item(serialize_item(point)) == point
    assert "private-fixture" not in repr(result)
    legacy_json = json_format.MessageToDict(request)
    legacy = parse_otlp_traces_with_observations(json.dumps(legacy_json).encode(), "application/json", org,
                                                codex_timing_only=True)
    assert legacy.items == [point]
    wire_span = legacy_json["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    wire_span.update(traceId=(b"t" * 16).hex().upper(), spanId=(b"s" * 8).hex())
    compliant = parse_otlp_traces_with_observations(json.dumps(legacy_json).encode(), "application/json", org,
                                                    codex_timing_only=True)
    assert compliant.items == [point]


def test_codex_tool_histograms_keep_distinct_series_without_storing_tool_labels() -> None:
    start, end = 1_700_000_000_000_000_000, 1_700_000_001_000_000_000
    names = ["sample-read", "sample-edit"]
    metric = Metric(name="codex.tool.call.duration_ms", unit="ms", histogram=Histogram(
        aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
        data_points=[HistogramDataPoint(
            start_time_unix_nano=start, time_unix_nano=end, count=1, sum=10,
            bucket_counts=[1, 0], explicit_bounds=[100], attributes=[_kv("tool", name)],
        ) for name in names],
    ))
    req = ExportMetricsServiceRequest(resource_metrics=[ResourceMetrics(
        resource=Resource(attributes=[_kv("service.name", "codex")]),
        scope_metrics=[ScopeMetrics(metrics=[metric])],
    )])
    result = parse_otlp_metrics_with_status(req.SerializeToString(), "application/x-protobuf", uuid4())
    assert len(result.items) == 2
    assert len({item.event_id for item in result.items}) == 2
    assert not any(name in repr(result.items) for name in names)


def test_vscode_visible_progress_uses_renderer_timing_and_separates_terminations() -> None:
    started = 1_700_000_000_000_000_000
    request = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[_kv("service.name", "copilot-chat")]),
        scope_spans=[ScopeSpans(spans=[Span(
            name="vscode.chat.user_perceived_time_to_first_progress", trace_id=b"t" * 16, span_id=bytes([i]) * 8,
            start_time_unix_nano=started, end_time_unix_nano=started + 1_000_000,
            attributes=[_kv("vscode.chat.user_interaction.result", result),
                        _kv("vscode.chat.user_interaction.timeToFirstProgress", progress),
                        _kv("vscode.chat.user_interaction.timeToTermination", 275),
                        _kv("gen_ai.input.messages", "private-progress-fixture")],
        ) for i, (result, progress) in enumerate((("success", 435.5), ("cancelled", 0), ("success", -1)), 1)])],
    )])
    parsed = parse_otlp_traces_with_observations(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert all(isinstance(row, GenAiMetricPoint) for row in parsed.items)
    assert [(row.metric_name, row.total) for row in parsed.items] == [
        ("latency_vscode_first_progress", 435.5), ("latency_vscode_progress_termination", 275),
    ]
    assert [row.status for row in parsed.observations] == ["captured", "captured", "unmapped"]
    assert "private-progress-fixture" not in repr(parsed)


@pytest.mark.parametrize(
    ("service", "source", "unit", "attributes", "histogram", "metric_name", "expected_total"),
    [
        ("codex", "codex.turn.e2e_duration_ms", "ms", {}, True, "latency_turn", 1200),
        ("codex", "codex.turn.ttft.duration_ms", "ms", {}, True, "latency_first_token", 1200),
        ("codex", "codex.turn.token_usage", "{token}", {"token_type": "cached_input"}, True, "cache_read_tokens", 1200),
        ("codex", "codex.turn.cost_microusd", "1", {}, False, "estimated_turn_cost_usd", 0.0012),
        ("codex", "codex.tool.call", "1", {"tool": "synthetic-tool"}, False, "tool_calls", 1200),
        ("copilot-chat", "copilot_chat.time_to_first_token", "", {}, True, "latency_first_token", 1_200_000),
        ("copilot-chat", "gen_ai.client.inference.time_to_first_chunk", "s", {}, True, "latency_first_chunk", 1_200_000),
        ("copilot-chat", "gen_ai.invoke_agent.duration", "s", {}, True, "latency_agent_run", 1_200_000),
        ("copilot-chat", "gen_ai.invoke_agent.tool_calls", "{tool_call}", {}, True, "agent_tool_calls", 1200),
        ("copilot-chat", "github.copilot.mcp.server.connection.count", "{connection}", {}, False, "mcp_connections", 1200),
        ("copilot-chat", "copilot_chat.lines_of_code.count", "1", {"type": "removed"},
         False, "accepted_lines_removed", 1200),
        ("copilot-chat", "copilot_chat.edit.acceptance.count", "1", {"copilot_chat.edit.outcome": "accepted"},
         False, "edits_accepted", 1200),
        ("copilot-chat", "copilot_chat.pull_request.count", "1", {}, False, "opened_prs", 1200),
        ("gemini-cli", "gemini_cli.tool.call.latency", "ms", {}, True, "latency_tool", 1200),
        ("gemini-cli", "gemini_cli.file.operation.count", "1", {"operation": "update"}, False, "files_updated", 1200),
        ("gemini-cli", "gemini_cli.chat.content_retry.count", "1", {}, False, "retries", 1200),
        ("opencode", "opencode.commit.count", "1", {}, False, "commit_commands", 1200),
        ("opencode", "opencode.retry.count", "1", {}, False, "retries", 1200),
        ("opencode", "opencode.session.duration", "ms", {}, True, "latency_session", 1200),
        ("opencode", "opencode.subtask.count", "1", {}, False, "subagent_sessions", 1200),
        ("opencode", "opencode.token.usage", "{token}", {"type": "reasoning"}, False, "reasoning_tokens", 1200),
        ("opencode", "opencode.session.cost.total", "USD", {}, True, "reported_session_cost_usd", 1200),
        ("codex", "codex.websocket.continuation", "1", {"mode": "full"}, False, "ws_full_context", 1200),
        ("codex", "codex.mcp.call.duration_ms", "ms", {}, True, "latency_mcp_call", 1200),
        ("codex", "codex.apps.installed.duration_ms", "ms", {}, True, "latency_app_discovery", 1200),
        ("codex", "codex.apps.installed.tool_count", "1", {}, True, "app_tool_count", 1200),
        ("codex", "codex.skills.shadow_selection.reduction_bps", "1", {}, True, "skill_selection_reduction_bps", 1200),
        ("codex", "codex.turn.critical_path.component_ms", "ms", {}, True, "latency_critical_path_component", 1200),
        ("codex", "codex.sqlite.logs.write.bytes", "By", {}, True, "sqlite_log_write_bytes", 1200),
        ("codex", "codex.tools.registered", "1", {}, True, "tool_registrations", 1200),
        ("copilot-chat", "copilot_chat.user.action.count", "1", {"action": "apply"}, False, "copilot_actions_apply", 1200),
        ("gemini-cli", "gemini_cli.tool.execution.breakdown", "ms", {"phase": "execution"}, True, "latency_tool_phase", 1200),
        ("gemini-cli", "gemini_cli.model_routing.failure.count", "{request}", {}, False, "routing_failures", 1200),
        ("copilot-chat", "copilot_chat.user.feedback.count", "1", {"rating": "positive"}, False, "feedback_positive", 1200),
    ],
)
def test_exporter_metrics_are_allowlisted_and_round_trip(service, source, unit, attributes, histogram,
                                                         metric_name, expected_total):
    private = "test-private-metric-dimension"
    temporality = AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE
    point = {
        "start_time_unix_nano": 1_700_000_000_000_000_000,
        "time_unix_nano": 1_700_000_001_000_000_000,
        "attributes": [_kv(key, value) for key, value in attributes.items()]
        + [_kv("turn.id", private), _kv("gen_ai.tool.call.arguments", private), _kv("file.path", private)],
    }
    metric = Metric(name=source, unit=unit)
    if histogram:
        metric.histogram.CopyFrom(Histogram(aggregation_temporality=temporality, data_points=[
            HistogramDataPoint(**point, count=1, sum=1200, bucket_counts=[1, 0], explicit_bounds=[2000]),
        ]))
    else:
        metric.sum.CopyFrom(Sum(aggregation_temporality=temporality, is_monotonic=True, data_points=[
            NumberDataPoint(**point, as_int=1200),
        ]))
    request = ExportMetricsServiceRequest(resource_metrics=[ResourceMetrics(
        resource=Resource(attributes=[_kv("service.name", service)]),
        scope_metrics=[ScopeMetrics(metrics=[metric])],
    )])
    parsed = parse_otlp_metrics_with_status(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert len(parsed.items) == 1
    item = parsed.items[0]
    assert isinstance(item, GenAiMetricPoint)
    assert item.metric_name == metric_name and item.total == pytest.approx(expected_total)
    assert item.source_metric == source and item.cumulative
    assert deserialize_item(serialize_item(item)) == item
    assert parsed.observations and parsed.observations[0].status == "captured"
    assert parsed.observations[0].point_kind == ("histogram" if histogram else "sum")
    assert private not in repr(parsed)


def test_native_opencode_split_reasoning_keeps_total_output_inclusive() -> None:
    request = ExportLogsServiceRequest(resource_logs=[ResourceLogs(
        resource=Resource(attributes=[_kv("service.name", "opencode")]),
        scope_logs=[ScopeLogs(log_records=[
            LogRecord(attributes=[_kv("event.name", "api_request"), _kv("output_tokens", 120),
                                  _kv("reasoning_tokens", 30)]),
            LogRecord(attributes=[_kv("event.name", "api_request"), _kv("output_tokens", 150)]),
            LogRecord(attributes=[_kv("event.name", "opencode.api_request"), _kv("output_tokens", 150),
                                  _kv("reasoning_tokens", 30)]),
        ])],
    )])
    items = parse_otlp_logs(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert [(item.output_tokens, item.reasoning_tokens) for item in items if isinstance(item, ApiEvent)] == [
        (150, 30), (150, 0), (150, 30),
    ]


def test_gemini_compression_reports_numeric_metadata_without_content() -> None:
    private = "private-compression-content"
    metric = Metric(name="gemini_cli.chat_compression", unit="1", sum=Sum(
        is_monotonic=True, aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE,
        data_points=[NumberDataPoint(start_time_unix_nano=1_700_000_000_000_000_000,
            time_unix_nano=1_700_000_001_000_000_000, as_int=2,
            attributes=[_kv("tokens_before", 300), _kv("tokens_after", 50), _kv("prompt", private)])],
    ))
    request = ExportMetricsServiceRequest(resource_metrics=[ResourceMetrics(scope_metrics=[ScopeMetrics(metrics=[metric])])])
    result = parse_otlp_metrics_with_status(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert {item.metric_name: item.total for item in result.items if isinstance(item, GenAiMetricPoint)} == {
        "context_compressions": 2, "compression_input_tokens": 600, "compression_output_tokens": 100,
    }
    assert private not in repr(result)


def test_copilot_ai_units_are_counted_at_root_and_hook_timing_stays_separate() -> None:
    def span(code, operation, parent=b""):
        return Span(trace_id=b"t" * 16, span_id=code * 8, parent_span_id=parent,
                    start_time_unix_nano=1_700_000_000_000_000_000, end_time_unix_nano=1_700_000_001_000_000_000,
                    attributes=[_kv("gen_ai.operation.name", operation), _kv("github.copilot.nano_aiu", 250_000_000),
                                _kv("gen_ai.input.messages", "private-hook-prompt")])

    request = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[_kv("service.name", "copilot-chat")]),
        scope_spans=[ScopeSpans(spans=[span(b"a", "invoke_agent"), span(b"b", "invoke_agent", b"a" * 8),
                                      span(b"c", "execute_hook", b"a" * 8)])],
    )])
    items = parse_otlp_traces(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert {item.metric_name: item.total for item in items if isinstance(item, GenAiMetricPoint)} == {
        "copilot_ai_units": 0.25, "latency_copilot_hook": 1000,
    }
    assert len(items) == 2 and all(deserialize_item(serialize_item(item)) == item for item in items)
    assert "private-hook-prompt" not in repr(items)


def test_stream_rate_uses_response_phase_and_excludes_reported_reasoning() -> None:
    start = 1_700_000_000_000_000_000
    first = Span(trace_id=b"t" * 16, span_id=b"a" * 8, start_time_unix_nano=start,
                 end_time_unix_nano=start + 2_000_000_000, attributes=[
                     _kv("gen_ai.operation.name", "chat"), _kv("gen_ai.usage.output_tokens", 200),
                     _kv("gen_ai.usage.reasoning.output_tokens", 50), _kv("gen_ai.response.time_to_first_chunk", 0.5),
                 ])
    missing = Span(trace_id=b"t" * 16, span_id=b"b" * 8, start_time_unix_nano=start,
                   end_time_unix_nano=first.end_time_unix_nano, attributes=list(first.attributes)[:-1])
    request = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[_kv("service.name", "copilot-chat")]),
        scope_spans=[ScopeSpans(spans=[first, missing])],
    )])
    items = parse_otlp_traces(request.SerializeToString(), "application/x-protobuf", uuid4())
    rates = [item for item in items if isinstance(item, GenAiMetricPoint)]
    assert len(rates) == 1 and rates[0].metric_name == "stream_output_rate"
    assert rates[0].total == 100 and rates[0].bucket_counts == (1,)


def test_model_trace_without_usage_or_model_preserves_failure() -> None:
    req = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[_kv("service.name", "copilot-chat")]),
        scope_spans=[ScopeSpans(spans=[Span(
            status=Status(code=Status.STATUS_CODE_ERROR),
            attributes=[_kv("gen_ai.operation.name", "chat")],
        )])],
    )])
    items = parse_otlp_traces(req.SerializeToString(), "application/x-protobuf", uuid4())
    assert len(items) == 1
    assert isinstance(items[0], ApiEvent)
    assert items[0].event_type == "api_error" and items[0].model == "unknown"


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
    assert api_req.input_tokens == 800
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
    assert api_req.input_tokens == 1600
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
    default_url_lines = [
        line.removeprefix("METIS_DEFAULT_URL=")
        for line in script.splitlines()
        if line.startswith("METIS_DEFAULT_URL=")
    ]
    assert default_url_lines == ["https://metis.example.com"]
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


def test_otlp_opt_in_content_capture_respects_privacy_mode_and_bounds() -> None:
    org_id = uuid4()
    prompt_canary = "CANARY_SECRET_PROMPT_" + ("x" * 20_000)
    response_canary = "CANARY_SECRET_RESPONSE_BODY"
    tool_args_canary = '{"command":"cat /etc/hosts"}'

    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(attributes=[_kv("service.name", "claude-code")]),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                attributes=[
                                    _kv("event.name", "claude_code.user_prompt"),
                                    _kv("user.email", "dev@acme.dev"),
                                    _kv("session.id", "sess-capture"),
                                    _kv("prompt", prompt_canary),
                                    _kv("assistant_response", response_canary),
                                    _kv("log.record.uid", "uid-cap-1"),
                                ]
                            )
                        ]
                    )
                ],
            )
        ]
    )
    payload = req.SerializeToString()

    # Default capture_content=False: strict privacy-first, zero ContentCapture items
    default_items = parse_otlp_logs(payload, "application/x-protobuf", org_id=org_id)
    assert all(not isinstance(item, ContentCapture) for item in default_items)
    assert "CANARY_SECRET_PROMPT" not in repr(default_items)
    assert response_canary not in repr(default_items)

    # Opt-in capture_content=True: emits bounded ContentCapture
    captured_items = parse_otlp_logs(
        payload, "application/x-protobuf", org_id=org_id, capture_content=True
    )
    captures = [item for item in captured_items if isinstance(item, ContentCapture)]
    assert len(captures) == 1
    cap = captures[0]
    assert cap.capture_type == "exchange"
    assert cap.prompt_text is not None
    assert len(cap.prompt_text) == 16_384
    assert cap.response_text == response_canary
    assert cap.content_bytes > len(response_canary)
    assert cap.event_id is not None

    # Trace spans: tool call arguments captured only when capture_content=True
    trace_req = ExportTraceServiceRequest(
        resource_spans=[
            ResourceSpans(
                resource=Resource(attributes=[_kv("service.name", "copilot-chat")]),
                scope_spans=[
                    ScopeSpans(
                        spans=[
                            Span(
                                trace_id=b"t" * 16,
                                span_id=b"s" * 8,
                                start_time_unix_nano=1_700_000_000_000_000_000,
                                end_time_unix_nano=1_700_000_001_000_000_000,
                                status=Status(code=Status.STATUS_CODE_OK),
                                attributes=[
                                    _kv("gen_ai.operation.name", "execute_tool"),
                                    _kv("gen_ai.tool.name", "run_shell"),
                                    _kv("gen_ai.tool.call.arguments", tool_args_canary),
                                ],
                            )
                        ]
                    )
                ],
            )
        ]
    )
    trace_payload = trace_req.SerializeToString()
    assert all(
        not isinstance(item, ContentCapture)
        for item in parse_otlp_traces(trace_payload, "application/x-protobuf", org_id=org_id)
    )
    trace_captures = [
        item
        for item in parse_otlp_traces(
            trace_payload, "application/x-protobuf", org_id=org_id, capture_content=True
        )
        if isinstance(item, ContentCapture)
    ]
    assert len(trace_captures) == 1
    assert trace_captures[0].capture_type == "tool_call"
    assert trace_captures[0].tool_name == "run_shell"
    assert trace_captures[0].tool_arguments == tool_args_canary


def test_opencode_user_prompt_ignores_literal_event_name_body() -> None:
    """Regression: OpenCode user_prompt events without prompt attrs emit body='user_prompt'."""
    org_id = uuid4()
    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(attributes=[_kv("service.name", "opencode")]),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                time_unix_nano=1_700_000_000_000_000_000,
                                body=AnyValue(string_value="user_prompt"),
                                attributes=[
                                    _kv("event.name", "user_prompt"),
                                    _kv("session.id", "sess-oc-1"),
                                    _kv("user.email", "dev@acme.dev"),
                                ],
                            ),
                            LogRecord(
                                time_unix_nano=1_700_000_001_000_000_000,
                                body=AnyValue(string_value="user_prompt"),
                                attributes=[
                                    _kv("event.name", "user_prompt"),
                                    _kv("session.id", "sess-oc-2"),
                                    _kv("user.email", "dev@acme.dev"),
                                    _kv("prompt", "Refactor auth middleware"),
                                ],
                            ),
                        ]
                    )
                ],
            )
        ]
    )
    items = parse_otlp_logs(
        req.SerializeToString(), "application/x-protobuf", org_id=org_id, capture_content=True
    )
    captures = [item for item in items if isinstance(item, ContentCapture)]
    assert len(captures) == 1
    assert captures[0].agent_type == "opencode"
    assert captures[0].session_id == "sess-oc-2"
    assert captures[0].prompt_text == "Refactor auth middleware"


def test_full_capture_redacts_credentials_before_emitting() -> None:
    from metis.analytics.content_analysis import detect_sensitive_patterns
    from metis.ingest.allowlist import REDACTED_CREDENTIAL_MARKER

    org_id = uuid4()
    ts = 1_700_000_000_000_000_000
    pem_label = "RSA PRIVATE KEY"
    secrets = (
        "sk-proj-secret1234567890abcdef",
        "AKIAIOSFODNN7EXAMPLE",
        "mt_live_secretkey12345",
        "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig12345",
        "ghp_1234567890abcdefghijklmnop",
        f"-----BEGIN {pem_label}-----\nMIIEowIBAAKCAQEAnFakeKeyMaterial\n-----END {pem_label}-----",
    )
    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(attributes=[_kv("service.name", "claude-code")]),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                time_unix_nano=ts,
                                attributes=[
                                    _kv("event.name", "claude_code.user_prompt"),
                                    _kv("user.email", "dev@acme.dev"),
                                    _kv("session.id", "sess-cred-1"),
                                    _kv(
                                        "prompt",
                                        f"Please check akia and aiza words plus {secrets[0]} and {secrets[1]} and {secrets[2]}",
                                    ),
                                    _kv(
                                        "assistant_response",
                                        f"Do not paste {secrets[3]} or:\n{secrets[5]}",
                                    ),
                                    _kv("tool_parameters", f'{{"token":"{secrets[4]}"}}'),
                                ],
                            )
                        ]
                    )
                ],
            )
        ]
    )

    items = parse_otlp_logs(
        req.SerializeToString(), "application/x-protobuf", org_id=org_id, capture_content=True
    )
    captures = [item for item in items if isinstance(item, ContentCapture)]
    assert len(captures) == 1
    cap = captures[0]
    assert cap.prompt_text is not None
    assert cap.response_text is not None
    assert cap.tool_arguments is not None
    assert "akia and aiza words" in cap.prompt_text
    for secret in secrets:
        assert secret not in repr(items)
    assert "MIIEowIBAAKCAQEAnFakeKeyMaterial" not in repr(items)
    assert REDACTED_CREDENTIAL_MARKER in cap.prompt_text
    assert REDACTED_CREDENTIAL_MARKER in cap.response_text
    assert REDACTED_CREDENTIAL_MARKER in cap.tool_arguments
    assert detect_sensitive_patterns(cap.prompt_text) is True


def test_capture_redacts_before_truncation_and_metadata_uses_the_same_detector() -> None:
    from metis.ingest.allowlist import safe_metadata_text

    placeholder = "AKIA" + "A" * 16
    assert safe_metadata_text(placeholder, identifier=True) is None
    request = ExportLogsServiceRequest(resource_logs=[ResourceLogs(scope_logs=[ScopeLogs(log_records=[
        LogRecord(attributes=[
            _kv("event.name", "claude_code.api_request"),
            _kv("prompt", "x" * 16_374 + " " + placeholder),
            _kv("assistant_response", "ordinary\x00 response"),
        ]),
    ])])])
    items = parse_otlp_logs(request.SerializeToString(), "application/x-protobuf", uuid4(), capture_content=True)
    [capture] = [item for item in items if isinstance(item, ContentCapture)]
    assert "AKIA" not in (capture.prompt_text or "")
    assert "[REDACTED_" not in (capture.prompt_text or "")
    assert capture.response_text == "ordinary response"
    assert capture.has_sensitive_pattern


def test_capture_redaction_preserves_prose_and_json_while_covering_more_credentials() -> None:
    import base64
    import json

    from metis.ingest.allowlist import (
        REDACTED_CREDENTIAL_MARKER,
        contains_credential,
        redact_credential_text,
    )

    marker = REDACTED_CREDENTIAL_MARKER
    prose = "Do not shoot the bearer of bad news. Use Bearer token auth. Basic introductory notes."
    assert redact_credential_text(prose) == prose
    assert not contains_credential(prose)

    label = "PRIVATE KEY"
    malformed_pem = f"-----BEGIN {label}-----\n" + prose + "\nKeep the rest of the text."
    assert redact_credential_text(malformed_pem) == marker + "\n" + malformed_pem.split("\n", 1)[1]
    closed_pem = f"-----BEGIN {label}-----\nQUJD\n-----END {label}-----\n" + prose
    assert redact_credential_text(closed_pem) == marker + "\n" + prose

    fields = {"headers": {"Authorization": "Bearer abc", "X-Api-Key": "short"}, "ok": True, "note": prose}
    assert json.loads(redact_credential_text(json.dumps(fields))) == {
        "headers": {"Authorization": marker, "X-Api-Key": marker}, "ok": True, "note": prose,
    }
    unpadded = base64.b64encode(b"test:dummy12").decode().rstrip("=")
    for prefix in ("sk_test_", "rk_live_", "whsec_", "ASIA", "glpat-", "hf_", "pypi-", "npm_"):
        credential = prefix + "A" * 16
        assert redact_credential_text(credential) == marker
        assert contains_credential(credential)
    assert redact_credential_text(f"Basic {unpadded}") == marker
    assert redact_credential_text("postgres://dummy:fake@localhost/db") == f"postgres://{marker}@localhost/db"


def test_credential_scanner_is_fast_on_long_plain_capture_text() -> None:
    from time import thread_time

    from metis.ingest.allowlist import contains_credential, redact_credential_text

    text = "a" * (128 * 1024)
    start = thread_time()
    assert redact_credential_text(text) == text
    assert not contains_credential(text)
    # CPU time excludes scheduling delays. The old scanner needed several seconds
    # for each pass, while the fixed scanner normally takes tens of milliseconds.
    assert thread_time() - start < 1.0


def test_duplicate_json_keys_only_flag_captures_when_content_is_redacted() -> None:
    from metis.ingest.allowlist import contains_credential, redact_credential_text
    from metis.ingest.otlp import clean_capture_field

    ordinary = '{"label": "one", "label": "two"}'
    assert redact_credential_text(ordinary) == ordinary
    assert clean_capture_field(ordinary) == (ordinary, False)
    assert not contains_credential(ordinary)

    synthetic = "synthetic-credential-fixture"
    for value in (
        f'{{"key":"apiKey","key":"other","value":"{synthetic}"}}',
        f'{{"key":"other","key":"apiKey","value":"{synthetic}"}}',
        f'{{"details":{{"password":"{synthetic}"}},"details":"replacement"}}',
    ):
        redacted, flagged = clean_capture_field(value)
        assert flagged and contains_credential(value)
        assert synthetic not in redacted


async def test_worker_skips_queued_content_captures_after_opt_out() -> None:
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime

    from metis.ingest.worker import IngestWorker

    org_opted_out = uuid4()
    org_opted_in = uuid4()
    now = datetime.now(UTC)

    inserted_captures: list[list[tuple]] = []

    class _StubConn:
        @asynccontextmanager
        async def transaction(self):
            yield

        async def fetch(self, sql: str, *args):
            if "lock_capture_policies" in sql:
                requested = set(args[0])
                return [
                    {"org_id": oid, "capture_generation": 2, "content_retention_days": 14}
                    for oid in (org_opted_in,) if oid in requested
                ]
            return []

        async def executemany(self, sql: str, rows) -> None:
            if "INSERT INTO content_captures" in sql:
                inserted_captures.append(list(rows))

    class _Pool:
        @asynccontextmanager
        async def acquire(self):
            yield _StubConn()

    worker = IngestWorker(_Pool())  # type: ignore[arg-type]
    cap_out = ContentCapture(
        org_id=org_opted_out,
        occurred_at=now,
        session_id="s-out",
        user_identifier="dev@acme.dev",
        team_name="Core",
        agent_type="claude_code",
        model="claude-sonnet-4-6",
        capture_type="prompt",
        tool_name=None,
        prompt_text="queued before opt-out",
        response_text=None,
        tool_arguments=None,
        content_bytes=21,
    )
    cap_in = ContentCapture(
        org_id=org_opted_in,
        occurred_at=now,
        session_id="s-in",
        user_identifier="dev@acme.dev",
        team_name="Core",
        agent_type="claude_code",
        model="claude-sonnet-4-6",
        capture_type="prompt",
        tool_name=None,
        prompt_text="still opted in",
        response_text=None,
        tool_arguments=None,
        content_bytes=14,
        capture_generation=2,
    )
    await worker.flush_batch([cap_out, cap_in])
    assert len(inserted_captures) == 1
    assert len(inserted_captures[0]) == 1
    assert inserted_captures[0][0][0] == org_opted_in

    inserted_captures.clear()
    cap_in.capture_generation = 0
    await worker.flush_batch([cap_out, cap_in])
    assert inserted_captures == []


def test_deterministic_event_ids_for_common_logs_and_scalar_metrics() -> None:
    org_id = uuid4()
    ts = 1_700_000_000_123_456_789

    def _build_log(time_ns: int, input_tokens: int = 120) -> bytes:
        req = ExportLogsServiceRequest(
            resource_logs=[
                ResourceLogs(
                    resource=Resource(attributes=[_kv("service.name", "claude-code")]),
                    scope_logs=[
                        ScopeLogs(
                            log_records=[
                                LogRecord(
                                    time_unix_nano=time_ns,
                                    attributes=[
                                        _kv("event.name", "claude_code.api_request"),
                                        _kv("user.email", "dev@acme.dev"),
                                        _kv("session.id", "sess-retry-1"),
                                        _kv("model", "claude-sonnet-4-6"),
                                        _kv("input_tokens", input_tokens),
                                        _kv("output_tokens", 45),
                                        _kv("duration_ms", 310),
                                    ],
                                ),
                                LogRecord(
                                    time_unix_nano=time_ns,
                                    attributes=[
                                        _kv("event.name", "claude_code.api_error"),
                                        _kv("user.email", "dev@acme.dev"),
                                        _kv("session.id", "sess-retry-1"),
                                        _kv("model", "claude-sonnet-4-6"),
                                        _kv("status_code", 429),
                                    ],
                                ),
                                LogRecord(
                                    time_unix_nano=time_ns,
                                    attributes=[
                                        _kv("event.name", "claude_code.tool_result"),
                                        _kv("user.email", "dev@acme.dev"),
                                        _kv("session.id", "sess-retry-1"),
                                        _kv("tool_name", "Read"),
                                        _kv("decision", "accept"),
                                        _kv("success", True),
                                    ],
                                ),
                            ]
                        )
                    ],
                )
            ]
        )
        return req.SerializeToString()

    first = parse_otlp_logs(_build_log(ts), "application/x-protobuf", org_id=org_id)
    retry = parse_otlp_logs(_build_log(ts), "application/x-protobuf", org_id=org_id)
    different = parse_otlp_logs(_build_log(ts, input_tokens=121), "application/x-protobuf", org_id=org_id)
    no_client_ts = parse_otlp_logs(_build_log(0), "application/x-protobuf", org_id=org_id)

    assert len(first) == 3
    assert all(item.event_id is not None for item in first)
    assert [item.event_id for item in first] == [item.event_id for item in retry]
    assert first[0].event_id != different[0].event_id
    # Never hash server-fallback timestamps when client time_unix_nano == 0
    assert all(item.event_id is None for item in no_client_ts)

    repeated_log = ExportLogsServiceRequest.FromString(_build_log(ts))
    records = repeated_log.resource_logs[0].scope_logs[0].log_records
    records[0].attributes.append(_kv("prompt", "An example prompt"))
    records.add().CopyFrom(records[0])
    repeated_payload = repeated_log.SerializeToString()
    parsed_logs = parse_otlp_logs(repeated_payload, "application/x-protobuf", org_id=org_id)
    assert len({item.event_id for item in parsed_logs}) == 4
    opted_in = parse_otlp_logs(repeated_payload, "application/x-protobuf", org_id=org_id, capture_content=True)
    assert sum(isinstance(item, ContentCapture) for item in opted_in) == 2
    assert [item.event_id for item in opted_in if not isinstance(item, ContentCapture)] == [
        item.event_id for item in parsed_logs
    ]
    reorder = list(reversed(records))
    del records[:]
    records.extend(reorder)
    reordered_logs = parse_otlp_logs(repeated_log.SerializeToString(), "application/x-protobuf", org_id=org_id)
    assert sorted(item.event_id for item in parsed_logs) == sorted(item.event_id for item in reordered_logs)

    def _build_metric(time_ns: int, value: int = 1, instance: str = "agent-1", scope: str = "otel") -> bytes:
        req = ExportMetricsServiceRequest(
            resource_metrics=[
                ResourceMetrics(
                    resource=Resource(attributes=[
                        _kv("service.name", "claude-code"), _kv("service.instance.id", instance),
                    ]),
                    scope_metrics=[
                        ScopeMetrics(
                            scope=InstrumentationScope(name=scope),
                            metrics=[
                                Metric(
                                    name="claude_code.session.count",
                                    sum=Sum(
                                        aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                                        is_monotonic=True,
                                        data_points=[
                                            NumberDataPoint(
                                                start_time_unix_nano=time_ns - 1_000_000 if time_ns else 0,
                                                time_unix_nano=time_ns,
                                                as_int=value,
                                                attributes=[
                                                    _kv("user.email", "dev@acme.dev"),
                                                    _kv("session.id", "sess-retry-1"),
                                                ],
                                            )
                                        ],
                                    ),
                                )
                            ]
                        )
                    ],
                )
            ]
        )
        return req.SerializeToString()

    m_first = parse_otlp_metrics(_build_metric(ts), "application/x-protobuf", org_id=org_id)
    m_retry = parse_otlp_metrics(_build_metric(ts), "application/x-protobuf", org_id=org_id)
    m_diff = parse_otlp_metrics(_build_metric(ts, value=2), "application/x-protobuf", org_id=org_id)
    m_zero = parse_otlp_metrics(_build_metric(0), "application/x-protobuf", org_id=org_id)

    assert isinstance(m_first[0], ActivityMetric)
    assert m_first[0].event_id is not None
    assert m_first[0].event_id == m_retry[0].event_id
    assert m_first[0].event_id != m_diff[0].event_id
    assert m_first[0].event_id != parse_otlp_metrics(
        _build_metric(ts, instance="agent-2"), "application/x-protobuf", org_id=org_id
    )[0].event_id
    assert m_first[0].event_id != parse_otlp_metrics(
        _build_metric(ts, scope="other-scope"), "application/x-protobuf", org_id=org_id
    )[0].event_id
    assert m_zero[0].event_id is None

    repeated_metric = ExportMetricsServiceRequest.FromString(_build_metric(ts))
    points = repeated_metric.resource_metrics[0].scope_metrics[0].metrics[0].sum.data_points
    points.add().CopyFrom(points[0])
    payload = repeated_metric.SerializeToString()
    parsed_metrics = parse_otlp_metrics(payload, "application/x-protobuf", org_id=org_id)
    assert len({item.event_id for item in parsed_metrics}) == 2
    assert [item.event_id for item in parsed_metrics] == [
        item.event_id for item in parse_otlp_metrics(payload, "application/x-protobuf", org_id=org_id)
    ]


@pytest.mark.parametrize(("seconds", "expected"), [("inf", 0), (1e300, 2**31 - 1), (1.25, 1250)])
def test_codex_log_duration_respects_integer_limit(seconds, expected):
    request = ExportLogsServiceRequest(resource_logs=[ResourceLogs(scope_logs=[ScopeLogs(log_records=[
        LogRecord(attributes=[
            _kv("event.name", "codex.api_request"), _kv("input_token_count", 10),
            _kv("http.server.request.duration", seconds),
        ]),
    ])])])
    items = parse_otlp_logs(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert next(item for item in items if isinstance(item, ApiEvent)).duration_ms == expected


@pytest.mark.parametrize("service", ["", "unrecognized"])
def test_logs_resolve_native_names_and_dotted_usage_aliases_without_service(service):
    request = ExportLogsServiceRequest(resource_logs=[ResourceLogs(
        resource=Resource(attributes=[_kv("service.name", service)]),
        scope_logs=[ScopeLogs(log_records=[
            LogRecord(attributes=[
                _kv("event.name", "api_request"), _kv("output_tokens", 2**31 - 2),
                _kv("gen_ai.usage.reasoning.output_tokens", 5),
                _kv("gen_ai.usage.cache_read.input_tokens", 4),
                _kv("gen_ai.usage.cache_creation.input_tokens", 6),
            ]),
            LogRecord(attributes=[_kv("event.name", "github.copilot.tool_call"), _kv("tool_name", "Read")]),
            LogRecord(attributes=[_kv("event.name", "tool_result"), _kv("tool_name", "Search")]),
            LogRecord(attributes=[_kv("event.name", "codex.user_prompt"), _kv("prompt", "Write a test")]),
            LogRecord(attributes=[_kv("event.name", "user_prompt"), _kv("prompt", "Review this test")]),
        ])],
    )])
    items = parse_otlp_logs(
        request.SerializeToString(), "application/x-protobuf", uuid4(), capture_content=True,
    )
    event = next(item for item in items if isinstance(item, ApiEvent))
    assert (event.agent_type, event.output_tokens, event.reasoning_tokens) == ("opencode", 2**31 - 1, 5)
    assert (event.cache_read_tokens, event.cache_creation_tokens) == (4, 6)
    assert [(item.agent_type, item.client_surface) for item in items if isinstance(item, ToolEvent)] == [
        ("github_copilot", "ide"), ("opencode", "cli"),
    ]
    assert [item.agent_type for item in items if isinstance(item, ContentCapture)] == ["codex", "opencode"]


def test_capture_cleanup_handles_unpaired_surrogate():
    from metis.ingest.otlp import clean_capture_field

    assert clean_capture_field("example" + chr(0xD800) + " text") == ("example? text", False)


def test_trace_error_and_tool_aliases():
    request = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[_kv("service.name", "codex")]),
        scope_spans=[ScopeSpans(spans=[
            Span(attributes=[
                _kv("gen_ai.operation.name", "chat"), _kv("gen_ai.usage.input_tokens", 10),
                _kv("error_type", "timeout"),
            ]),
            Span(attributes=[
                _kv("gen_ai.operation.name", "execute_tool"), _kv("tool_name", "Lookup"),
                _kv("error_type", "timeout"),
            ]),
        ])],
    )])
    items = parse_otlp_traces(request.SerializeToString(), "application/x-protobuf", uuid4())
    assert any(item.event_type == "api_error" and item.error_type == "timeout" for item in items if isinstance(item, ApiEvent))
    tool = next(item for item in items if isinstance(item, ToolEvent))
    assert tool.tool_name == "Lookup" and tool.success is False


@pytest.mark.parametrize("event_name", ["codex.api_request", "gemini_cli.api_response", "api_request"])
def test_dotted_genai_log_usage_preserves_inclusive_token_totals(event_name):
    request = ExportLogsServiceRequest(resource_logs=[ResourceLogs(scope_logs=[ScopeLogs(log_records=[
        LogRecord(attributes=[
            _kv("event.name", event_name),
            _kv("gen_ai.usage.input_tokens", 100),
            _kv("gen_ai.usage.cache_read.input_tokens", 20),
            _kv("gen_ai.usage.cache_creation.input_tokens", 10),
            _kv("gen_ai.usage.output_tokens", 50),
            _kv("gen_ai.usage.reasoning.output_tokens", 5),
        ]),
    ])])])
    items = parse_otlp_logs(request.SerializeToString(), "application/x-protobuf", uuid4())
    event = next(item for item in items if isinstance(item, ApiEvent))
    assert (event.input_tokens, event.cache_read_tokens, event.cache_creation_tokens) == (70, 20, 10)
    assert (event.output_tokens, event.reasoning_tokens) == (50, 5)
