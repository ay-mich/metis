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
    text: "Select one or more coding agent providers to compare or isolate their metrics, or click All Providers to view combined activity.",
  },
  team_filter: {
    title: "Team Filter",
    text: "Select one or more engineering teams to scope reporting metrics based on your imported seat roster or ingest key defaults.",
  },
  date_range_filter: {
    title: "Date Range",
    text: "Choose a relative lookback window (7d, 14d, 30d, 90d) or pick a custom start and end date for all charts and tables.",
  },
  theme_toggle: {
    title: "Appearance",
    text: "Switch between Light and Dark mode. Defaults to your system color scheme and remembers your override across sessions.",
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
  user_recent_activity: {
    title: "Recent Activity Log",
    text: "Chronological metadata for individual API requests and tool calls. Prompts, assistant responses, code snippets, and tool arguments are never captured.",
  },
  activity_timestamp: {
    title: "Timestamp",
    text: "Local date and time when the API request or tool call was recorded.",
  },
  activity_target: {
    title: "Model / Tool",
    text: "The LLM model invoked (for API requests) or the tool executed (for tool calls), along with the coding agent and surface.",
  },
  activity_tokens: {
    title: "Token Breakdown",
    text: "Uncached input, output, and cache-read token counts for each API request.",
  },
  activity_cache_hit: {
    title: "Request Cache Hit %",
    text: "Percentage of prompt tokens served from the provider prompt cache on this request.",
  },
  activity_cost: {
    title: "Request Cost",
    text: "Estimated API cost in USD for this individual model call.",
  },
  activity_duration: {
    title: "Duration",
    text: "Wall-clock execution or API response time in milliseconds.",
  },
  activity_outcome: {
    title: "Status / Outcome",
    text: "HTTP status or error category for API calls, or accept/reject decision and execution result for tool calls.",
  },
  activity_session: {
    title: "Session ID",
    text: "Short identifier grouping requests and tool calls from the same coding session. Click a session chip to filter the table to that session.",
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

  // ── In-App Changes / Audit Log ───────────────────────────────────────────
  changes_total: {
    title: "Total Recorded Changes",
    text: "All workspace changes recorded in the selected date window, including account updates, team label changes, provider toggles, seat costs, and API keys.",
  },
  changes_accounts: {
    title: "Account & Team Changes",
    text: "New accounts discovered or imported, team label reassignments, display name edits, and license status updates.",
  },
  changes_providers: {
    title: "Provider & Budget Changes",
    text: "Coding agent providers added or removed in Settings, plus monthly seat cost and budget adjustments.",
  },
  changes_api_keys: {
    title: "API Key Changes",
    text: "Ingest API keys created, renamed, reassigned to a default team, or revoked.",
  },
  changes_table: {
    title: "Workspace Change Log",
    text: "Chronological audit trail of everything that changed inside this workspace, including who made the change and what values were updated.",
  },

  // ── Insights, Forecasts & Calculated Metrics ─────────────────────────────
  insights_panel: {
    title: "Automated Insights",
    text: "Calculated forecasts, statistical anomalies, outliers, and opportunities derived from your telemetry. Click Why? on any row for details, or check off insights as done.",
  },
  spend_forecast_chart: {
    title: "Daily Spend & 7-Day Forecast",
    text: "Historical daily API spend (solid area) with a 7-day projected run-rate trend (dashed line), daily average reference, and flagged spend spikes (amber/rose dots).",
  },
  spend_cost_per_req: {
    title: "Cost per Request",
    text: "Average estimated USD spent per API call for this developer (Est. Cost ÷ Requests). High values typically reflect heavier models or large uncached contexts.",
  },
  spend_share_pct: {
    title: "Share of Spend",
    text: "Percentage of total workspace API spend generated by this developer. Developers spending ≥2× the org median are flagged as outliers.",
  },
  spend_user_cache_hit: {
    title: "Developer Cache Hit %",
    text: "Share of this developer's prompt tokens served from cache. Low cache hit % often explains unusually high per-request spend.",
  },
  seat_team_utilization_chart: {
    title: "Team Utilization & Engagement",
    text: "Compares active versus dormant seats across each team alongside the org-wide distribution of Power, Regular, Light, and Dormant developers.",
  },
  seat_engagement_tier: {
    title: "Engagement Tier",
    text: "Segments developers relative to org median requests: Power (≥1.75× median), Regular, Light (<35% of median), and Dormant (no recent activity).",
  },
  seat_total_cost: {
    title: "Total Monthly Cost",
    text: "Combined monthly seat license fee plus estimated API usage spend in the selected window.",
  },
  cache_vs_org_avg: {
    title: "Variance vs. Org Avg",
    text: "Percentage-point difference between this developer's cache hit ratio and the organization average. Negative values indicate lower-than-average prompt reuse.",
  },
  cache_est_upside: {
    title: "Est. Savings Upside",
    text: "Additional USD that could be saved in this period if this developer's prompt cache hit ratio reached the 70% target benchmark.",
  },
  adoption_depth_reliability_chart: {
    title: "Engagement Depth & API Reliability",
    text: "Tracks average weekly active coding hours per developer (bars) alongside weekly API error rate percentage (line) to spot friction or reliability regressions.",
  },
  tool_share_pct: {
    title: "Share of Tool Calls",
    text: "Percentage of all recorded agent tool invocations accounted for by this tool.",
  },
  tool_friction_signal: {
    title: "Tool Trust Signal",
    text: "Classifies developer approval behavior: High Trust (≥90% accepted), Normal (75–89%), or High Friction (<75% accepted).",
  },

  // ── Deep Insights, Productivity & MCP ────────────────────────────────────
  productivity_net_loc: {
    title: "Net Code Output",
    text: "Lines of code added minus lines removed as emitted by OTLP productivity metrics (Claude Code and Gemini CLI).",
  },
  productivity_commits_prs: {
    title: "AI-Assisted Commits & PRs",
    text: "Count of git commits and pull requests created during agent sessions, alongside average lines added per commit.",
  },
  mcp_share: {
    title: "MCP Server Share",
    text: "Percentage of all recorded tool calls routed to Model Context Protocol (MCP) servers (MCP:* or mcp__*).",
  },
  session_depth_median: {
    title: "Median Session Depth",
    text: "Median number of LLM request turns per coding session, plus the 90th-percentile (P90) depth and average cost per session.",
  },
  adoption_cohorts: {
    title: "Adoption Maturity Cohorts",
    text: "Segments seats into Power (≥10 active days or ≥50 requests), Regular (3–9 active days), Casual (1–2 active days), and Dormant (0 activity).",
  },
  session_depth_chart: {
    title: "Session Depth Distribution",
    text: "Histogram of how many LLM turns developers run per session, distinguishing quick one-off questions from deep multi-step agent loops.",
  },
  cadence_heatmap: {
    title: "Activity Cadence Heatmap",
    text: "Request intensity by day of week and hour (UTC), highlighting peak engineering hours and weekend/off-hours usage.",
  },
  productivity_daily_chart: {
    title: "Daily Lines of Code",
    text: "Daily trend of lines added versus lines removed across AI coding agent sessions.",
  },
  productivity_by_team: {
    title: "Productivity by Team",
    text: "Lines added, removed, net LOC, commits, and pull requests aggregated per engineering team.",
  },
  mcp_server_table: {
    title: "MCP Server Analytics",
    text: "Usage, active developers, user approval rates, success rates, and average latency for every MCP server invoked by coding agents.",
  },
  mcp_server_col: {
    title: "MCP Server",
    text: "Server namespace parsed automatically from MCP:<server> and mcp__<server>__<tool> tool call telemetry.",
  },
  reasoning_share: {
    title: "Reasoning / Thinking Token Share",
    text: "Percentage of output tokens spent on internal chain-of-thought reasoning across reasoning-capable models (e.g. Claude Opus/Sonnet thinking, o3, Gemini thoughts).",
  },
  right_sizing_savings: {
    title: "Model Right-Sizing Savings",
    text: "Estimated monthly savings (~70% cost reduction) if short 1–2 turn sessions on expensive frontier models (Opus, GPT-5, o3, Pro) were routed to faster mid-tier models.",
  },
  latency_p95: {
    title: "Model P95 Latency",
    text: "95th-percentile API response duration across all model calls, alongside P50 median and P99 tail latency.",
  },
  rate_limit_errors: {
    title: "Rate-Limit & Overload Errors",
    text: "Count of HTTP 429 (rate limit) and 529 (overloaded) responses indicating quota exhaustion or provider throttling.",
  },
  reasoning_table: {
    title: "Reasoning Token Breakdown by Model",
    text: "Compares hidden thinking/reasoning tokens against total output tokens for each model to quantify thinking overhead.",
  },
  right_sizing_table: {
    title: "Model Right-Sizing Candidates",
    text: "Frontier models used on quick 1–2 turn sessions where a mid-tier model (e.g. Sonnet, Flash, Mini) would likely deliver similar quality at ~70% lower cost.",
  },
  latency_reliability_table: {
    title: "Model Latency (P50 / P95 / P99) & Reliability",
    text: "Per-model response latency percentiles alongside error rates and 429/529 rate-limit throttling counts.",
  },
  tool_hotspots_table: {
    title: "Tool Latency & Error Hotspots",
    text: "Agent tools ranked by execution failures, developer rejection rates, and P95 latency to pinpoint workflow friction.",
  },
  client_versions_table: {
    title: "Client Version Drift (IT Fleet Hygiene)",
    text: "Breakdown of coding agent CLI and IDE client versions active across your organization to spot outdated clients missing fixes or telemetry features.",
  },

  // ── Application Settings ──────────────────────────────────────────────────
  app_settings_localization: {
    title: "Localization & Timezone",
    text: "Controls how dates, timestamps, and time-of-day heatmaps are formatted in the UI. All raw telemetry remains stored canonically in UTC.",
  },
  app_settings_timezone: {
    title: "Display Timezone",
    text: "IANA timezone (e.g. Australia/Sydney) used to convert stored UTC timestamps for display and to align the Activity Cadence Heatmap.",
  },
  app_settings_date_format: {
    title: "Date Format",
    text: "Preferred date layout applied across tables, audit logs, and activity timestamps.",
  },
  app_settings_time_format: {
    title: "Time Format",
    text: "Switch between 24-hour clock (14:30) and 12-hour clock (2:30 PM) across the dashboard.",
  },
  app_settings_week_start: {
    title: "Week Starts On",
    text: "Sets the first day of the week in weekly cadence visualizations such as the Activity Cadence Heatmap.",
  },
  app_settings_defaults: {
    title: "Workspace & Analytics Defaults",
    text: "Organization-wide default thresholds and reporting windows applied across Metis views.",
  },
  app_settings_org_name: {
    title: "Organization Name",
    text: "Display name for this workspace, recorded in audit logs and setup summaries.",
  },
  app_settings_default_range: {
    title: "Default Date Range",
    text: "Initial lookback window used when opening Metis without an explicit date range in the URL.",
  },
  app_settings_dormant_days: {
    title: "Seat Dormancy Threshold",
    text: "Default number of inactive days before a licensed seat is flagged as dormant on Seat Utilization.",
  },
  app_settings_cache_target: {
    title: "Cache Hit Ratio Target",
    text: "Target prompt cache hit percentage shown as the benchmark line on Cache Efficiency and used to estimate savings upside.",
  },
  app_settings_seat_cost: {
    title: "Default Monthly Seat Cost",
    text: "Default per-seat monthly license cost in USD used as the baseline for seat cost tracking.",
  },
} as const satisfies Record<string, TooltipEntry>;

export type TooltipKey = keyof typeof TOOLTIPS;

export function getTooltip(key: TooltipKey): TooltipEntry {
  return TOOLTIPS[key];
}
