export interface TooltipEntry {
  title: string;
  text: string;
}

/**
 * Centralized UI tooltip registry.
 *
 * Add new metric, column, chart, or filter explanations here and reference them
 * by key via `<InfoTooltip tooltipKey="..." />`, `KpiCard`, or `DataTable`.
 * Keep copy plain-English and concise (1–2 sentences).
 */
export const TOOLTIPS = {
  // ── Global Header Controls ───────────────────────────────────────────────
  workspace_switcher: {
    title: "Workspace Mode",
    text: "Switch between your Live Workspace telemetry and an isolated 120-seat Acme Corp Demo dataset. Demo data never mixes with your real metrics.",
  },
  provider_filter: {
    title: "Provider Filter",
    text: "Scope all charts, KPIs, and tables to a single coding agent or provider, or choose All Providers to see combined activity.",
  },
  team_filter: {
    title: "Team Filter",
    text: "Filter reporting metrics to a specific engineering team based on your imported seat roster or ingest key defaults.",
  },
  date_range_filter: {
    title: "Date Range",
    text: "Controls the lookback window (in days) used to calculate totals, trends, and per-developer breakdowns.",
  },

  // ── Home Overview ────────────────────────────────────────────────────────
  connected_providers: {
    title: "Connected Agents & Providers",
    text: "Shows coding agents enabled in Settings. Green means telemetry has been received; click any provider chip to filter reports to it.",
  },
  active_seats_overview: {
    title: "Active Seats",
    text: "Developers who ran at least one session in the last 30 days compared to total licensed seats in your roster.",
  },
  daily_spend_trend: {
    title: "Daily Spend Trend",
    text: "Estimated daily API spend in USD based on reported cost or token usage priced against standard model rates.",
  },

  // ── Seat Utilization ─────────────────────────────────────────────────────
  licensed_seats: {
    title: "Licensed Seats",
    text: "Total paid or tracked developer seats in this workspace, imported from your CSV roster or auto-discovered from telemetry.",
  },
  active_seats_7d_30d: {
    title: "Active Seats (7d / 30d)",
    text: "Count of developers with at least one recorded request in the past 7 days versus the past 30 days.",
  },
  dormant_seats: {
    title: "Dormant Seats",
    text: "Licensed seats with zero recorded activity longer than your dormant threshold (e.g., 14 days). Strong candidates for license reclamation.",
  },
  reclaimable_spend: {
    title: "Reclaimable Spend",
    text: "Estimated monthly subscription spend tied to dormant seats, calculated from the monthly seat cost in your imported roster.",
  },
  dormant_threshold: {
    title: "Dormant Threshold",
    text: "Number of consecutive inactive days before a seat is flagged as dormant.",
  },
  seat_status: {
    title: "Seat Status",
    text: "Active means the developer used a coding agent within the dormant threshold; Dormant means no activity in that window.",
  },
  seat_last_seen: {
    title: "Last Seen",
    text: "Most recent date telemetry was received for this developer (scoped to the selected provider if filtered).",
  },
  seat_sessions: {
    title: "Sessions",
    text: "Distinct coding sessions started by this developer during the selected date range.",
  },
  seat_cost_monthly: {
    title: "Monthly Seat Cost",
    text: "Fixed monthly license fee for this developer's seat, imported from your roster CSV.",
  },

  // ── Spend & Token Burn ───────────────────────────────────────────────────
  estimated_spend: {
    title: "Estimated Spend",
    text: "Total estimated API cost in USD across the selected date range, using provider-reported cost or token-based pricing fallback.",
  },
  total_tokens: {
    title: "Total Tokens",
    text: "Combined count of uncached input, output, cache write, and cache read tokens processed in the selected window.",
  },
  api_requests: {
    title: "API Requests",
    text: "Total successful model inference calls recorded in the selected date range, along with average estimated cost per request.",
  },
  cache_read_volume: {
    title: "Cache Read Volume",
    text: "Total prompt tokens served from the provider's prompt cache instead of being re-sent at full input price.",
  },
  spend_by_model: {
    title: "Spend by Model",
    text: "Breaks down estimated API cost by model name so you can spot which models drive the largest share of spend.",
  },
  spend_by_team: {
    title: "Spend by Team",
    text: "Aggregates estimated API spend, active users, and token volume across each engineering team.",
  },
  top_spenders: {
    title: "Top Spenders",
    text: "Developers ranked by estimated API spend in the selected window. Click any row to inspect their individual analytics.",
  },
  io_tokens: {
    title: "Input / Output Tokens",
    text: "Uncached input tokens sent to the model versus output tokens generated back. Output tokens typically cost 3–5× more than input.",
  },

  // ── Prompt Cache Efficiency ──────────────────────────────────────────────
  cache_hit_ratio: {
    title: "Cache Hit Ratio",
    text: "Percentage of all prompt tokens served from cache rather than re-processed from scratch. Higher is better — cached reads cost ~90% less and respond faster.",
  },
  cache_savings_usd: {
    title: "Estimated Savings via Caching",
    text: "Estimated USD saved because cache read tokens were billed at discounted cache rates instead of full uncached input rates.",
  },
  cache_read_tokens: {
    title: "Cache Read Tokens",
    text: "Prompt tokens matched and reused from an existing prompt cache. Typically billed at ~10% of normal input token cost.",
  },
  uncached_input_tokens: {
    title: "Uncached Input Tokens",
    text: "Fresh prompt tokens billed at full input price, plus cache writes (tokens stored into cache for reuse on subsequent turns).",
  },
  daily_cache_hit_ratio: {
    title: "Daily Cache Hit Ratio",
    text: "Tracks day-by-day cache reuse percentage. Sudden drops often point to short sessions, frequent context resets, or changing system prompts.",
  },
  total_prompt_tokens: {
    title: "Total Prompt Tokens",
    text: "Sum of uncached input, cache write, and cache read tokens sent to the model (the denominator for Cache Hit Ratio).",
  },
  per_user_cache_efficiency: {
    title: "Per-User Cache Efficiency",
    text: "Ranks developers from lowest to highest cache hit ratio so you can spot workflows with low prompt reuse. Below 50% is highlighted in amber.",
  },

  // ── Weekly Adoption ──────────────────────────────────────────────────────
  latest_wau: {
    title: "Weekly Active Users (WAU)",
    text: "Unique developers who made at least one coding agent API call during the most recent week.",
  },
  sessions_per_user: {
    title: "Sessions per Active User",
    text: "Average number of distinct coding sessions per active developer in the latest week — a signal of habitual daily adoption.",
  },
  active_coding_hours: {
    title: "Active Coding Hours",
    text: "Total time developers spent actively interacting with coding agents during the latest week, aggregated from session activity metrics.",
  },
  api_error_rate: {
    title: "API Error Rate",
    text: "Percentage of total API calls (requests + errors) that failed due to rate limits, overload, or server errors.",
  },
  wau_and_sessions_chart: {
    title: "WAU & Sessions Trend",
    text: "Compares weekly unique active developers (bars) against total coding sessions (line) over the last 8 weeks.",
  },
  client_surfaces: {
    title: "Client Surfaces",
    text: "Shows where developers run their agents — such as Terminal CLI, IDE extensions, Desktop apps, or direct API calls.",
  },
  api_errors_by_category: {
    title: "API Errors by Category",
    text: "Groups failed API calls by sanitized error type (such as rate_limit or overloaded) without storing any prompt or response text.",
  },
  top_tool_calls: {
    title: "Top Tool Calls & Accept Rates",
    text: "Most frequently invoked agent tools (e.g., Edit, Bash, Read) along with how often developers approved or rejected them.",
  },
  tool_calls_count: {
    title: "Tool Calls",
    text: "Total times the coding agent invoked this tool in the selected time window.",
  },
  tool_accepted: {
    title: "Accepted",
    text: "Number of tool invocations approved by the developer (or auto-approved for the session).",
  },
  tool_rejected: {
    title: "Rejected",
    text: "Number of tool invocations denied or aborted by the developer before execution.",
  },
  tool_accept_rate: {
    title: "Accept Rate",
    text: "Percentage of decided tool calls that were accepted (Accepted ÷ (Accepted + Rejected)).",
  },
  tool_avg_duration: {
    title: "Average Duration",
    text: "Mean execution time in milliseconds for this tool to complete.",
  },

  // ── User Detail ──────────────────────────────────────────────────────────
  user_sessions_active_time: {
    title: "Sessions & Active Time",
    text: "Distinct coding sessions and total active agent hours for this developer, compared against the prior period of equal length.",
  },
  user_daily_spend_requests: {
    title: "Daily Spend & Requests",
    text: "Shows this developer's daily estimated API spend (area) alongside request volume (line).",
  },
  user_weekly_activity: {
    title: "Weekly Activity Trend",
    text: "Week-over-week sessions (bars) and active hours (line) to spot ramp-up or drop-off patterns.",
  },
  user_daily_token_volume: {
    title: "Daily Token Volume",
    text: "Stacked breakdown of daily cache reads, cache writes, uncached input, and output tokens.",
  },

  // ── API Keys Telemetry ───────────────────────────────────────────────────
  key_requests: {
    title: "Ingest Requests",
    text: "Total OTLP HTTP requests authenticated with this API key during the selected window.",
  },
  key_frequency: {
    title: "Usage Frequency",
    text: "Average OTLP requests per active day for this key, helping identify heavily used vs. idle keys.",
  },
  key_events_payload: {
    title: "Events & Payload",
    text: "Total telemetry events extracted and raw payload bytes ingested through this key.",
  },
  key_ingest_performance: {
    title: "Ingest Performance",
    text: "Average and peak server-side processing latency (in ms) plus HTTP error rate for telemetry sent with this key.",
  },
  key_signal_breakdown: {
    title: "Signal Breakdown",
    text: "Share of OTLP traffic arriving on /v1/logs, /v1/metrics, and /v1/traces for this key.",
  },
} as const satisfies Record<string, TooltipEntry>;

export type TooltipKey = keyof typeof TOOLTIPS;

export function getTooltip(key: TooltipKey): TooltipEntry {
  return TOOLTIPS[key];
}
