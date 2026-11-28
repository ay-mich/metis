import { useMemo } from "react";
import { Blocks, Users, Wrench } from "lucide-react";
import { DataTable, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { formatNumber, type DeepInsightSections, type InsightCard, type McpServerRow, type ToolHotspotRow } from "../lib/api";

export function Mcp({ mcp, tool_hotspots: toolHotspots }: DeepInsightSections["mcp"]) {
  const mcpColumns = useMemo<Column<McpServerRow>[]>(
    () => [
      {
        key: "server_name",
        label: "MCP Server",
        tooltipKey: "mcp_server_name",
        sortValue: (s) => s.server_name,
        cellClassName: "font-mono font-medium text-slate-900",
        render: (s) => s.server_name,
      },
      {
        key: "calls",
        label: "Calls",
        tooltipKey: "mcp_calls",
        align: "right",
        sortValue: (s) => s.calls,
        cellClassName: "tabular-nums text-slate-800",
        render: (s) => s.calls.toLocaleString(),
      },
      {
        key: "unique_users",
        label: "Active Users",
        tooltipKey: "mcp_unique_users",
        align: "right",
        sortValue: (s) => s.unique_users,
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => s.unique_users.toLocaleString(),
      },
      {
        key: "accept_rate_pct",
        label: "Accept Rate",
        tooltipKey: "mcp_accept_rate",
        align: "right",
        sortValue: (s) => s.accept_rate_pct ?? -1,
        cellClassName: "tabular-nums text-emerald-700",
        render: (s) => (s.accept_rate_pct !== null ? `${s.accept_rate_pct}%` : "—"),
      },
      {
        key: "success_rate_pct",
        label: "Success Rate",
        tooltipKey: "mcp_success_rate",
        align: "right",
        sortValue: (s) => s.success_rate_pct ?? -1,
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => (s.success_rate_pct !== null ? `${s.success_rate_pct}%` : "—"),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Latency",
        tooltipKey: "mcp_avg_duration",
        align: "right",
        sortValue: (s) => s.avg_duration_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (s) => (s.avg_duration_ms > 0 ? `${Math.round(s.avg_duration_ms).toLocaleString()} ms` : "—"),
      },
    ],
    []
  );

  const toolHotspotColumns = useMemo<Column<ToolHotspotRow>[]>(
    () => [
      {
        key: "tool_name",
        label: "Tool",
        tooltipKey: "hotspot_tool_name",
        sortValue: (r) => r.tool_name,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.tool_name,
      },
      {
        key: "calls",
        label: "Calls",
        tooltipKey: "hotspot_calls",
        align: "right",
        sortValue: (r) => r.calls,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => r.calls.toLocaleString(),
      },
      {
        key: "failure_rate_pct",
        label: "Failure Rate",
        tooltipKey: "hotspot_failure_rate",
        align: "right",
        sortValue: (r) => r.failure_rate_pct,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.failure_rate_pct >= 10 ? "font-medium text-rose-600" : "text-slate-700"}>
            {r.failure_rate_pct}% ({r.failure_count})
          </span>
        ),
      },
      {
        key: "reject_rate_pct",
        label: "Reject Rate",
        tooltipKey: "hotspot_reject_rate",
        align: "right",
        sortValue: (r) => r.reject_rate_pct,
        cellClassName: "tabular-nums",
        render: (r) => (
          <span className={r.reject_rate_pct >= 20 ? "font-medium text-amber-700" : "text-slate-700"}>
            {r.reject_rate_pct}%
          </span>
        ),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Latency",
        tooltipKey: "hotspot_avg_duration",
        align: "right",
        sortValue: (r) => r.avg_duration_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (r) => (r.avg_duration_ms > 0 ? `${Math.round(r.avg_duration_ms).toLocaleString()} ms` : "—"),
      },
      {
        key: "p95_duration_ms",
        label: "P95 Latency",
        tooltipKey: "hotspot_p95_duration",
        align: "right",
        sortValue: (r) => r.p95_duration_ms,
        cellClassName: "tabular-nums font-medium text-slate-900",
        render: (r) => (r.p95_duration_ms > 0 ? `${Math.round(r.p95_duration_ms).toLocaleString()} ms` : "—"),
      },
    ],
    []
  );

  const highlights: InsightCard[] = [];
  const busiestServer = mcp.servers[0];
  if (busiestServer) {
    highlights.push({
      id: `mcp_usage:${busiestServer.server_name}`,
      kind: "benchmark",
      severity: "info",
      title: "Most-used MCP server",
      metric: busiestServer.server_name,
      detail: `${busiestServer.unique_users.toLocaleString()} developers made ${busiestServer.calls.toLocaleString()} calls to this server in the selected period.`,
    });
  }
  const mostFailures = toolHotspots[0];
  if (mostFailures && mostFailures.failure_count > 0) {
    highlights.push({
      id: `tool_failures:${mostFailures.tool_name}`,
      kind: "outlier",
      severity: "warning",
      title: "Most recorded tool failures",
      metric: mostFailures.tool_name,
      detail: `${mostFailures.failure_count.toLocaleString()} executions failed. The failure rate was ${mostFailures.failure_rate_pct}% among calls with a known outcome.`,
    });
  }

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          label="MCP Server Share"
          value={mcp.summary.total_tool_calls > 0 ? `${mcp.summary.mcp_share_pct}%` : "—"}
          subtext={`${formatNumber(mcp.summary.total_mcp_calls)} MCP calls`}
          tooltipKey="mcp_share"
          icon={<Blocks className="h-4 w-4" />}
        />
        <KpiCard
          label="MCP Servers Used"
          value={mcp.summary.unique_servers.toLocaleString()}
          tooltipKey="mcp_servers_used"
          icon={<Users className="h-4 w-4" />}
        />
        <KpiCard
          label="Tool Calls"
          value={formatNumber(mcp.summary.total_tool_calls)}
          tooltipKey="mcp_total_tool_calls"
          icon={<Wrench className="h-4 w-4" />}
        />
      </div>

      <InsightsPanel
        storageKey="mcp"
        title="MCP Insights"
        headline={mcp.summary.total_tool_calls > 0 ? `${mcp.summary.mcp_share_pct}% of recorded tool calls went to MCP servers.` : "No tool calls in this date range."}
        highlights={highlights}
      />

      <DataTable
        title="MCP Server Analytics"
        titleTooltipKey="mcp_server_table"
        rows={mcp.servers}
        columns={mcpColumns}
        rowKey={(s) => s.server_name}
        defaultSortKey="calls"
        defaultSortDir="desc"
        searchPlaceholder="Search MCP servers…"
        emptyMessage="No MCP server calls in this date range."
      />

      <DataTable
        title="Tool Latency & Error Hotspots"
        titleTooltipKey="tool_hotspots_table"
        rows={toolHotspots}
        columns={toolHotspotColumns}
        rowKey={(r) => r.tool_name}
        defaultSortKey="failure_rate_pct"
        defaultSortDir="desc"
        searchPlaceholder="Search tools…"
        emptyMessage="No tool execution telemetry recorded in this window."
      />
    </div>
  );
}
