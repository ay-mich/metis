from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from itertools import pairwise
from typing import Any
from uuid import UUID

from metis.models import GenAiMetricPoint

LATENCY_METRICS = {
    "codex.api_request.duration_ms": "api_request",
    "codex.websocket.request.duration_ms": "websocket_request",
    "codex.websocket.connect.duration_ms": "websocket_connect",
    "codex.websocket.event.duration_ms": "websocket_event",
    "codex.tool.call.duration_ms": "tool",
    "codex.turn.e2e_duration_ms": "turn",
    "codex.turn.ttft.duration_ms": "first_token",
    "codex.turn.ttfm.duration_ms": "first_model_message",
    "gemini_cli.api.request.latency": "api_request",
    "gemini_cli.tool.call.latency": "tool",
    "gen_ai.client.operation.duration": "operation",
    "gen_ai.client.inference.duration": "inference",
    "gen_ai.client.inference.time_to_first_chunk": "first_chunk",
    "gen_ai.client.operation.time_to_first_chunk": "first_chunk",
    "gen_ai.client.inference.time_per_output_chunk": "output_chunk",
    "gen_ai.client.operation.time_per_output_chunk": "output_chunk",
    "gen_ai.invoke_agent.duration": "agent_run",
    "gen_ai.execute_tool.duration": "tool",
    "copilot_chat.time_to_first_token": "first_token",
    "copilot_chat.agent.invocation.duration": "agent_run",
    "copilot_chat.tool.call.duration": "tool",
    "github.copilot.tool.call.duration": "tool",
    "opencode.tool.duration": "tool",
    "opencode.session.duration": "session",
    "codex.mcp.call.duration_ms": "mcp_call",
    "codex.mcp.protocol_discovery.duration_ms": "mcp_discovery",
    "codex.mcp.tools.list.duration_ms": "mcp_list_tools",
    "codex.mcp.tools.fetch_uncached.duration_ms": "mcp_uncached_tools",
    "codex.mcp.tools.cache_publish.duration_ms": "mcp_cache_publish",
    "codex.mcp.tools.cache_write.duration_ms": "mcp_cache_write",
    "mcp.client.operation.duration": "mcp_client_operation",
    "mcp.server.operation.duration": "mcp_server_operation",
    "mcp.client.session.duration": "mcp_client_session",
    "mcp.server.session.duration": "mcp_server_session",
    "codex.hooks.run.duration_ms": "hook",
    "codex.turn.critical_path.duration_ms": "critical_path",
    "codex.responses_api_overhead.duration_ms": "api_overhead",
    "codex.responses_api_inference_time.duration_ms": "server_inference",
    "codex.responses_api_engine_iapi_ttft.duration_ms": "inference_engine_ttft",
    "codex.responses_api_engine_service_ttft.duration_ms": "inference_service_ttft",
    "codex.responses_api_engine_iapi_tbt.duration_ms": "inference_engine_tbt",
    "codex.responses_api_engine_service_tbt.duration_ms": "inference_service_tbt",
    "codex.sse_event.duration_ms": "sse_event",
    "codex.turn.pre_sampling.duration_ms": "pre_sampling",
    "codex.turn.critical_path.component_ms": "critical_path_component",
    "codex.guardian.turn.blocking_ms": "guardian_blocking",
    "codex.guardian.review.duration_ms": "guardian_review",
    "codex.guardian.review.ttft.duration_ms": "guardian_first_token",
    "codex.multi_agent.spawn.phase.duration_ms": "multi_agent_spawn_phase",
    "codex.memory.phase1.e2e_ms": "memory_phase_one",
    "codex.memory.phase2.e2e_ms": "memory_phase_two",
    "codex.remote_models.fetch_update.duration_ms": "model_catalog_fetch",
    "codex.remote_models.load_cache.duration_ms": "model_catalog_load_cache",
    "codex.rollout_compression.read.io_duration_ms": "rollout_compression_io",
    "codex.shell_snapshot.duration_ms": "shell_snapshot",
    "codex.shell_snapshot.wait_ms": "shell_snapshot_wait",
    "codex.sqlite.logs.write.duration_ms": "sqlite_log_write",
    "codex.startup.phase.duration_ms": "startup_phase",
    "codex.startup_prewarm.duration_ms": "startup_prewarm",
    "codex.startup_prewarm.age_at_first_turn_ms": "startup_prewarm_age",
    "codex.auth.selection.duration": "auth_selection",
    "codex.apps.installed.duration_ms": "app_discovery",
    "codex.apps.read.duration_ms": "app_read",
    "codex.apps.refresh.duration_ms": "app_refresh",
    "codex.apps.snapshot.age_ms": "app_snapshot_age",
    "codex.skills.shadow_selection.duration_ms": "skill_selection",
    "codex.goal.duration_s": "goal_duration",
    "gemini_cli.model_routing.latency": "model_routing",
    "gemini_cli.agent.duration": "agent_run",
    "gemini_cli.startup.duration": "startup_phase",
    "gemini_cli.tool.execution.breakdown": "tool_phase",
    "gen_ai.invoke_workflow.duration": "workflow",
    "gen_ai.retrieval.duration": "retrieval",
}
TOKEN_METRICS = {
    "gen_ai.client.inference.usage.input_tokens": "input_tokens",
    "gen_ai.client.inference.usage.output_tokens": "output_tokens",
    "gen_ai.client.inference.usage.cache_read.input_tokens": "cache_read_tokens",
    "gen_ai.client.inference.usage.cache_write.input_tokens": "cache_write_tokens",
    "gen_ai.client.inference.usage.reasoning.output_tokens": "reasoning_tokens",
    "gen_ai.client.inference.operation.input_tokens": "input_tokens",
    "gen_ai.client.inference.operation.output_tokens": "output_tokens",
    "opencode.session.token.total": "session_tokens",
    "codex.goal.token_count": "goal_tokens",
}
TOKEN_BREAKDOWNS = {
    "gen_ai.client.token.usage": ("gen_ai.token.type", {
        "input": "input_tokens", "output": "output_tokens", "cache_read": "cache_read_tokens",
        "cache_write": "cache_write_tokens", "reasoning": "reasoning_tokens",
    }),
    "codex.turn.token_usage": ("token_type", {
        "input": "input_tokens", "output": "output_tokens", "cached_input": "cache_read_tokens",
        "reasoning_output": "reasoning_tokens", "total": "total_tokens",
    }),
    "codex.guardian.review.token_usage": ("token_type", {
        "input": "guardian_input_tokens", "output": "guardian_output_tokens", "cached_input": "guardian_cache_read_tokens",
        "reasoning_output": "guardian_reasoning_tokens", "total": "guardian_total_tokens",
    }),
    "gemini_cli.token.usage": ("type", {
        "input": "input_tokens", "output": "output_tokens", "cache": "cache_read_tokens",
        "thought": "reasoning_tokens", "tool": "tool_tokens",
    }),
    "opencode.token.usage": ("type", {
        "input": "input_tokens", "output": "output_tokens", "cacheRead": "cache_read_tokens",
        "cacheCreation": "cache_write_tokens", "reasoning": "reasoning_tokens",
    }),
}
COUNT_METRICS = {
    "codex.tool.call": "tool_calls",
    "codex.turn.tool.call": "tool_calls_per_turn",
    "codex.conversation.turn.count": "conversation_turns",
    "copilot_chat.session.count": "exported_sessions",
    "copilot_chat.tool.call.count": "tool_calls",
    "github.copilot.tool.call.count": "tool_calls",
    "github.copilot.mcp.server.connection.count": "mcp_connections",
    "gen_ai.invoke_agent.tool_calls": "agent_tool_calls",
    "gen_ai.invoke_agent.inference_calls": "agent_inference_calls",
    "github.copilot.agent.turn.count": "agent_turns",
    "copilot_chat.agent.turn.count": "agent_turns",
    "copilot_chat.pull_request.count": "opened_prs",
    "github.copilot.pull_request.count": "opened_prs",
    "gemini_cli.tool.call.count": "tool_calls",
    "gemini_cli.chat.content_retry.count": "retries",
    "gemini_cli.chat.content_retry_failure.count": "retry_failures",
    "gemini_cli.chat.invalid_chunk.count": "invalid_chunks",
    "opencode.retry.count": "retries",
    "opencode.commit.count": "commit_commands",
    "opencode.subtask.count": "subagent_sessions",
    "opencode.message.count": "opencode_steps",
    "opencode.model.usage": "opencode_model_steps",
    "gemini_cli.chat_compression": "context_compressions",
    "gemini_cli.model_routing.failure.count": "routing_failures",
    "gemini_cli.slash_command.model.call_count": "model_selections",
    "gemini_cli.agent.run.count": "agent_runs",
    "gemini_cli.agent.turns": "agent_turns",
    "gemini_cli.plan.execution.count": "plans_executed",
    "gemini_cli.ui.flicker.count": "terminal_flicker",
    "codex.mcp.call": "mcp_calls",
    "codex.mcp.call.error": "mcp_errors",
    "codex.mcp.protocol_discovery": "mcp_discoveries",
    "codex.hooks.run": "hooks_run",
    "codex.turn.critical_path.capture": "critical_paths_captured",
    "codex.goal.created": "goals_created",
    "codex.goal.resumed": "goals_resumed",
    "codex.goal.completed": "goals_completed",
    "codex.goal.budget_limited": "goals_budget_limited",
    "codex.goal.usage_limited": "goals_usage_limited",
    "codex.goal.blocked": "goals_blocked",
    "codex.auth.selection": "auth_selections",
    "codex.websocket.connect": "websocket_connections",
    "codex.websocket.event": "websocket_events",
    "codex.websocket.request": "websocket_requests",
    "codex.apps.installed.tool_count": "app_tool_count",
    "codex.apps.installed.connector_count": "app_connector_count",
    "codex.skills.shadow_selection": "skill_selections",
    "codex.skills.shadow_selection.reduction_bps": "skill_selection_reduction_bps",
    "copilot_chat.cloud.session.count": "cloud_sessions",
    "copilot_chat.cloud.pr_ready.count": "cloud_prs_ready",
    "github.copilot.cloud.session.count": "cloud_sessions",
    "github.copilot.cloud.pr_ready.count": "cloud_prs_ready",
    "copilot_chat.agent.edit_response.count": "agent_edit_responses",
    "copilot_chat.user.action.count": "copilot_user_actions",
    "github.copilot.user.action.count": "copilot_user_actions",
}
# These allowlisted client diagnostics are numeric sums or distributions. Their
# payloads can carry private attributes, which are excluded from persistence.
CODEX_DIAGNOSTIC_METRICS = {
    "codex.additional_context": "additional_context_entries",
    "codex.additional_context.value_bytes": "additional_context_bytes",
    "codex.api_request": "exported_api_requests",
    "codex.apps.installed.response_bytes": "app_discovery_response_bytes",
    "codex.artifact.operation.expected_output_count": "artifact_expected_outputs",
    "codex.artifact.operation.started": "artifact_operations_started",
    "codex.exec_command.calls": "exec_command_calls",
    "codex.exec_command.duration_total_ms": "exec_command_total_ms",
    "codex.exec_command.initial_output_collection_calls": "exec_initial_output_collections",
    "codex.exec_command.initial_output_collection_total_ms": "exec_initial_output_collection_total_ms",
    "codex.external_agent_config.detect": "external_config_detections",
    "codex.guardian.review": "guardian_reviews",
    "codex.guardian.review.truncation": "guardian_truncations",
    "codex.guardian.review.truncation.bytes": "guardian_truncation_bytes",
    "codex.mcp.binding_catalog.raw_definition_json_bytes": "mcp_catalog_bytes",
    "codex.memory.phase1": "memory_phase_one_runs",
    "codex.memory.phase2": "memory_phase_two_runs",
    "codex.multi_agent.spawn.failure": "subagent_spawn_failures",
    "codex.multi_agent.spawned": "subagents_spawned",
    "codex.multi_agent.stop_accepted": "subagent_stops_accepted",
    "codex.multi_agent.turn.lifecycle": "subagent_lifecycle_events",
    "codex.plugins.loaded_cache.request": "plugin_cache_requests",
    "codex.plugins.install_elicitation.sent": "plugin_install_prompts_sent",
    "codex.plugins.install_suggestion": "plugin_install_suggestions",
    "codex.plugins.startup_sync": "plugin_startup_syncs",
    "codex.plugins.startup_sync.final": "plugin_startup_sync_final_events",
    "codex.process.start": "client_starts",
    "codex.responses.reasoning_items_removed": "reasoning_items_removed",
    "codex.responses.reasoning_replay": "reasoning_replays",
    "codex.rollout_compression.read": "rollout_compression_reads",
    "codex.shell_snapshot": "shell_snapshots",
    "codex.shell_snapshot.command": "shell_snapshot_commands",
    "codex.skills.catalog.entries": "skill_catalog_entries",
    "codex.skills.shadow_selection.catalog_entries": "skill_selection_catalog_entries",
    "codex.skills.shadow_selection.query_terms": "skill_selection_query_terms",
    "codex.skills.shadow_selection.selected_entries": "skill_selection_entries",
    "codex.sqlite.logs.write.bytes": "sqlite_log_write_bytes",
    "codex.sqlite.logs.write.count": "sqlite_log_writes",
    "codex.sqlite.logs.write.entries": "sqlite_log_entries",
    "codex.sqlite.logs.write.max_entry_bytes": "sqlite_max_log_entry_bytes",
    "codex.sse_event": "sse_events",
    "codex.thread.started": "threads_started",
    "codex.thread.skills.enabled_total": "enabled_thread_skills",
    "codex.thread.skills.kept_total": "retained_thread_skills",
    "codex.thread.skills.description_truncated_chars": "thread_skill_description_truncated_chars",
    "codex.thread.skills.truncated": "thread_skills_truncated",
    "codex.thread.tools.namespaces_total": "thread_tool_namespaces",
    "codex.thread.tools.fragment_bytes": "thread_tool_fragment_bytes",
    "codex.thread_history.sqlite_projection": "sqlite_thread_history_projections",
    "codex.tool.unified_exec": "unified_exec_calls",
    "codex.tools.registered": "tool_registrations",
    "codex.tools.incremental_updates": "tool_incremental_updates",
    "codex.tools.spec_description_bytes": "tool_spec_description_bytes",
    "codex.tools.exec_entry_updates": "exec_tool_entry_updates",
    "codex.tools.exec_update_bytes": "exec_tool_update_bytes",
    "codex.turn.memory": "memory_turns",
    "codex.turn.network_proxy": "network_proxy_turns",
    "codex.turn.unified_exec.running_processes": "unified_exec_processes_per_turn",
    "codex.web_search.results.payload_bytes": "web_search_results_bytes",
    "exec_server_client_requests_total": "exec_server_client_requests",
}
GAUGE_METRICS = {
    "gemini_cli.memory.usage": ("gauge_memory_bytes", {"", "By", "bytes"}),
    "gemini_cli.cpu.usage": ("gauge_cpu_pct", {"", "%", "1"}),
    "gemini_cli.tool.queue.depth": ("gauge_tool_queue", {"", "1", "{tool_call}"}),
    "exec_server_connections_active": ("gauge_exec_connections", {"", "1", "{connection}"}),
    "exec_server_processes_active": ("gauge_exec_processes", {"", "1", "{process}"}),
}
EDIT_OUTCOMES = {"accepted": "edits_accepted", "rejected": "edits_rejected", "saved": "edits_saved"}
LINE_CHANGES = {"added": "accepted_lines_added", "removed": "accepted_lines_removed"}
COPILOT_ACTIONS = {name: f"copilot_actions_{name}" for name in ("copy", "insert", "apply", "followup")}
COUNT_BREAKDOWNS = {
    "copilot_chat.edit.acceptance.count": ("copilot_chat.edit.outcome", EDIT_OUTCOMES),
    "copilot_chat.chat_edit.outcome.count": ("copilot_chat.edit.outcome", EDIT_OUTCOMES),
    "github.copilot.edit.acceptance.count": ("github.copilot.edit.outcome", EDIT_OUTCOMES),
    "github.copilot.chat_edit.outcome.count": ("github.copilot.edit.outcome", EDIT_OUTCOMES),
    "copilot_chat.lines_of_code.count": ("type", LINE_CHANGES),
    "github.copilot.lines_of_code.count": ("type", LINE_CHANGES),
    "gemini_cli.file.operation.count": ("operation", {
        "create": "files_created", "read": "files_read", "update": "files_updated",
    }),
    "codex.websocket.continuation": ("mode", {"full": "ws_full_context", "incremental": "ws_incremental"}),
    "opencode.cache.count": ("type", {"cacheRead": "steps_with_cache_reads", "cacheCreation": "steps_with_cache_writes"}),
    "opencode.message.count": ("status", {"completed": "opencode_steps_completed", "failed": "opencode_steps_failed"}),
    "copilot_chat.user.feedback.count": ("rating", {
        "positive": "feedback_positive", "negative": "feedback_negative",
        "thumbs_up": "feedback_positive", "thumbs_down": "feedback_negative",
    }),
    "copilot_chat.agent.summarization.count": ("outcome", {
        "applied": "summaries_applied", "failed": "summaries_failed",
    }),
    "copilot_chat.user.action.count": ("copilot_chat.user.action", COPILOT_ACTIONS),
    "github.copilot.user.action.count": ("github.copilot.user.action", COPILOT_ACTIONS),
    "gemini_cli.agent.run.count": ("terminate_reason", {
        "GOAL": "gemini_runs_completed", "ERROR": "gemini_runs_failed", "MAX_TURNS": "gemini_runs_limited",
        "goal": "gemini_runs_completed", "error": "gemini_runs_failed", "max_turns": "gemini_runs_limited",
    }),
}
COST_METRICS = {
    "codex.turn.cost_microusd": ("estimated_turn_cost_usd", 0.000001),
    "opencode.cost.usage": ("reported_step_cost_usd", 1.0),
    "opencode.session.cost.total": ("reported_session_cost_usd", 1.0),
}
SCORE_METRICS = {
    "copilot_chat.edit.survival.four_gram": "edit_similarity_survival",
    "copilot_chat.edit.survival.no_revert": "edit_no_revert_survival",
}
VSCODE_PROGRESS_SPAN = "vscode.chat.user_perceived_time_to_first_progress"
TRACE_METRICS = {
    "github.copilot.nano_aiu": "copilot_ai_units",
    "github.copilot.hook.duration": "latency_copilot_hook",
    "agy.run_ended": "desktop_runs_ended",
    "session.error": "opencode_session_failures",
    "gemini_cli.agent.recovery_attempt": "gemini_recovery_attempts",
    "gen_ai.response.time_to_first_chunk": "stream_output_rate",
    "codex.model_span.duration": "latency_codex_model_span",
    "codex.span.duration": "latency_codex_trace_span",
    VSCODE_PROGRESS_SPAN: "latency_vscode_first_progress",
    "session.idle": "opencode_idle_messages",
    "commit": "commit_commands",
}
TOKEN_TYPES = frozenset(TOKEN_METRICS.values()).union(*(tags.values() for _, tags in TOKEN_BREAKDOWNS.values()))
LATENCY_TYPES = frozenset({*(f"latency_{name}" for name in LATENCY_METRICS.values()),
                          "latency_copilot_hook", "latency_codex_model_span", "latency_codex_trace_span",
                          "latency_vscode_first_progress", "latency_vscode_progress_termination"})
