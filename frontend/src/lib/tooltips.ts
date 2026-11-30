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
  report_export_link: {
    title: "Export report data",
    text: "Opens Data Exports in Application Settings with the current report and filters prefilled.",
  },
  report_exports: {
    title: "Data exports",
    text: "Download CSV tables from selected reports in this workspace. Exports contain aggregate report data and use the same ranking limits as the dashboard.",
  },
  report_export_selection: {
    title: "Select all reports",
    text: "Selects all reports available in this export view. Individual developer data is available when opening exports from a profile.",
  },
  bulk_developer_selection: {
    title: "Select developers to edit",
    text: "Use the row checkboxes to choose developers. The header checkbox applies to the visible search results, and earlier selections stay selected.",
  },
  bulk_developer_team: {
    title: "Set developer team",
    text: "Changes the team for every selected developer. An empty team field assigns them to Unassigned.",
  },
  display_currency: {
    title: "Display currency",
    text: "Automatic uses AUD for Australian timezones and USD elsewhere. AUD is an indicative ECB conversion applied to the report; stored amounts and CSV exports are in USD.",
  },
  adoption_interval: {
    title: "Adoption interval",
    text: "Group activity by UTC day, week, or calendar month. Each period counts distinct developers instead of adding daily totals.",
  },
  spend_team_developers: {
    title: "Active developers",
    text: "Distinct developers with recorded model activity for this team in the selected period.",
  },
  analytics_retry: {
    title: "Retry loading metrics",
    text: "Request fresh data for the current workspace and filters.",
  },
  pricing_coverage: {
    title: "Pricing coverage",
    text: "Reported costs come from telemetry and estimated costs use Metis's model rates. Historical amounts lack source attribution. Unavailable requests have no reliable price.",
  },
  monthly_seat_fee: {
    title: "Monthly seat fee",
    text: "Configured monthly license fee for this developer, displayed in your selected currency (stored in USD).",
  },
  insight_section_links: {
    title: "On this page",
    text: "Jump directly to a section while keeping your workspace and filters.",
  },
  developer_profile_link: {
    title: "Developer profile",
    text: "Open the developer’s activity, spend, model usage, and cache metrics. Date and provider filters carry over.",
  },
  developer_roster: {
    title: "Developer roster",
    text: "Search developer names and identifiers, check seat activity, and open an individual profile.",
  },
  cache_savings_upside: {
    title: "Potential additional cache savings",
    text: "Estimated savings for the listed developers if they reached your cache hit target. The estimate requires pricing coverage for the cache reads.",
  },
  cache_below_target: {
    title: "Developers below 50% cache hits",
    text: "Number of developers in the table whose cache reads account for less than half of their prompt tokens.",
  },
  cache_reuse_multiplier: {
    title: "Cache reuse",
    text: "Cache-read tokens per cache-write token during the selected period.",
  },
  mcp_servers_used: {
    title: "MCP servers used",
    text: "Number of distinct MCP servers called in the selected period.",
  },
  mcp_total_tool_calls: {
    title: "Tool calls",
    text: "Total recorded tool executions across MCP servers and other agent tools.",
  },
  reliability_error_rate: {
    title: "API error rate",
    text: "Recorded API errors as a share of recorded requests and errors combined.",
  },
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
    text: "Report dates use UTC. Relative ranges include the current UTC day, and custom ranges include both dates.",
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
    text: "Estimated daily API spend based on reported cost or token usage priced against standard model rates.",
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

  // ── Spend & Token Burn ───────────────────────────────────────────────────
  estimated_spend: {
    title: "Estimated Spend",
    text: "Known API cost from provider reports, token estimates, and historical records, displayed in your selected currency. Requests with unavailable pricing are excluded.",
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

  // ── Prompt Cache Efficiency ──────────────────────────────────────────────
  cache_hit_ratio: {
    title: "Cache Hit Ratio",
    text: "Percentage of all prompt tokens served from cache rather than re-processed from scratch. Higher is better — cached reads cost ~90% less and respond faster.",
  },
  cache_savings_usd: {
    title: "Estimated Savings via Caching",
    text: "Estimated amount saved because cache read tokens were billed at discounted cache rates instead of full uncached input rates.",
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
  per_user_cache_efficiency: {
    title: "Per-User Cache Efficiency",
    text: "Ranks developers from lowest to highest cache hit ratio so you can spot workflows with low prompt reuse. Below 50% is highlighted in amber.",
  },

  // ── Weekly Adoption ──────────────────────────────────────────────────────
  latest_wau: {
    title: "Active developers",
    text: "Distinct developers with recorded API activity in the latest selected day, week, or month.",
  },
  sessions_per_user: {
    title: "Sessions per Active User",
    text: "Average number of distinct coding sessions per active developer in the latest period — a signal of habitual daily adoption.",
  },
  active_coding_hours: {
    title: "Active Coding Hours",
    text: "Total time developers spent actively interacting with coding agents during the latest period, aggregated from session activity metrics.",
  },
  api_error_rate: {
    title: "API Error Rate",
    text: "Percentage of total API calls (requests + errors) that failed due to rate limits, overload, or server errors.",
  },
  wau_and_sessions_chart: {
    title: "Active developers and sessions",
    text: "Compares distinct active developers with recorded sessions for each period in your date selection.",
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
    text: "Estimated API cost for this individual model call, displayed in your selected currency.",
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
  key_expiry: {
    title: "Ingest Key Expiry",
    text: "Metis rejects this key after its expiry. Rotate legacy keys without an expiry to set a lifetime.",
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
    text: "Calculated forecasts, statistical anomalies, outliers, and opportunities derived from your telemetry. Each finding explains the result and may suggest a next step. The first three open findings are visible. You can show more, mark them done, or restore reviewed findings.",
  },
  spend_forecast_chart: {
    title: "Daily Spend & 7-Day Forecast",
    text: "Historical daily API spend (solid area) with a 7-day projected run-rate trend (dashed line), daily average reference, and flagged spend spikes (amber/rose dots).",
  },
  spend_cost_per_req: {
    title: "Cost per Request",
    text: "Average estimated spend per API call for this developer (Est. Cost ÷ Requests). High values typically reflect heavier models or large uncached contexts.",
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
  cache_vs_org_avg: {
    title: "Variance vs. Org Avg",
    text: "Percentage-point difference between this developer's cache hit ratio and the organization average. Negative values indicate lower-than-average prompt reuse.",
  },
  cache_est_upside: {
    title: "Est. Savings Upside",
    text: "Additional amount that could be saved in this period if this developer's prompt cache hit ratio reached the configured workspace target.",
  },
  adoption_depth_reliability_chart: {
    title: "Engagement Depth & API Reliability",
    text: "Tracks active coding hours per developer and the API error rate for each period.",
  },
  tool_share_pct: {
    title: "Share of Tool Calls",
    text: "Share of all recorded agent tool invocations. The table shows the most-used tools.",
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
    text: "Median number of LLM request turns per coding session, plus the 90th-percentile (P90) depth and average cost among fully priced sessions.",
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
    text: "Request intensity by day of week and hour in the workspace’s configured timezone.",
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
    text: "Usage, active developers, approval rates, success rates, and average latency for the 25 most-used MCP servers.",
  },
  reasoning_share: {
    title: "Reasoning / Thinking Token Share",
    text: "Percentage of output tokens spent on internal chain-of-thought reasoning across reasoning-capable models (e.g. Claude Opus/Sonnet thinking, o3, Gemini thoughts).",
  },
  right_sizing_savings: {
    title: "Model Right-Sizing Savings",
    text: "Estimated monthly savings from routing fully priced short sessions to cheaper models, assuming a 70% cost reduction.",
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
    text: "Controls how timestamps and the hourly heatmap are displayed. Report date filters and daily and weekly buckets use UTC.",
  },
  app_settings_timezone: {
    title: "Display Timezone",
    text: "IANA timezone (e.g. Australia/Sydney) used to convert stored UTC timestamps for display and to align the Activity Cadence Heatmap.",
  },
  app_settings_locale: {
    title: "Language & Spelling",
    text: "Controls regional English spelling across navigation, headings, tooltips, and insights (for example Utilisation vs. Utilization). Defaults to Automatic from timezone.",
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

  // ── MCP & Tool Hotspots Columns ──────────────────────────────────────────
  mcp_server_name: {
    title: "MCP Server",
    text: "Model Context Protocol server namespace parsed from recorded MCP tool call telemetry.",
  },
  mcp_calls: {
    title: "MCP Calls",
    text: "Total tool calls routed to this MCP server during the selected date range.",
  },
  mcp_unique_users: {
    title: "Unique Developers",
    text: "Distinct developers who invoked tools on this MCP server during the selected period.",
  },
  mcp_accept_rate: {
    title: "Accept Rate",
    text: "Percentage of decided calls to this MCP server that were approved by developers.",
  },
  mcp_success_rate: {
    title: "Success Rate",
    text: "Percentage of calls to this MCP server that completed without an execution error.",
  },
  mcp_avg_duration: {
    title: "Average Duration",
    text: "Mean execution latency in milliseconds for tool calls handled by this MCP server.",
  },
  hotspot_tool_name: {
    title: "Tool",
    text: "Agent or MCP tool name evaluated for execution failures, rejections, and tail latency.",
  },
  hotspot_calls: {
    title: "Tool Calls",
    text: "Total recorded invocations of this tool in the selected date window.",
  },
  hotspot_failure_rate: {
    title: "Failure Rate",
    text: "Percentage of tool executions that returned an error or failed to complete.",
  },
  hotspot_reject_rate: {
    title: "Rejection Rate",
    text: "Percentage of tool invocations denied or aborted by developers before execution.",
  },
  hotspot_avg_duration: {
    title: "Average Duration",
    text: "Mean wall-clock execution time in milliseconds for this tool.",
  },
  hotspot_p95_duration: {
    title: "P95 Duration",
    text: "95th-percentile execution latency in milliseconds, highlighting slow tail tool runs.",
  },

  // ── Reasoning & Model Right-Sizing Columns ───────────────────────────────
  reasoning_model: {
    title: "Model",
    text: "Reasoning-capable LLM model that emitted thinking or reasoning token counts.",
  },
  reasoning_agent: {
    title: "Agent",
    text: "Coding agent provider through which requests to this model were sent.",
  },
  reasoning_tokens: {
    title: "Reasoning Tokens",
    text: "Internal chain-of-thought or thinking tokens generated by the model before producing its final output.",
  },
  reasoning_output_tokens: {
    title: "Output Tokens",
    text: "Total output tokens generated by this model, including reasoning tokens where reported together.",
  },
  reasoning_share_pct: {
    title: "Reasoning Share",
    text: "Percentage of total output tokens spent on internal reasoning for this model.",
  },
  rightsize_model: {
    title: "Frontier Model",
    text: "High-cost frontier model used on short sessions that may be served by a lower-cost tier.",
  },
  rightsize_short_sessions: {
    title: "Short Sessions",
    text: "Count of 1–2 turn coding sessions run on this frontier model during the selected window.",
  },
  rightsize_short_spend: {
    title: "Short-Session Spend",
    text: "Estimated API spend generated by fully priced short sessions on this frontier model.",
  },
  rightsize_est_savings: {
    title: "Estimated Monthly Savings",
    text: "Projected monthly savings if fully priced short sessions were routed to a mid-tier model at ~70% lower cost.",
  },

  // ── Productivity by Team Columns ─────────────────────────────────────────
  prod_team: {
    title: "Team",
    text: "Engineering team attributed from your developer roster or ingest key default team.",
  },
  prod_loc_added: {
    title: "Lines Added",
    text: "Total lines of code added during AI coding agent sessions for this team.",
  },
  prod_loc_removed: {
    title: "Lines Removed",
    text: "Total lines of code deleted during AI coding agent sessions for this team.",
  },
  prod_net_loc: {
    title: "Net LOC",
    text: "Net change in lines of code (lines added minus lines removed) across agent sessions.",
  },
  prod_commits: {
    title: "Commits",
    text: "Git commits created during AI-assisted coding sessions for this team.",
  },
  prod_prs: {
    title: "Pull Requests",
    text: "Pull requests opened during AI-assisted coding sessions for this team.",
  },

  // ── Reliability & Client Versions Columns ────────────────────────────────
  rel_model: {
    title: "Model",
    text: "LLM model evaluated for API error rates, throttling, and response latency.",
  },
  rel_agent: {
    title: "Agent",
    text: "Coding agent provider issuing requests to this model.",
  },
  rel_requests: {
    title: "Requests",
    text: "Total recorded model API requests in the selected period.",
  },
  rel_error_rate: {
    title: "Error Rate",
    text: "Percentage of total API calls (requests plus errors) that failed.",
  },
  rel_rate_limits: {
    title: "Rate Limits",
    text: "Count of HTTP 429 (rate limit) and 529 (overloaded) responses recorded for this model.",
  },
  rel_p50_ms: {
    title: "P50 Latency",
    text: "Median (50th-percentile) API response duration in milliseconds.",
  },
  rel_p95_ms: {
    title: "P95 Latency",
    text: "95th-percentile API response duration in milliseconds, reflecting tail slowdowns.",
  },
  rel_p99_ms: {
    title: "P99 Latency",
    text: "99th-percentile API response duration in milliseconds, capturing extreme tail latency.",
  },
  client_agent: {
    title: "Agent",
    text: "Coding agent provider emitting client version metadata.",
  },
  client_surface: {
    title: "Client Surface",
    text: "Environment where the agent runs, such as CLI, IDE extension, or desktop app.",
  },
  client_version: {
    title: "Client Version",
    text: "Reported version string of the coding agent client or extension.",
  },
  client_active_users: {
    title: "Active Developers",
    text: "Distinct developers observed running this client version during the selected window.",
  },
  client_requests: {
    title: "Requests",
    text: "Total API requests sent from this client version during the selected period.",
  },
  client_last_seen: {
    title: "Last Seen",
    text: "Most recent timestamp telemetry was received from this client version.",
  },

  // ── Provider Detail & API Keys Overview KPIs ─────────────────────────────
  provider_signals_capturing: {
    title: "Signals Capturing",
    text: "Count of supported OpenTelemetry signals for this provider that have been observed in live telemetry.",
  },
  provider_api_requests: {
    title: "API Requests",
    text: "Total model API requests and errors recorded from this coding agent provider.",
  },
  provider_active_seats_tools: {
    title: "Active Seats & Tools",
    text: "Distinct developers observed using this provider alongside total tool calls captured.",
  },
  key_overview_total: {
    title: "Events Ingested",
    text: "Total telemetry events and raw OTLP payload volume ingested across all API keys in the selected window.",
  },
  key_overview_active: {
    title: "Active Keys",
    text: "Ingest API keys that received OTLP telemetry recently, compared against total, unused, and revoked keys.",
  },
  key_overview_requests: {
    title: "Ingest Requests",
    text: "Total authenticated OTLP HTTP requests received across all API keys in the selected window and lifetime.",
  },
  key_overview_errors: {
    title: "Ingest Latency & Errors",
    text: "Average server-side OTLP processing latency alongside the HTTP error rate across all API keys.",
  },

  // ── Instance Health / Metis Self-Observability ───────────────────────────
  sys_http_requests: {
    title: "HTTP Requests",
    text: "Total HTTP requests served by this Metis instance across OTLP ingest, dashboard API, auth, and health endpoints.",
  },
  sys_bandwidth: {
    title: "Bandwidth (Data In & Out)",
    text: "Total bytes received from OTLP clients and dashboard requests (Data In) plus bytes sent back in API and UI responses (Data Out).",
  },
  sys_messages_processed: {
    title: "Messages Processed",
    text: "Telemetry events written to PostgreSQL by the ingest pipeline, alongside deduplicated retries and average batch flush latency.",
  },
  sys_dlq_events: {
    title: "Dead-Letter Queue (DLQ)",
    text: "Malformed, oversized, or unparseable payloads quarantined to protect ingest throughput. Raw payload contents are never stored.",
  },
  sys_admin_logins: {
    title: "Admin Logins",
    text: "Successful and failed admin dashboard authentication attempts recorded during the selected period, plus distinct source IPs.",
  },
  sys_instance_runtime: {
    title: "Instance Runtime",
    text: "Live Metis process memory (RSS), PostgreSQL connection pool usage, database ping latency, and total database size.",
  },
  sys_bandwidth_chart: {
    title: "Daily Bandwidth (In vs. Out)",
    text: "Daily inbound OTLP/request volume compared against outbound dashboard API and UI response bytes.",
  },
  sys_pipeline_chart: {
    title: "Message Pipeline & DLQ",
    text: "Daily telemetry messages ingested into PostgreSQL, duplicate retries skipped, and payloads quarantined to the Dead-Letter Queue.",
  },
  sys_http_latency_chart: {
    title: "HTTP Traffic & Avg Latency",
    text: "Daily HTTP request volume, 4xx/5xx error counts, and average server-side response time in milliseconds.",
  },
  sys_resources_chart: {
    title: "Memory & Database Ping",
    text: "Periodic runtime snapshots tracking Metis process RSS memory (MB) and PostgreSQL round-trip ping latency (ms).",
  },
  sys_storage_table: {
    title: "Database Table Storage",
    text: "Largest PostgreSQL tables in this Metis database by total disk footprint (including indexes) and approximate live row counts.",
  },
  sys_routes_table: {
    title: "Traffic & Bandwidth by Endpoint Group",
    text: "Aggregated HTTP volume, error rates, inbound/outbound bytes, and server latency grouped by Metis route family.",
  },
  sys_route_group: {
    title: "Endpoint Group",
    text: "Low-cardinality route category (OTLP logs/metrics/traces, Analytics API, Auth API, Health probes, or Static UI).",
  },
  sys_route_requests: {
    title: "Requests",
    text: "Total HTTP requests handled by this endpoint group in the selected period.",
  },
  sys_route_errors: {
    title: "4xx / 5xx Errors",
    text: "Count of client errors (4xx) and server errors (5xx) returned by this endpoint group.",
  },
  sys_route_error_rate: {
    title: "Error Rate",
    text: "Percentage of requests in this endpoint group that returned an HTTP 4xx or 5xx status.",
  },
  sys_route_bytes_in: {
    title: "Data In",
    text: "Total request payload bytes received by this endpoint group.",
  },
  sys_route_bytes_out: {
    title: "Data Out",
    text: "Total response payload bytes transmitted by this endpoint group.",
  },
  sys_route_latency: {
    title: "Avg / Max Latency",
    text: "Mean and peak server-side handling time (ms) for requests in this endpoint group.",
  },
  sys_dlq_table: {
    title: "Dead-Letter Queue Events",
    text: "Privacy-safe metadata for quarantined records (error class, signal, topic/partition/offset, and byte size). Update status as you triage.",
  },
  sys_dlq_time: {
    title: "Occurred At",
    text: "Timestamp when the record was quarantined to the DLQ.",
  },
  sys_dlq_error: {
    title: "Error Type",
    text: "Exception or validation class explaining why the payload could not be ingested.",
  },
  sys_dlq_source: {
    title: "Source & Offset",
    text: "Originating OTLP signal or Redpanda topic, partition, and offset for the quarantined message.",
  },
  sys_dlq_bytes: {
    title: "Payload Size",
    text: "Size in bytes of the rejected payload (raw payload body is omitted for privacy).",
  },
  sys_dlq_status: {
    title: "Triage Status",
    text: "Current review state: Quarantined (new), Acknowledged (under investigation), or Resolved.",
  },
  sys_auth_table: {
    title: "Admin Login & Auth Activity",
    text: "Dashboard sign-ins, rejected attempts, and logouts with an approximate client network and browser family.",
  },
  sys_auth_time: {
    title: "Timestamp",
    text: "When the authentication event occurred.",
  },
  sys_auth_event: {
    title: "Event",
    text: "Authentication outcome: successful login, failed login, or explicit logout.",
  },
  sys_auth_actor: {
    title: "Actor",
    text: "Admin identity associated with the session.",
  },
  sys_auth_ip: {
    title: "Client network",
    text: "Metis shows approximate client networks, using IPv4 /24 or IPv6 /56.",
  },
  sys_auth_details: {
    title: "Auth Mode & Details",
    text: "Configured authentication mode, failure reason, and browser or client family when available.",
  },
  workspace_members: {
    title: "Workspace Members & Invitations",
    text: "Manage named team members and pending invitations for the active workspace. Roles control read-only (Viewer) vs administrative access.",
  },
  workspace_billing: {
    title: "Hosted Plan & Billing",
    text: "Manage your hosted Metis Cloud subscription and seat tier via Stripe. Self-hosted deployments do not use billing or plan limits.",
  },
} as const satisfies Record<string, TooltipEntry>;

export type TooltipKey = keyof typeof TOOLTIPS;

export function getTooltip(key: TooltipKey): TooltipEntry {
  return TOOLTIPS[key];
}
