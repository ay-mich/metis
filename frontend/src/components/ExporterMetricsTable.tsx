import { useState } from "react";
import { getAgentLabel } from "../lib/agents";
import { formatMoney, formatNumber, type ExporterMetricRow } from "../lib/api";
import { ChartPagination, EXPORTER_CHART_PAGE_SIZE } from "./ChartPagination";
import { InsightBars } from "./InsightBars";
import { DataTable, InfoTooltip, settingsControlClass, type Column } from "./ui";

const metricLabels: Record<string, string> = {
  app_tool_count: "Discovered app tools",
  app_connector_count: "Discovered app connectors",
  skill_selection_reduction_bps: "Skill catalog reduction",
  gauge_memory_bytes: "Gemini memory usage",
  gauge_cpu_pct: "Gemini CPU usage",
  gauge_tool_queue: "Gemini tool queue depth",
  gauge_exec_connections: "Codex active execution connections",
  gauge_exec_processes: "Codex active execution processes",
  copilot_user_actions: "Copilot engagement actions",
  latency_codex_model_span: "Codex model span duration",
  latency_codex_trace_span: "Codex trace span duration",
  latency_vscode_first_progress: "VS Code time to visible progress",
  latency_vscode_progress_termination: "VS Code time to end without visible progress",
  opencode_idle_messages: "OpenCode messages at session idle",
  latency_api_request: "API request duration",
  latency_websocket_request: "WebSocket request duration",
  latency_tool: "Tool duration",
  latency_operation: "Model operation duration",
  latency_inference: "Inference duration",
  latency_turn: "End-to-end turn duration",
  latency_first_token: "Time to first token",
  latency_first_model_message: "Time to first model message",
  latency_first_chunk: "Time to first response chunk",
  latency_output_chunk: "Time between response chunks",
  latency_agent_run: "Agent run duration",
  latency_session: "Session duration",
  input_tokens: "Input tokens",
  output_tokens: "Output tokens",
  cache_read_tokens: "Cache read tokens",
  cache_write_tokens: "Cache write tokens",
  reasoning_tokens: "Reasoning tokens",
  tool_tokens: "Tool tokens",
  total_tokens: "Total turn tokens",
  estimated_turn_cost_usd: "Estimated turn cost",
  agent_tool_calls: "Tool calls per agent run",
  agent_inference_calls: "Model calls per agent run",
  agent_turns: "Turns per agent run",
  conversation_turns: "Turns per conversation",
  retries: "Retries",
  retry_failures: "Retry failures",
  invalid_chunks: "Invalid response chunks",
  accepted_lines_added: "Accepted lines added",
  accepted_lines_removed: "Accepted lines removed",
  edits_accepted: "Edits accepted",
  edits_rejected: "Edits rejected",
  edits_saved: "Edits saved",
  opened_prs: "Agent-created pull requests",
  commit_commands: "Successful Git commit commands",
  exported_sessions: "Sessions started",
  subagent_sessions: "Subagent sessions started",
  files_created: "File creates",
  files_read: "File reads",
  files_updated: "File updates",
  tool_calls: "Tool calls",
  tool_calls_per_turn: "Tool calls counted within turns",
  mcp_connections: "MCP connections",
  mcp_calls: "MCP calls",
  mcp_errors: "MCP call errors",
  mcp_discoveries: "MCP protocol discoveries",
  latency_mcp_call: "MCP call duration",
  latency_mcp_discovery: "MCP protocol discovery",
  latency_mcp_list_tools: "MCP tool listing",
  latency_mcp_uncached_tools: "Uncached MCP tool discovery",
  latency_mcp_client_operation: "MCP client operation",
  latency_mcp_server_operation: "MCP server operation",
  latency_mcp_client_session: "MCP client session",
  latency_mcp_server_session: "MCP server session",
  ws_full_context: "Full-context WebSocket sends",
  ws_incremental: "Incremental WebSocket sends",
  copilot_ai_units: "Copilot AI units",
  reported_step_cost_usd: "Provider-reported step cost",
  reported_session_cost_usd: "Provider-reported session cost",
  compression_input_tokens: "Tokens before context compression",
  compression_output_tokens: "Tokens after context compression",
  session_tokens: "Session token volume",
  edit_similarity_survival: "Edit similarity at follow-up",
  edit_no_revert_survival: "Edit no-revert score",
  latency_copilot_hook: "Copilot hook duration",
  stream_output_rate: "Output rate after first chunk",
  desktop_runs_ended: "Antigravity runs ended with another reason",
  desktop_runs_completed: "Antigravity runs ended normally",
  desktop_runs_failed: "Antigravity runs ended with an error",
  desktop_runs_limited: "Antigravity runs reached the step limit",
};

export function exporterMetricLabel(name: string) {
  const words = name.replace(/^latency_/, "").replaceAll("_", " ");
  return metricLabels[name] ?? `${words.charAt(0).toUpperCase()}${words.slice(1)}${name.startsWith("latency_") ? " duration" : ""}`;
}

