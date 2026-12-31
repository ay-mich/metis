import { test } from "node:test";
import assert from "node:assert/strict";
import {
  mcpFindings,
  mcpHeadline,
  productivityFindings,
  productivityHeadline,
  reliabilityFindings,
  reliabilityHeadline,
} from "../src/lib/reportFindings.ts";

test("reportFindings prefers backend statistical insights when available", () => {
  const backendCard = {
    id: "reliability_p95_spike",
    kind: "anomaly",
    severity: "critical",
    title: "1 P95 Latency Spike Detected",
    metric: "12,500 ms on 11-06",
    detail: "P95 latency spiked above baseline.",
  };
  const relInput = {
    latency_reliability: {
      summary: {
        total_requests: 100,
        timed_requests: 100,
        total_errors: 2,
        rate_limit_errors: 1,
        error_rate_pct: 1.96,
        p50_ms: 900,
        p95_ms: 12500,
        p99_ms: 15000,
      },
      by_model: [],
      daily: [],
    },
    reliability_insights: {
      headline: "Reliability attention needed.",
      highlights: [backendCard],
      metrics: {
        error_rate_pct: 1.96,
        rate_limit_share_pct: 50.0,
        p95_ms: 12500,
        p95_p50_ratio: 13.89,
        latency_anomaly_count: 1,
        rate_limit_burst_count: 0,
        outdated_client_users: 0,
        version_fragmentation_providers: 0,
      },
      anomalies: [],
    },
  };
  assert.deepEqual(reliabilityFindings(relInput), [backendCard]);
  assert.equal(reliabilityHeadline(relInput), "Reliability attention needed.");

  const mcpCard = {
    id: "mcp_failing_servers",
    kind: "anomaly",
    severity: "critical",
    title: "Failing MCP Server",
    metric: "jira (65.0% ok)",
    detail: "Server 'jira' succeeded on 65.0% of calls.",
  };
  const mcpInput = {
    mcp: { summary: { total_mcp_calls: 40, total_tool_calls: 100, mcp_share_pct: 40, unique_servers: 1 }, servers: [] },
    tool_hotspots: [],
    mcp_insights: {
      headline: "1 failing MCP server flagged.",
      highlights: [mcpCard],
      metrics: {
        mcp_share_pct: 40,
        unique_servers: 1,
        failing_server_count: 1,
        slow_server_count: 0,
        overall_recovery_rate_pct: null,
        low_recovery_tool_count: 0,
        high_failure_tool_count: 0,
      },
    },
  };
  assert.deepEqual(mcpFindings(mcpInput), [mcpCard]);
  assert.equal(mcpHeadline(mcpInput), "1 failing MCP server flagged.");

  const prodCard = {
    id: "productivity_pr_trend",
    kind: "trend",
    severity: "positive",
    title: "Pull Request Output Trend",
    metric: "+50.0% (12 PRs)",
    detail: "PR output rose.",
  };
  const prodInput = {
    productivity: {
      summary: { loc_added: 100, loc_removed: 20, net_loc: 80, commits: 4, prs: 12, loc_per_commit: 25, tool_events: 10, successful_tools: 10 },
      daily: [],
      by_team: [],
      tool_activity: [],
    },
    session_depth: {
      summary: { total_sessions: 5, avg_turns: 4, median_turns: 4, p90_turns: 8, avg_cost_usd: 0.1, priced_sessions: 5, avg_tokens: 1000, avg_duration_min: 5 },
      buckets: [],
    },
    productivity_insights: {
      headline: "Net +80 LOC across 5 sessions.",
      highlights: [prodCard],
      metrics: {
        loc_trend_pct: null,
        pr_trend_pct: 50,
        short_session_pct: 0,
        multi_model_share_pct: 0,
        tool_success_rate_pct: 100,
        pr_merge_rate_pct: null,
        ci_pass_rate_pct: null,
        deploy_failure_rate_pct: null,
      },
    },
  };
  assert.deepEqual(productivityFindings(prodInput), [prodCard]);
  assert.equal(productivityHeadline(prodInput), "Net +80 LOC across 5 sessions.");
});

test("reportFindings falls back cleanly when backend insights are omitted", () => {
  const relFallback = reliabilityFindings({
    latency_reliability: {
      summary: {
        total_requests: 50,
        timed_requests: 50,
        total_errors: 2,
        rate_limit_errors: 2,
        error_rate_pct: 3.8,
        p50_ms: 500,
        p95_ms: 1500,
        p99_ms: 2000,
      },
      by_model: [],
      daily: [],
    },
  });
  assert.equal(relFallback.length, 2);
  assert.equal(relFallback[0].id, "rate_limits");
});