MCP_LATENCY_TYPES = frozenset(kind for kind in LATENCY_TYPES if kind.startswith("latency_mcp_"))
RUN_DISTRIBUTIONS = frozenset({
    "agent_tool_calls", "agent_inference_calls", "agent_turns", "conversation_turns", "session_tokens", "goal_tokens",
    "reported_session_cost_usd", "app_tool_count", "app_connector_count", "skill_selection_reduction_bps",
    *SCORE_METRICS.values(),
})
EXPORTER_METRIC_GROUPS = {
    "exporter_tokens": TOKEN_TYPES | {"compression_input_tokens", "compression_output_tokens"},
    "exporter_cost": frozenset({*(name for name, _ in COST_METRICS.values()), "copilot_ai_units"}),
    "exporter_latency": LATENCY_TYPES - MCP_LATENCY_TYPES - {"latency_session"},
    "exporter_reliability_activity": frozenset({
        "agent_tool_calls", "agent_inference_calls", "agent_turns", "conversation_turns", "retries", "retry_failures",
        "invalid_chunks", "routing_failures", "model_selections", "hooks_run", "critical_paths_captured",
        "ws_full_context", "ws_incremental", "opencode_steps", "opencode_steps_completed", "opencode_steps_failed",
        "opencode_model_steps", "auth_selections", "terminal_flicker", "stream_output_rate",
        "gemini_recovery_attempts", "gemini_recoveries_succeeded", "gemini_recoveries_failed",
        "websocket_connections", "websocket_events", "websocket_requests",
        "app_tool_count", "app_connector_count", "skill_selections", "skill_selection_reduction_bps",
        *(kind for kind, _ in GAUGE_METRICS.values()), *CODEX_DIAGNOSTIC_METRICS.values(),
    }),
    "exporter_mcp": frozenset({"tool_calls", "tool_calls_per_turn", "mcp_connections", "mcp_calls", "mcp_errors", "mcp_discoveries"}),
    "exporter_mcp_latency": MCP_LATENCY_TYPES,
    "exporter_productivity": frozenset({
        "latency_session", "exported_sessions", "opened_prs", "commit_commands", "subagent_sessions",
        *EDIT_OUTCOMES.values(), *LINE_CHANGES.values(), *COUNT_BREAKDOWNS["gemini_cli.file.operation.count"][1].values(),
        *SCORE_METRICS.values(), "feedback_positive", "feedback_negative", "summaries_applied", "summaries_failed",
        "agent_edit_responses", "cloud_sessions", "cloud_prs_ready", "context_compressions", "agent_runs", "plans_executed",
        "goals_created", "goals_resumed", "goals_completed", "goals_budget_limited", "goals_usage_limited", "goals_blocked",
        "desktop_runs_ended", "desktop_runs_completed", "desktop_runs_failed", "desktop_runs_limited",
        "steps_with_cache_reads", "steps_with_cache_writes", "opencode_session_failures",
        "gemini_runs_completed", "gemini_runs_failed", "gemini_runs_limited",
        "copilot_user_actions", *COPILOT_ACTIONS.values(),
        "opencode_idle_messages",
    }),
}
METRIC_TYPES = frozenset().union(*EXPORTER_METRIC_GROUPS.values())
SUPPORTED_METRICS = frozenset({
    *LATENCY_METRICS, *TOKEN_METRICS, *TOKEN_BREAKDOWNS, *COUNT_METRICS, *COUNT_BREAKDOWNS,
    *COST_METRICS, *SCORE_METRICS, *GAUGE_METRICS, *CODEX_DIAGNOSTIC_METRICS,
})
EXPORTER_SOURCE_NAMES = SUPPORTED_METRICS | TRACE_METRICS.keys()
MODEL_OPERATIONS = frozenset({"chat", "text_completion", "generate_content", "inference", "embeddings"})