const commonColumns: Column<ExporterMetricRow>[] = [
  { key: "provider", label: "Provider", tooltipKey: "exporter_metric_provider",
    sortValue: (r) => getAgentLabel(r.agent_type), render: (r) => getAgentLabel(r.agent_type) },
  { key: "model", label: "Model", tooltipKey: "exporter_metric_model",
    sortValue: (r) => r.model, render: (r) => r.model === "unknown" ? "—" : r.model },
  { key: "source", label: "Metric", tooltipKey: "exporter_metric_source",
    sortValue: (r) => `${exporterMetricLabel(r.metric_name)} ${r.source_metric}`,
    render: (r) => <div>
      <div className="font-medium">{exporterMetricLabel(r.metric_name)}</div>
      <div className="break-all font-mono text-xs text-slate-500">{r.source_metric}</div>
    </div> },
];

const tokenColumns: Column<ExporterMetricRow>[] = [
  ...commonColumns,
  { key: "total", label: "Tokens", tooltipKey: "exporter_metric_tokens", align: "right",
    sortValue: (r) => r.total, render: (r) => [
      formatNumber(Math.round(r.samples > 0 ? r.total / r.samples : r.total)),
      r.samples > 0 ? ` avg (${r.samples.toLocaleString()})` : "",
    ].join("") },
];

const latencyColumns: Column<ExporterMetricRow>[] = [
  ...commonColumns,
  { key: "samples", label: "Samples", tooltipKey: "exporter_metric_samples", align: "right",
    sortValue: (r) => r.samples, render: (r) => r.samples.toLocaleString() },
  { key: "p50", label: "P50 upper bound", tooltipKey: "exporter_metric_p50", align: "right",
    sortValue: (r) => r.p50_upper_ms,
    render: (r) => r.p50_upper_ms === null ? "Unbounded" : `≤ ${r.p50_upper_ms.toLocaleString()} ms` },
  { key: "p95", label: "P95 upper bound", tooltipKey: "exporter_metric_p95", align: "right",
    sortValue: (r) => r.p95_upper_ms,
    render: (r) => r.p95_upper_ms === null ? "Unbounded" : `≤ ${r.p95_upper_ms.toLocaleString()} ms` },
];

const latencyTarget: Column<ExporterMetricRow> = { key: "within_one_second", label: "Within 1 s", tooltipKey: "exporter_first_response_target",
  align: "right", cellClassName: "whitespace-nowrap tabular-nums",
  sortValue: (r) => (r.within_one_second == null || r.samples <= 0 ? null : r.within_one_second / r.samples),
  exportValue: (r) => (r.within_one_second == null || r.samples <= 0 ? null : Math.floor((100 * r.within_one_second) / r.samples)),
  render: (r) => (r.within_one_second == null || r.samples <= 0 ? "—" : `≥ ${Math.floor((100 * r.within_one_second) / r.samples)}%`) };
const responseLatencyColumns = [...latencyColumns, latencyTarget];

const costColumns: Column<ExporterMetricRow>[] = [
  ...commonColumns,
  { key: "total", label: "Reported value", tooltipKey: "exporter_metric_cost", align: "right",
    sortValue: (r) => r.total, render: (r) => r.metric_name === "copilot_ai_units"
      ? `${r.total.toLocaleString(undefined, { maximumFractionDigits: 4 })} AIU`
      : r.samples > 0 ? `${formatMoney(r.total / r.samples)} avg (${r.samples.toLocaleString()})` : formatMoney(r.total) },
];

const activityColumns: Column<ExporterMetricRow>[] = [
  ...commonColumns,
  { key: "total", label: "Reported value", tooltipKey: "exporter_metric_activity_value", align: "right",
    sortValue: exporterValue,
    render: (r) => `${formatExporterValue(exporterValue(r), r.metric_name)}${r.samples > 0 ? " avg" : ""}` },
  { key: "samples", label: "Samples", tooltipKey: "exporter_metric_activity_samples", align: "right",
    sortValue: (r) => r.samples, render: (r) => r.samples > 0 ? r.samples.toLocaleString() : "—" },
];

const tables = {
  tokens: { title: "Exporter Token Totals", tooltipKey: "exporter_tokens", columns: tokenColumns },
  latency: { title: "Exporter Latency Histograms", tooltipKey: "exporter_latency", columns: responseLatencyColumns },
  cost: { title: "Exporter Cost & Usage Units", tooltipKey: "exporter_cost", columns: costColumns },
  reliability: { title: "Exporter Agent Activity & Retries", tooltipKey: "exporter_reliability_activity", columns: activityColumns },
  productivity: { title: "Exporter Productivity Metrics", tooltipKey: "exporter_productivity", columns: activityColumns },
  mcp: { title: "Exporter Tool & Connection Counts", tooltipKey: "exporter_mcp", columns: activityColumns },
  mcpLatency: { title: "MCP Protocol & Connection Timing", tooltipKey: "exporter_mcp_latency", columns: latencyColumns },
} as const;

