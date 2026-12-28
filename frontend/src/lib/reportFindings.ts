import { formatNumber, type DeepInsightSections, type InsightCard } from "./api.ts";

type ProductivityFindingInput = Pick<
  DeepInsightSections["productivity"],
  "session_depth" | "productivity" | "productivity_insights"
>;

export function productivityHeadline(input: ProductivityFindingInput): string {
  if (input.productivity_insights?.headline) return input.productivity_insights.headline;
  const hasFindings = productivityFindings(input).length > 0;
  return hasFindings
    ? "Recorded code changes and session patterns."
    : "No code output or session telemetry in this date range.";
}

export function productivityFindings({
  session_depth: sess,
  productivity,
  productivity_insights: backendInsights,
}: ProductivityFindingInput): InsightCard[] {
  if (backendInsights) return backendInsights.highlights;
  const highlights: InsightCard[] = [];
  if (sess.summary.total_sessions > 0) {
    highlights.push({
      id: "session_depth",
      kind: "benchmark",
      severity: "info",
      title: "Session depth",
      metric: `${sess.summary.median_turns} turns at the median`,
      detail: `Across ${sess.summary.total_sessions.toLocaleString()} recorded sessions, 90% had ${sess.summary.p90_turns} request turns or fewer. The session-depth chart shows how much activity comes from shorter sessions.`,
    });
  }
  if (productivity.by_team.length > 0) {
    highlights.push({
      id: "code_change_mix",
      kind: "benchmark",
      severity: "info",
      title: "Reported code changes",
      metric: `${formatNumber(productivity.summary.loc_added + productivity.summary.loc_removed)} lines changed`,
      detail: `Agents reported ${formatNumber(productivity.summary.loc_added)} lines added and ${formatNumber(productivity.summary.loc_removed)} removed. The team breakdown shows where those changes were reported.`,
    });
  }
  return highlights;
}

type ReliabilityFindingInput = Pick<
  DeepInsightSections["reliability_overview"],
  "latency_reliability" | "reliability_insights"
>;

export function reliabilityHeadline({
  latency_reliability: latencyRel,
  reliability_insights: backendInsights,
}: ReliabilityFindingInput): string {
  if (backendInsights?.headline) return backendInsights.headline;
  return latencyRel.summary.total_requests + latencyRel.summary.total_errors > 0
    ? `API error rate of ${latencyRel.summary.error_rate_pct}% for this date range.`
    : "No API request or error telemetry in this date range.";
}

export function reliabilityFindings({
  latency_reliability: latencyRel,
  reliability_insights: backendInsights,
}: ReliabilityFindingInput): InsightCard[] {
  if (backendInsights) return backendInsights.highlights;
  const highlights: InsightCard[] = [];
  if (latencyRel.summary.rate_limit_errors > 0) {
    highlights.push({
      id: "rate_limits",
      kind: "outlier",
      severity: "warning",
      title: "Rate limits and overload",
      metric: `${latencyRel.summary.rate_limit_errors.toLocaleString()} errors`,
      detail: "Use the model breakdown to see which models received rate-limit or overload responses in the selected period.",
    });
  }
  if (latencyRel.summary.p95_ms > 0) {
    highlights.push({
      id: "p95_latency",
      kind: "benchmark",
      severity: "info",
      title: "Response time at the 95th percentile",
      metric: `${Math.round(latencyRel.summary.p95_ms).toLocaleString()} ms`,
      detail: "95% of requests with recorded duration finished within this time. Compare P95 and P50 in the model breakdown to see how far slower responses deviate from the median.",
    });
  }
  return highlights;
}

type McpFindingInput = Pick<
  DeepInsightSections["mcp"],
  "mcp" | "tool_hotspots" | "mcp_insights"
>;

export function mcpHeadline({
  mcp,
  mcp_insights: backendInsights,
}: Pick<DeepInsightSections["mcp"], "mcp" | "mcp_insights">): string {
  if (backendInsights?.headline) return backendInsights.headline;
  return mcp.summary.total_tool_calls > 0
    ? `${mcp.summary.mcp_share_pct}% of individual tool events were tagged as MCP.`
    : "No individual tool events in this date range.";
}

export function mcpFindings({
  mcp,
  tool_hotspots: toolHotspots,
  mcp_insights: backendInsights,
}: McpFindingInput): InsightCard[] {
  if (backendInsights) return backendInsights.highlights;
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
  return highlights;
}
