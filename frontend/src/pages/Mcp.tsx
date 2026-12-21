import { mcpFindings } from "../lib/reportFindings";
import { useMemo } from "react";
import { DrilldownLink } from "../components/DrilldownLink";
import { ExporterMetricsTable } from "../components/ExporterMetricsTable";
import { ExporterTimingChart } from "../components/ExporterTimingChart";
import { InsightBars } from "../components/InsightBars";
import { ToolEventCount, useToolEventDrilldown, type ToolEventReportFilters } from "../components/ToolEventDrilldown";
import { Blocks, Users, Wrench } from "lucide-react";
import { DataTable, EmptyState, InsightsPanel, KpiCard, type Column } from "../components/ui";
import { formatNumber, type DeepInsightSections, type McpServerRow, type ToolHotspotRow } from "../lib/api";
import { resolveReportEmptyState } from "../lib/reportStates";

export function Mcp({
  mcp,
  tool_hotspots: toolHotspots,
  exporter_mcp: exporterMetrics = [],
  exporter_mcp_latency: exporterLatency = [],
  canConfigure = true,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
  onSelectTool,
  getToolHref,
  analyticsFilters,
}: DeepInsightSections["mcp"] & {
  canConfigure?: boolean;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
  onSelectTool: (toolName: string) => void;
  getToolHref: (toolName: string) => string;
  analyticsFilters: ToolEventReportFilters;
}) {
  const { openToolEvents, toolEventsDialog } = useToolEventDrilldown(analyticsFilters);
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
        render: (r) => (
          <DrilldownLink href={getToolHref(r.tool_name)} onNavigate={() => onSelectTool(r.tool_name)}>
            {r.tool_name}
          </DrilldownLink>
        ),
      },
      {
        key: "calls",
        label: "Calls",
        tooltipKey: "hotspot_calls",
        align: "right",
        sortValue: (r) => r.calls,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => (
          <ToolEventCount count={r.calls} label={`View ${r.calls} calls for ${r.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: r.tool_name, outcome: "all" })} />
        ),
      },
      {
        key: "failure_rate_pct",
        label: "Failure Rate",
        tooltipKey: "hotspot_failure_rate",
        align: "right",
        sortValue: (r) => r.failure_rate_pct,
        cellClassName: "tabular-nums",
        render: (r) => r.failure_rate_pct === null ? "—" : (
          <span className={r.failure_rate_pct >= 10 ? "font-medium text-rose-600" : "text-slate-700"}>
            {r.failure_rate_pct}% (<ToolEventCount count={r.failure_count} label={`View ${r.failure_count} failures for ${r.tool_name}`}
              onOpen={() => openToolEvents({ tool_name: r.tool_name, outcome: "failed" })} />)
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
        render: (r) => r.reject_rate_pct === null ? "—" : (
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
      {
        key: "followed_by_success",
        label: "Follow-up Success",
        tooltipKey: "hotspot_tool_recovery",
        align: "right",
        sortValue: (r) => r.eligible_failures ? r.followed_by_success / r.eligible_failures : null,
        cellClassName: "tabular-nums whitespace-nowrap",
        render: (r) => r.eligible_failures ? <>
          {r.followed_by_success.toLocaleString()} / {r.eligible_failures.toLocaleString()}
          {r.median_recovery_seconds != null && (
            <div className="text-xs text-slate-500">{r.median_recovery_seconds.toLocaleString()} s median</div>
          )}
        </> : "—",
      },
    ],
    [getToolHref, onSelectTool, openToolEvents]
  );

  const exporterCallRows = exporterMetrics.filter((row) => row.metric_name === "mcp_calls");
  const exporterCalls = exporterCallRows.reduce((total, row) => total + row.total, 0);
  const highlights = mcpFindings({ mcp, tool_hotspots: toolHotspots });
  const isEmptyReport =
    mcp.summary.total_tool_calls === 0 &&
    exporterMetrics.length === 0 &&
    exporterLatency.length === 0 &&
    mcp.servers.length === 0 &&
    toolHotspots.length === 0;
  const emptyCopy = resolveReportEmptyState("MCP and tool telemetry", hasActiveFilters);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="MCP Server Share"
          value={mcp.summary.total_tool_calls > 0 ? `${mcp.summary.mcp_share_pct}%` : "—"}
          subtext={`${formatNumber(mcp.summary.total_mcp_calls)} MCP-tagged tool events`}
          tooltipKey="mcp_share"
          icon={<Blocks className="h-4 w-4" />}
        />
        <KpiCard
          label="Exporter MCP Calls"
          value={exporterCallRows.length > 0 ? formatNumber(exporterCalls) : "—"}
          subtext={exporterCallRows.length > 0 ? "Reported by agent telemetry" : "No MCP call counters in this date range"}
          tooltipKey="mcp_exporter_calls"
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
        headline={mcp.summary.total_tool_calls > 0 ? `${mcp.summary.mcp_share_pct}% of individual tool events were tagged as MCP.` : "No individual tool events in this date range."}
        highlights={highlights}
      />

      {isEmptyReport && (
        <EmptyState
          title={emptyCopy.title}
          description={emptyCopy.description}
          hasActiveFilters={hasActiveFilters}
          onClearFilters={onClearFilters}
          onOpenSetup={onOpenSetup}
          canConfigure={canConfigure}
        />
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <InsightBars id="mcp-recovery" className="scroll-mt-6"
            title="Same-Tool Follow-Up Outcomes" tooltipKey="mcp_recovery_chart"
            exportFilename="metis-mcp-followup-outcomes"
            exportCsv={() => ({
              headers: ["Tool", "Eligible Failures", "Succeeded", "Failed Again", "No Execution Observed"],
              rows: toolHotspots
                .filter((row) => row.eligible_failures > 0)
                .sort((a, b) => b.eligible_failures - a.eligible_failures)
                .slice(0, 6)
                .map((row) => [
                  row.tool_name,
                  row.eligible_failures,
                  row.followed_by_success,
                  row.followups - row.followed_by_success,
                  row.eligible_failures - row.followups,
                ]),
            })}
            emptyMessage="No timed follow-up windows for tool failures in this date range."
            rows={toolHotspots.filter((row) => row.eligible_failures > 0)
              .sort((a, b) => b.eligible_failures - a.eligible_failures).slice(0, 6).map((row) => ({
                label: row.tool_name,
                succeeded: row.followed_by_success,
                failed: row.followups - row.followed_by_success,
                unobserved: row.eligible_failures - row.followups,
              }))}
            series={[
              { key: "succeeded", label: "Succeeded", color: "emerald", stack: "outcome" },
              { key: "failed", label: "Failed again", color: "rose", stack: "outcome" },
              { key: "unobserved", label: "No execution observed", color: "slate", stack: "outcome" },
            ]} />
        <ExporterTimingChart id="mcp-exporter-timing" rows={exporterLatency} title="MCP Exporter Timing" />
      </div>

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
        exportFilename="metis-mcp-servers.csv"
        exportRows={(rows) => ({
          headers: ["MCP Server", "Calls", "Active Users", "Accept Rate (%)", "Success Rate (%)", "Avg Latency (ms)"],
          rows: rows.map((s) => [
            s.server_name,
            s.calls,
            s.unique_users,
            s.accept_rate_pct,
            s.success_rate_pct,
            s.avg_duration_ms > 0 ? Math.round(s.avg_duration_ms) : null,
          ]),
        })}
      />

      <div id="mcp-hotspots" className="scroll-mt-6"><DataTable
        title="Tool Latency & Error Hotspots"
        titleTooltipKey="tool_hotspots_table"
        rows={toolHotspots}
        columns={toolHotspotColumns}
        rowKey={(r) => r.tool_name}
        defaultSortKey="failure_rate_pct"
        defaultSortDir="desc"
        searchPlaceholder="Search tools…"
        emptyMessage="No tool execution telemetry recorded in this window."
        onRowClick={(r) => onSelectTool(r.tool_name)}
        exportFilename="metis-mcp-tool-hotspots.csv"
        exportRows={(rows) => ({
          headers: [
            "Tool",
            "Calls",
            "Failure Rate (%)",
            "Failures",
            "Reject Rate (%)",
            "Avg Latency (ms)",
            "P95 Latency (ms)",
            "Eligible Failures",
            "Followed by Success",
          ],
          rows: rows.map((r) => [
            r.tool_name,
            r.calls,
            r.failure_rate_pct,
            r.failure_count,
            r.reject_rate_pct,
            r.avg_duration_ms > 0 ? Math.round(r.avg_duration_ms) : null,
            r.p95_duration_ms > 0 ? Math.round(r.p95_duration_ms) : null,
            r.eligible_failures,
            r.followed_by_success,
          ]),
        })}
      /></div>

      <ExporterMetricsTable rows={exporterMetrics} kind="mcp" />
      <ExporterMetricsTable rows={exporterLatency} kind="mcpLatency" />
      {toolEventsDialog}
    </div>
  );
}