function exporterValue(row: ExporterMetricRow): number {
  const value = row.samples > 0 ? row.total / row.samples : row.total;
  if (row.metric_name === "latency_session") return value / 1_000;
  if (row.metric_name === "gauge_memory_bytes") return value / 1_048_576;
  if (row.metric_name === "skill_selection_reduction_bps") return value / 100;
  if (row.metric_name === "edit_similarity_survival" || row.metric_name === "edit_no_revert_survival") return value * 100;
  return value;
}

function formatExporterValue(value: number, metric: string): string {
  if (metric.endsWith("_usd")) return formatMoney(value);
  if (metric.endsWith("_bytes") && metric !== "gauge_memory_bytes") return `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })} B`;
  if (metric.endsWith("_ms")) return `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })} ms`;
  const suffixes: Record<string, string> = {
    latency_session: " s", gauge_memory_bytes: " MiB", gauge_cpu_pct: "%", skill_selection_reduction_bps: "%",
    edit_similarity_survival: "%", edit_no_revert_survival: "%", stream_output_rate: " tok/s", copilot_ai_units: " AIU",
  };
  return `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })}${suffixes[metric] ?? ""}`;
}

function ExporterMetricChart({ rows, title }: { rows: ExporterMetricRow[]; title: string }) {
  const [selection, setSelection] = useState("");
  const [page, setPage] = useState(0);
  const groups = new Map<string, ExporterMetricRow[]>();
  for (const row of rows) {
    const key = JSON.stringify([row.metric_name, row.source_metric, row.samples > 0]);
    const group = groups.get(key);
    if (group) group.push(row);
    else groups.set(key, [row]);
  }
  const selected = groups.has(selection) ? selection : groups.keys().next().value ?? "";
  const activeRows = groups.get(selected) ?? [];
  const example = activeRows[0];
  if (!example) return null;
  const currentPage = Math.min(page, Math.ceil(activeRows.length / EXPORTER_CHART_PAGE_SIZE) - 1);
  const offset = currentPage * EXPORTER_CHART_PAGE_SIZE;
  const chartRows = activeRows.slice(offset, offset + EXPORTER_CHART_PAGE_SIZE).map((row) => ({
    label: `${getAgentLabel(row.agent_type)}${row.model === "unknown" ? "" : ` · ${row.model}`}`,
    detail: row.samples ? `${row.samples.toLocaleString()} samples` : undefined,
    value: exporterValue(row),
  }));
  return <InsightBars title={`${title} comparison`} tooltipKey="exporter_chart" rows={chartRows}
    subtitle={`${exporterMetricLabel(example.metric_name)} · ${example.samples > 0 ? "Average per sample" : "Total"}`}
    exportFilename={`metis-exporter-${example.metric_name}`}
    exportCsv={() => ({
      headers: ["Provider", "Model", "Metric", "Source Metric", "Value", "Samples"],
      rows: activeRows.map((row) => [
        getAgentLabel(row.agent_type),
        row.model,
        exporterMetricLabel(row.metric_name),
        row.source_metric,
        exporterValue(row),
        row.samples,
      ]),
    })}
    series={[{ key: "value", label: exporterMetricLabel(example.metric_name), color: "indigo" }]}
    formatValue={(value) => formatExporterValue(value, example.metric_name)}
    control={<div className="flex flex-wrap items-center gap-2">
      <div className="flex min-w-0 max-w-full items-center gap-1.5">
        <select aria-label={`${title} metric`} value={selected} className={`${settingsControlClass} min-w-0 max-w-64 truncate`}
          onChange={(event) => { setSelection(event.target.value); setPage(0); }}>
          {Array.from(groups, ([key, [row]]) => <option key={key} value={key}>
            {exporterMetricLabel(row.metric_name)} · {row.source_metric} · {row.samples > 0 ? "Average" : "Total"}
          </option>)}
        </select>
        <InfoTooltip tooltipKey="exporter_chart_metric" />
      </div>
      <ChartPagination page={currentPage} total={activeRows.length} onChange={setPage} />
    </div>} />;
}

export function ExporterMetricsTable({ rows, kind = "tokens" }: { rows: ExporterMetricRow[]; kind?: keyof typeof tables }) {
  const { title, tooltipKey, columns } = tables[kind];
  if (!rows.length && (kind === "latency" || kind === "tokens")) return null;
  return <div className="space-y-4">
    {rows.length > 0 && kind !== "latency" && kind !== "mcpLatency" && <ExporterMetricChart rows={rows} title={title} />}
    <DataTable
    title={title}
    titleTooltipKey={tooltipKey}
    rows={rows}
    columns={columns}
    rowKey={(r) => JSON.stringify([r.agent_type, r.model, r.source_metric, r.metric_name])}
    defaultSortKey={kind === "latency" || kind === "mcpLatency" ? "samples" : "total"}
    emptyMessage="No matching exporter metrics in this date range."
    searchPlaceholder="Search providers and metrics…"
    exportFilename={`metis-exporter-${kind}.csv`}
    />
  </div>;
}