def metric_type(name: str, unit: str, attrs: dict[str, Any]) -> tuple[str, float] | None:
    operation = attrs.get("gen_ai.operation.name")
    if name in GAUGE_METRICS:
        kind, units = GAUGE_METRICS[name]
        return (kind, 1.0) if unit in units else None
    if name in LATENCY_METRICS:
        latency = LATENCY_METRICS[name]
        if name == "gen_ai.client.operation.duration" and operation not in MODEL_OPERATIONS:
            latency = {"invoke_agent": "agent_run", "execute_tool": "tool"}.get(str(operation), "")
            if not latency:
                return None
        if unit == "s" or (not unit and (name.startswith(("gen_ai.", "mcp.")) or name in {
            "copilot_chat.time_to_first_token", "copilot_chat.agent.invocation.duration", "codex.goal.duration_s",
        })):
            return f"latency_{latency}", 1000.0
        if unit in ("", "ms"):
            return f"latency_{latency}", 1.0
        return None
    if name in COST_METRICS:
        kind, scale = COST_METRICS[name]
        valid_units = ("", "1", "USD", "{USD}") if scale == 1 else ("", "1", "uUSD", "{microusd}")
        return (kind, scale) if unit in valid_units else None
    if name in SCORE_METRICS:
        return (SCORE_METRICS[name], 1.0) if unit in ("", "1") else None
    if name in CODEX_DIAGNOSTIC_METRICS:
        return CODEX_DIAGNOSTIC_METRICS[name], 1.0
    if name in COUNT_METRICS or name in COUNT_BREAKDOWNS:
        if unit not in ("", "1") and not (unit.startswith("{") and unit.endswith("}")):
            return None
        label = COUNT_METRICS.get(name)
        if name in COUNT_BREAKDOWNS:
            key, tags = COUNT_BREAKDOWNS[name]
            action = attrs.get(key) or (attrs.get("action") if label == "copilot_user_actions" else None)
            label = tags.get(str(action or ""), label)
        return (label, 1.0) if label else None
    if unit not in ("", "1", "{token}", "{tokens}"):
        return None
    if name in TOKEN_METRICS:
        return TOKEN_METRICS[name], 1.0
    if name in TOKEN_BREAKDOWNS and (name != "gen_ai.client.token.usage" or operation in MODEL_OPERATIONS):
        key, tags = TOKEN_BREAKDOWNS[name]
        label = tags.get(str(attrs.get(key) or ""))
        return (label, 1.0) if label else None
    return None


