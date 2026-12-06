import { formatNumber, type DeepInsightSections, type InsightCard } from "./api";

export function productivityFindings({ session_depth: sess, productivity }: Pick<DeepInsightSections["productivity"], "session_depth" | "productivity">): InsightCard[] {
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

export function reliabilityFindings({ latency_reliability: latencyRel }: Pick<DeepInsightSections["reliability_overview"], "latency_reliability">): InsightCard[] {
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

export function mcpFindings({ mcp, tool_hotspots: toolHotspots }: Pick<DeepInsightSections["mcp"], "mcp" | "tool_hotspots">): InsightCard[] {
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