def make_metric_point(
    *,
    org_id: UUID,
    occurred_at: datetime,
    started_at: datetime,
    end_ns: int,
    start_ns: int,
    agent: str,
    team: str,
    model: str,
    metric_name: str,
    raw_name: str,
    identity: tuple[str, ...],
    cumulative: bool,
    total: float,
    bounds: tuple[float, ...],
    buckets: tuple[int, ...],
) -> GenAiMetricPoint | None:
    if (not math.isfinite(total) or not 0 <= total <= 1e15
        or not valid_buckets(bounds, buckets) or not end_ns or start_ns > end_ns
        or (cumulative and not start_ns)):
        return None
    # Hash the approved series dimensions. Persist no raw instance ID or user identifier.
    series_id = hashlib.sha256(json.dumps((agent, team, model, raw_name, metric_name, identity, bounds)).encode()).digest()
    event_id = hashlib.sha256(
        b"genai-metric:" + series_id + f":{start_ns}:{end_ns}".encode()
    ).digest()
    return GenAiMetricPoint(
        org_id, occurred_at, started_at, series_id, agent, team, model, metric_name, raw_name,
        cumulative, total, bounds, buckets, event_id,
    )


def valid_buckets(bounds: tuple[float, ...], buckets: tuple[int, ...]) -> bool:
    if not bounds and not buckets:
        return True
    return (
        len(bounds) <= 128 and len(buckets) == len(bounds) + 1
        and all(math.isfinite(v) and 0 <= v <= 1e12 for v in bounds)
        and all(a < b for a, b in pairwise(bounds))
        and all(type(count) is int and 0 <= count <= 1_000_000_000 for count in buckets)
    )
