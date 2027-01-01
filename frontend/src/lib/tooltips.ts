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
const TOOLTIPS = {
  exporter_chart: { title: "Exporter metric comparison", text: "Compares the selected instrument by provider and model using a consistent unit and aggregation. Separate source instruments may describe overlapping activity." },
  exporter_chart_metric: { title: "Exporter metric", text: "Switch instruments to compare compatible values. Histograms and gauges are shown as averages per sample, and counters as totals." },
  exporter_chart_results: { title: "Chart results", text: "Use Previous and Next to view every model or provider available for the selected instrument." },
  mcp_exporter_calls: { title: "Exporter MCP calls", text: "Counts reported by MCP telemetry exporters. Some activity may also appear as individual tool events, so the event and exporter counts are displayed independently." },
  provider_otlp_schema: { title: "Observed OTLP signals", text: "Retained diagnostic observations for this provider, including received and unmapped records. Counts describe observations and may include repeated reports of one instrument." },
  provider_otlp_instrument: { title: "Instrument or operation", text: "Recognized telemetry name or operation. Unrecognized names appear as Other to avoid storing untrusted content." },
  provider_otlp_signal: { title: "Signal type", text: "OTLP channel that carried this observation. Metric rows can include a temporality or point type." },
  provider_otlp_status: { title: "Capture status", text: "How the receiver classified the observation. Received trace operations are distinct from confirmed stored metric values." },
  provider_otlp_observations: { title: "Observations", text: "Retained diagnostic occurrences for this name and status. A batch can contain multiple measurements." },
  provider_otlp_last_seen: { title: "Last observed", text: "Most recent receiver observation time in the workspace time zone." },
  provider_exporter_metrics: { title: "Stored exporter metrics", text: "Distinct source instruments with measurements in the selected date range. Use the Insights pages to chart their reportable values." },
  workspace_model_pricing: {
    title: "Workspace model pricing",
    text: "Add billing terms for a specific provider and model in this workspace. Metered prices are estimates and provider-reported charges take precedence.",
  },
  pricing_observed: {
    title: "Observed unpriced models",
    text: "Models with requests missing pricing. The token coverage count helps identify which requests a metered price can estimate.",
  },
  pricing_provider: {
    title: "Provider",
    text: "The coding agent whose telemetry this rate applies to.",
  },
  pricing_model: {
    title: "Model ID or pattern",
    text: "Exact model ID (e.g. claude-sonnet-4-20250514) or wildcard LIKE pattern using % (e.g. claude-sonnet-4% or %sonnet-4). Exact rules always take priority over wildcard patterns.",
  },
  pricing_billing_mode: {
    title: "Billing mode",
    text: "Choose metered rates for token-billed access, or subscription for requests included in an existing plan.",
  },
  pricing_rate: {
    title: "Rate per million tokens",
    text: "Use the USD rate for this token type from the provider or your contract. For any token type billed at the ordinary input rate, enter that same rate.",
  },
  pricing_recalculate: {
    title: "Recalculate retained requests",
    text: "Apply current billing rules where all requests for a daily total are still retained. Provider-reported charges and historical costs are preserved.",
  },
  pricing_builtin_catalog: {
    title: "Built-in pricing catalog",
    text: "Read-only default USD rates per million tokens used when telemetry omits cost and no workspace rule or subscription matches. Workspace overrides always take precedence.",
  },
  pricing_catalog_provider: {
    title: "Catalog provider scope",
    text: "The specific coding agent this built-in rule applies to, or All providers when shared across agents.",
  },
  pricing_catalog_pattern: {
    title: "Catalog pattern",
    text: "Case-insensitive LIKE pattern matched against telemetry model IDs. Patterns with more literal characters take precedence.",
  },
  pricing_catalog_mode: {
    title: "Catalog billing mode",
    text: "Whether Metis estimates per-token USD spend from token counts or marks matching requests as subscription-included.",
  },
  pricing_catalog_input: {
    title: "Input rate",
    text: "Default USD rate per million uncached input tokens.",
  },
  pricing_catalog_output: {
    title: "Output rate",
    text: "Default USD rate per million output tokens.",
  },
  pricing_catalog_cache_read: {
    title: "Cache read rate",
    text: "Default USD rate per million cached input tokens read.",
  },
  pricing_catalog_cache_write: {
    title: "Cache write rate",
    text: "Default USD rate per million cache creation tokens written.",
  },
  pricing_catalog_override: {
    title: "Override catalog rate",
    text: "Pre-fill the workspace pricing form above with this catalog pattern and rates so you can customize it for your workspace.",
  },
  right_sizing_alternative: {
    title: "Alternative model",
    text: "An exact model ID for the same provider to compare short sessions against, priced via workspace rules or Metis's built-in catalog. Leave blank to use the default catalog alternative for frontier models.",
  },
  rel_timed_requests: {
    title: "Timed requests",
    text: "Number of individual API requests with a recorded duration in the selection.",
  },
  reliability_daily_activity: {
    title: "Daily API activity",
    text: "Requests and API errors are grouped by workspace calendar day. The error-rate line divides errors by requests plus errors and leaves days with no activity blank.",
  },
  reliability_daily_latency: {
    title: "Daily request latency",
    text: "P50 and P95 use recorded durations from individual API requests. The tooltip shows the timing sample count, and days without timings are left blank.",
  },
  exporter_timing_chart: {
    title: "Exporter timing",
    text: "Bars show finite P50 and P95 histogram bucket boundaries. Use the chart controls to see more models, or the detail table to see unbounded estimates.",
  },
  exporter_timing_instrument: {
    title: "Timing instrument",
    text: "Choose a provider and its exported metric. Each instrument measures a specific operation or stage.",
  },
  request_coverage_chart: {
    title: "Request telemetry coverage",
    text: "Each bar shows the share of a provider’s requests with the matching field. Known cost includes reported, estimated, or historical cost.",
  },
  mcp_recovery_chart: {
    title: "Same-tool follow-up outcomes",
    text: "Shows up to six tools with the most eligible failures. It counts the next recorded execution of the same tool in the same session within five minutes.",
  },
  retention_chart: {
    title: "Retention by first-use week",
    text: "The latest eight eligible first-use cohorts show the share that returned in week two or four. Follow-up periods still in progress are left out.",
  },
  cache_phase_chart: {
    title: "Cache reads by session phase",
    text: "Compares the share of input tokens read from cache on each session’s first observed request and its later requests, using measured prompt tokens.",
  },
  reasoning_chart: {
    title: "Reported reasoning share by model",
    text: "Shows the reasoning tokens reported as a share of all observed output tokens for up to eight provider and model pairs. Models without a usable reasoning breakdown are omitted.",
  },
  exporter_latency: {
    title: "Exporter latency histograms",
    text: "Aggregated timings reported by agents. Each metric can describe a different operation, so it is shown on its own and kept separate from per-request latency.",
  },
  coverage_table: {
    title: "Telemetry coverage and freshness",
    text: "Shows which retained request and tool records include each field. Exporter instruments are counted separately, and last seen follows the selected date range.",
  },
  provider_import_dataset: { title: "Report type", text: "Billing appears in Spend, provider adoption appears in Adoption, and PR and deployment outcomes appear in Productivity." },
  provider_import_file: { title: "Normalized JSON or CSV file", text: "Choose a JSON array or CSV file of up to 2,000 records or 1 MiB. Importing the same record updates its prior value." },
  provider_import_batches: { title: "Imported report batches", text: "Summary of imported records grouped by UTC day, source, provider, and team. Removing a batch deletes those stored rows and logs an audit entry." },
  provider_import_clear_all: { title: "Clear dataset imports", text: "Remove all imported records for the currently selected report type in this workspace." },
  imported_batch_day: { title: "Imported UTC day", text: "Reporting day (UTC) covered by the imported batch." },
  imported_batch_provider: { title: "Attributed provider", text: "Coding agent or provider attributed to this imported batch." },
  imported_batch_rows: { title: "Stored records", text: "Number of normalized rows stored for this day, source, and team." },
  imported_batch_actions: { title: "Batch actions", text: "Remove this imported batch from the workspace." },
  imported_billing: { title: "Imported billing and credits", text: "Totals from external reports in the selected date range. Sources, billing measures and units remain distinct from Metis request costs." },
  imported_adoption: { title: "Imported provider adoption", text: "Provider-reported daily adoption records. Daily active user counts may include the same people on multiple days." },
  imported_source: { title: "Report source", text: "Provider system or billing scope named in the import." },
  imported_team: { title: "Team attribution", text: "The existing team specified in the import, or workspace-wide when the source has no team attribution." },
  imported_measure: { title: "Imported measure", text: "The measure supplied by the provider, such as billed spend, consumed credits, or active users." },
  imported_value: { title: "Imported value", text: "Reported value in its original currency, units, or count." },
  imported_date: { title: "Imported reporting date", text: "Source date for adoption or latest covered source date for a billing total." },
  imported_days: { title: "Covered days", text: "Number of distinct days with a matching import in the selected period." },
  delivery_attribution: { title: "Delivery attribution", text: "Agent attribution supplied by the import. Unattributed includes outcomes whose agent involvement is unknown." },
  delivery_pr_count: { title: "Imported pull requests", text: "Number of reported pull requests opened during the selected date range." },
  delivery_pr_merge: { title: "Pull request merge rate", text: "Share of selected pull requests that merged among those with a recorded closed or merged outcome by the end of the period." },
  delivery_pr_review: { title: "First review time", text: "Median time from PR opening to the first recorded review within the report period." },
  delivery_pr_ci: { title: "First-pass CI", text: "Passed initial checks divided by selected pull requests with a known initial check outcome in the imported snapshot." },
  delivery_deploy_count: { title: "Production deployment count", text: "Number of imported production deployments in the selected period." },
  delivery_deploy_lead: { title: "Change lead time", text: "Median time from the associated commit to successful production deployment where both are known." },
  delivery_deploy_failure: { title: "Change failure rate", text: "Share of deployments marked failed among deployments with an imported failure outcome." },
  delivery_deploy_recovery: { title: "Failed deployment recovery time", text: "Median elapsed time from a failed deployment to a recorded recovery by the end of the report." },
  delivery_deploy_rework: { title: "Deployment rework rate", text: "Share of deployments marked as unplanned incident rework among those with a known rework classification." },
  retention_table: { title: "First-use retention", text: "Groups developers by their first recorded request for the selected providers. Rates count only developers whose entire return window has elapsed within the report." },
  retention_cohort: { title: "First-use cohort", text: "Start of the workspace week containing the developer’s earliest retained request in scope." },
  retention_week_two: { title: "Week-two return rate", text: "Share with any recorded activity seven to thirteen days after first use, among developers with a complete observation window." },
  retention_week_four: { title: "Week-four return rate", text: "Share with any recorded activity twenty-one to twenty-seven days after first use, among developers with a complete observation window." },
  adoption_provider_overlap: { title: "Multi-provider developers", text: "Developers with requests from two or more selected agents. Counts depend on a consistent developer identifier across providers." },
  adoption_reactivation: { title: "Reactivated developers", text: "Developers whose first request in the selected dates followed the prior recorded request by at least 28 days. Requires earlier retained activity." },
  coverage_usage: { title: "Token usage coverage", text: "Requests with positive token usage divided by recorded requests." },
  coverage_request_timing: { title: "Request timing coverage", text: "Requests with measured duration divided by recorded requests." },
  coverage_version: { title: "Client version coverage", text: "Requests with a known client version divided by recorded requests." },
  coverage_cost: { title: "Request cost coverage", text: "Requests with reported, estimated or historical cost. Subscription-included requests are listed below the fraction." },
  coverage_tool_outcome: { title: "Tool outcome coverage", text: "Tool events with an explicit success or failure divided by recorded tool events." },
  coverage_tool_timing: { title: "Tool timing coverage", text: "Tool events with measured duration divided by recorded tool events." },
  coverage_exporter_metrics: { title: "Exporter metrics", text: "Number of distinct instrument names with stored numeric measurements in this window." },
  coverage_last_seen: { title: "Last seen in selection", text: "Latest timestamp across request events, tool events, and stored exporter measurements during the selected period." },
  client_version_p95: { title: "Client version P95 latency", text: "95th-percentile duration for timed requests on this client version. The number in parentheses is the sample size." },
  hotspot_tool_recovery: {
    title: "Same-tool follow-up success",
    text: "Failures followed by a successful next call to the same tool, by the same developer and agent in the same session, within five minutes. The denominator requires a known session and a complete follow-up window.",
  },
  productivity_multi_model_sessions: {
    title: "Multi-model sessions",
    text: "Share of sessions with two or more distinct known model IDs. The denominator includes sessions with at least one known model.",
  },
  cache_net_savings: {
    title: "Net cache savings",
    text: "Read savings minus any extra cache-write cost relative to ordinary input. Requires rates for the observed cache activity and excludes separate storage charges.",
  },
  cache_session_phase: { title: "Cache by session phase", text: "Compares the first observed request in each developer and provider session with later requests in the date range. A session can begin before the selected range." },
  cache_phase_requests: { title: "Requests with token usage", text: "Session-linked requests with recorded prompt tokens in this phase." },
  exporter_tokens: {
    title: "Exporter token totals",
    text: "Token counts reported as aggregate metrics. These may overlap with request telemetry and are therefore shown separately from request token totals and spend.",
  },
  exporter_cost: {
    title: "Exporter cost and usage units",
    text: "Contains Codex turn estimates, OpenCode costs, or Copilot AI units when emitted. Some values overlap request spend, and AI units have no automatic currency conversion.",
  },
  exporter_mcp_latency: { title: "MCP protocol and connection timing", text: "Duration distributions for MCP client and server operations, discovery, and sessions. Client and server observations can describe the same operation." },
  exporter_reliability_activity: {
    title: "Exporter agent activity and retries",
    text: "Provider-reported retries and the number of model calls, tool calls, or turns in an agent run. Each metric is measured over its own population.",
  },
  exporter_productivity: {
    title: "Exporter productivity metrics",
    text: "Metrics from coding agents such as accepted changes, pull requests, sessions, and file operations. OpenCode counts successful Git commit commands without verifying repository history.",
  },
  exporter_mcp: {
    title: "Exporter tool and connection counts",
    text: "Aggregate tool calls and MCP connections reported by exporters. These signals can overlap with tool events and are shown separately from the per-tool totals.",
  },
  exporter_metric_cost: {
    title: "Exporter cost or AI units",
    text: "Monetary counters are shown in the workspace currency. Session histograms show average cost and sample count. Copilot AI units retain their own unit.",
  },
  exporter_metric_activity_value: {
    title: "Reported value",
    text: "Counters show totals over the selected dates. Histograms show the average per sample, in seconds for session duration.",
  },
  exporter_metric_activity_samples: {
    title: "Samples",
    text: "Number of observations in the histogram used to compute the average. Counters report totals without a sample count.",
  },
  exporter_metric_provider: {
    title: "Provider",
    text: "Coding agent identified from the exporter metadata.",
  },
  exporter_metric_model: {
    title: "Model",
    text: "Model associated with the aggregate metric, when the client identifies it.",
  },
  exporter_metric_source: {
    title: "Metric",
    text: "The label explains what is measured. The exporter’s instrument name appears below it, and overlapping instruments are shown individually.",
  },
  exporter_metric_tokens: {
    title: "Exporter token total",
    text: "Observed token volume from this metric in the report window. Histograms show the average and sample count. Token types and overlapping sources appear separately.",
  },
  exporter_metric_samples: {
    title: "Histogram samples",
    text: "Number of operations represented by the observed duration buckets.",
  },
  exporter_metric_p50: {
    title: "P50 upper bound",
    text: "Upper edge of the bucket containing the median. Unbounded means the median is above the highest finite bucket.",
  },
  exporter_metric_p95: {
    title: "P95 upper bound",
    text: "Upper edge of the bucket containing the 95th percentile. Unbounded means it is above the highest finite bucket.",
  },
  exporter_first_response_target: { title: "First response within one second", text: "Lower bound from histogram buckets ending at or before one second. Samples in a bucket that crosses one second are excluded from the lower bound." },
  productivity_tool_activity: {
    title: "Reported tool activity",
    text: "Count of tool events and of events with a successful outcome. These are indicators of agent activity, while lines changed, commits, and pull requests require separate signals.",
  },
  workspace_exporter_observations: {
    title: "Recent exporter signals",
    text: "Observation counts for supported metric names and other metrics grouped by provider and temporality.",
  },
  pricing_rule_actions: {
    title: "Pricing rule actions",
    text: "Edit or remove a workspace pricing rule. Recalculate retained requests to refresh historical totals.",
  },
  report_export_link: {
    title: "Export report data",
    text: "Opens Data Exports in Application Settings with the current report and filters prefilled.",
  },
  report_refresh: {
    title: "Refresh report data",
    text: "Fetch the latest data for this workspace and keep the current filters.",
  },
  copy_link: {
    title: "Copy shareable link",
    text: "Copies the canonical URL for this view and its active workspace and report filters to your clipboard.",
  },
  active_filter_chips: {
    title: "Active filters",
    text: "Shows currently applied provider, team, and custom date filters. Dismiss individual chips or clear all filters at once.",
  },
  overview_active_developers: {
    title: "Daily active developers",
    text: "Distinct developers with observed coding-agent activity on each workspace calendar day.",
  },
  overview_daily_requests: {
    title: "Daily API requests",
    text: "API requests reported by connected agents on each workspace calendar day, including subscription activity when the exporter reports requests.",
  },
  report_exports: {
    title: "Data exports",
    text: "Download CSV tables from selected reports in this workspace. The selected filters apply where the report supports them. Prompt Captures includes retained metadata only.",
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
  bulk_developer_license: {
    title: "Bulk license status",
    text: "Keep current license status, reclaim licenses by marking selected seats unlicensed, or mark selected seats licensed without changing team or cost.",
  },
  display_currency: {
    title: "Display currency",
    text: "Automatic uses AUD for Australian timezones and USD elsewhere, or choose USD, AUD, EUR, GBP, CAD, NZD, SGD, or JPY. Non-USD currencies use an indicative ECB reference rate for dashboard display; stored amounts and CSV exports remain in USD.",
  },
  adoption_interval: {
    title: "Adoption interval",
    text: "Group activity by day, week, or month in the workspace time zone. Each period counts distinct developers instead of adding daily totals.",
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
    text: "Effective monthly license cost per developer, automatically summed from configured provider subscriptions they use or overridden per seat.",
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
    text: "Estimated savings across the selected filters if each model reached the target. Every below-target model with additional metered reads needs a rate.",
  },
  cache_below_target: {
    title: "Developers below 50% cache hits",
    text: "Number of developers in the table whose cache reads account for less than half of their prompt tokens.",
  },
  cache_reuse_multiplier: {
    title: "Cache reuse",
    text: "For explicit caching, this is cache-read tokens per write token. For implicit caching, this is the share of prompt tokens served from cache.",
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
  // ── Global Header & Sidebar Controls ─────────────────────────────────────
  workspace_switcher: {
    title: "Workspace Mode",
    text: "Switch between your Live Workspace telemetry and an isolated 120-seat Acme Corp Demo dataset. Demo data never mixes with your real metrics.",
  },
  provider_filter: {
    title: "Provider Filter",
    text: "Choose one or more coding agent providers to compare or isolate their metrics, or pick All Providers to see combined activity. Green dots mark providers already sending telemetry.",
  },
  team_filter: {
    title: "Team Filter",
    text: "Select one or more engineering teams to scope reporting metrics based on your imported seat roster or ingest key defaults.",
  },
  date_range_filter: {
    title: "Date Range",
    text: "Report dates use the workspace time zone. Relative ranges include today, and custom ranges include both dates.",
  },
  theme_toggle: {
    title: "Appearance",
    text: "Choose System, Light, or Dark mode from the sidebar or your profile. Saved in your browser so your preference never affects other users in your workspace.",
  },

  // ── Home Overview ────────────────────────────────────────────────────────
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
    text: "Current standing: count of licensed developers with at least one recorded request in the past 7 days versus the past 30 days as of today (independent of historical custom date ranges).",
  },
  dormant_seats: {
    title: "Dormant Seats",
    text: "Current standing: licensed seats with zero recorded activity longer than your dormant threshold as of today. Strong candidates for license reclamation.",
  },
  reclaimable_spend: {
    title: "Reclaimable Spend",
    text: "Estimated monthly subscription spend tied to currently dormant licensed seats, summed from configured provider subscriptions or manual seat overrides.",
  },
  dormant_threshold: {
    title: "Dormant Threshold",
    text: "Number of consecutive inactive days before a seat is flagged as dormant.",
  },
  seat_status: {
    title: "Seat Status",
    text: "Current standing as of today: Active means the developer used a coding agent within the dormant threshold; Dormant means no activity in that window.",
  },
  seat_last_seen: {
    title: "Last Seen",
    text: "Most recent date telemetry was received for this developer across all time (scoped to the selected provider if filtered).",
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
  cache_ratio_scale: {
    title: "Full cache ratio scale",
    text: "Switch between the full 0–100% axis and a closer view of high cache hit ratios.",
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
    text: "Mean execution time in milliseconds. Only events with a recorded duration contribute.",
  },

  // ── User Detail ──────────────────────────────────────────────────────────
  user_sessions_active_time: {
    title: "Sessions & Active Time",
    text: "Distinct sessions and active hours. Where a provider reports no measured time, Metis estimates hours from nearby events within known sessions.",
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
    text: "Chronological metadata for individual API requests and tool calls. Prompt and tool payloads can be viewed in Prompt Captures when a workspace enables content capture.",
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
  changes_view_history: {
    title: "View Change History",
    text: "Open the workspace change log filtered to recorded updates for this item.",
  },
  changes_entity_filter: {
    title: "Filtered Target",
    text: "Showing audit log entries for a single developer seat or ingest API key. Clear the filter to view all workspace changes.",
  },

  // ── Insights, Forecasts & Calculated Metrics ─────────────────────────────
  insights_panel: {
    title: "Automated Insights",
    text: "Calculated forecasts, statistical anomalies, outliers, and opportunities derived from your telemetry. Each finding explains the result and may suggest a next step. The first three open findings are visible. You can show more, mark them done, or restore reviewed findings.",
  },
  spend_forecast_chart: {
    title: "Daily Spend & 7-Day Forecast",
    text: "Historical daily API spend (solid area) with a 7-day projected run-rate trend (dashed line), daily average reference, and flagged spend spikes and drops (amber/rose dots).",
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
    text: "Estimated value of converting this developer's uncached input to cache reads up to the target for each model, using that model's metered rate.",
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
    title: "Reported Commits & PRs",
    text: "Git commit and pull request counts sent by supported agents. Delivery report imports are shown separately.",
  },
  productivity_recorded_sessions: {
    title: "Recorded Sessions",
    text: "Distinct agent sessions with recorded API requests in the selected period.",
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
  team_cohort_distribution: {
    title: "Team Cohort Distribution",
    text: "Each bar shows the share of that team’s seats in each maturity cohort for the selected filters.",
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
    text: "Compares known costs for short sessions with the same token volumes at a configured alternative model rate or built-in catalog fallback. The estimate assumes all alternative prompt tokens are billable at its uncached input rate.",
  },
  latency_p95: {
    title: "Model P95 Latency",
    text: "95th-percentile response duration among requests with measured timing. The sample count shows coverage.",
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
    text: "Models used for single-model sessions with one or two requests in this date range. These are candidates for evaluation, with savings shown where a comparison rate is configured.",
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
    text: "Controls how timestamps are displayed and sets the calendar for date filters, charts, and exports.",
  },
  app_settings_timezone: {
    title: "Workspace time zone",
    text: "An IANA time zone such as Australia/Sydney. Metis uses it for displayed timestamps and calendar-day report boundaries.",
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
    title: "Reporting Defaults",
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
    title: "Fallback Monthly Seat Cost",
    text: "Baseline per-seat monthly fee in USD used when a workspace has not configured provider subscription pricing or a per-developer override.",
  },

  // ── User Profile ──────────────────────────────────────────────────────────
  profile_account: {
    title: "Account Details",
    text: "Your Metis account identity, sign-in provider, creation date, and most recent login timestamp.",
  },
  demo_workspace_visibility: { title: "Demo workspace", text: "Shows or hides the shared sample workspace for your account in this browser." },
  profile_workspaces: {
    title: "Workspace Memberships",
    text: "Workspaces your account belongs to and your assigned permission role in each workspace.",
  },
  profile_sessions: {
    title: "Active Sessions",
    text: "Shows your current session expiry and total active sessions across browsers. Signing out of all sessions revokes every active browser cookie.",
  },

  // ── Entity Drill-Downs (Tool, Model, Client Version) ──────────────────────
  detail_team: { title: "Team", text: "The workspace team associated with this developer or recorded with this activity." },
  detail_api_errors: { title: "API errors", text: "Number of failed API calls recorded during the selected period." },
  tool_detail_accept_rate: { title: "Accept rate", text: "Share of tool calls with a recorded approval or rejection that were approved." },
  tool_detail_success_rate: { title: "Success rate", text: "Share of tool calls with a reported execution outcome that succeeded." },
  tool_detail_failures: { title: "Tool failures", text: "Number of tool calls with a recorded failed execution. Select a nonzero count to see the matching events." },
  tool_detail_developers: { title: "Active developers", text: "Distinct developers who called this tool in the selected period." },
  tool_detail_duration: { title: "Average and P95 duration", text: "Mean tool execution time and the duration at or below which 95% of timed calls completed." },
  tool_event_rows: { title: "Tool event details", text: "Individual events behind the selected count, ordered newest first. Each row shows the metadata reported for that call." },
  tool_event_time: { title: "Event time", text: "Time reported by the agent for this tool event, displayed in the workspace time zone." },
  tool_event_developer: { title: "Developer", text: "Developer identifier attributed to this tool event." },
  tool_event_decision: { title: "Developer decision", text: "Whether the developer accepted or rejected the call when the agent reported a decision." },
  tool_event_outcome: { title: "Execution outcome", text: "Whether the agent reported the execution as successful or failed. A missing result appears as Not reported." },
  tool_event_duration: { title: "Execution duration", text: "Elapsed time reported by the agent for this individual call." },
  model_detail_request_errors: { title: "Requests and errors", text: "Model API requests, failed calls, and reported rate-limit or overload responses." },
  model_detail_cache_reasoning: { title: "Cache and reasoning", text: "Cache hits are a share of prompt tokens. Reasoning is a share of output tokens." },
  client_detail_duration: { title: "Average and P95 latency", text: "Mean request duration and the duration at or below which 95% of timed requests completed on this client version." },
  changes_when: { title: "Timestamp", text: "When the workspace change was recorded, shown in the display time zone." },
  changes_actor: { title: "Changed by", text: "The account or background process that performed the change." },
  changes_category: { title: "Category", text: "The area of workspace settings or data that changed." },
  changes_summary: { title: "What changed", text: "Describes the action and shows before and after values where available." },
  changes_target: { title: "Target", text: "Identifies the workspace record that was changed." },
  key_table: { title: "Ingest API keys", text: "View key status, assigned team, and OTLP usage. Only the key prefix is shown after creation." },
  key_first_used: { title: "First used", text: "Earliest recorded ingest request authenticated with this key." },
  key_last_used: { title: "Last used", text: "Most recent ingest request authenticated with this key, including its signal and response status where available." },
  key_actions: { title: "Key actions", text: "Edit the key name or default team, or revoke the key to stop further ingest." },
  tool_detail_daily_calls: {
    title: "Daily Tool Calls & Failures",
    text: "Daily execution volume (bars) alongside failed tool invocations (line) for this tool.",
  },
  tool_detail_accept_latency: {
    title: "Daily Accept Rate & Avg Latency",
    text: "Tracks developer acceptance percentage and average execution duration in milliseconds over time.",
  },
  tool_detail_by_user: {
    title: "Tool Usage by Developer",
    text: "Per-developer call volume, accept rate, failure count, and average latency for this tool. Click a row to open that developer's profile.",
  },
  tool_detail_by_provider: {
    title: "Tool Breakdown by Provider & Team",
    text: "Shows which coding agent providers and teams invoke this tool most frequently.",
  },
  model_detail_daily_spend: {
    title: "Daily Spend & Requests",
    text: "Daily estimated API spend alongside total API request volume for this model.",
  },
  model_detail_daily_latency: {
    title: "Daily Latency (P50 / P95) & Errors",
    text: "Tracks median (P50) and 95th-percentile (P95) response duration in milliseconds alongside daily API error counts.",
  },
  model_detail_token_mix: {
    title: "Daily Token Mix",
    text: "Stacked breakdown of cache reads, cache writes, uncached input, output, and reasoning/thinking tokens for this model.",
  },
  model_detail_by_user: {
    title: "Model Usage by Developer",
    text: "Per-developer request volume, spend, token totals, and reasoning tokens on this model. Click a row to open that developer's profile.",
  },
  model_detail_errors: {
    title: "API Errors by Category",
    text: "Breakdown of recorded API error types and providers for this model during the selected date window.",
  },
  client_detail_daily_usage: {
    title: "Daily Active Developers & Requests",
    text: "Daily request volume (bars) and distinct active developers (line) running this client version.",
  },
  client_detail_daily_reliability: {
    title: "Daily Latency & Error Rate",
    text: "Daily average response latency in milliseconds alongside API error rate percentage for this client version.",
  },
  client_detail_by_user: {
    title: "Developers on This Client Version",
    text: "Developers observed using this coding agent client version, their surface, request count, errors, and last-seen timestamp.",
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
    text: "Estimated monthly savings using a configured alternative model for comparable short sessions.",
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
    title: "Core Signals Seen",
    text: "Supported categories in the provider catalog with at least one matching record in this workspace. The receiver’s instrument inventory is shown separately.",
  },
  provider_catalog: { title: "OpenTelemetry Signals & Endpoints", text: "Core adapter capabilities and corresponding retained data in this workspace." },
  provider_catalog_signal: { title: "OTLP signal or metric", text: "Registered event, metric, or trace operation linked to this core capability." },
  provider_catalog_endpoint: { title: "Transport and endpoint", text: "How the client sends telemetry and the Metis receiver path it uses." },
  provider_catalog_category: { title: "Category", text: "The reporting capability associated with this signal." },
  provider_catalog_support: { title: "Provider support", text: "Whether the adapter receives the signal natively, collects it through hooks, or derives it in Metis." },
  provider_catalog_status: { title: "Capture status", text: "Shows whether matching data exists in the selected date range." },
  provider_catalog_views: { title: "Where in Metis", text: "For signals seen in this date range, open the matching report filtered to this provider." },
  provider_overview: { title: "Provider coverage", text: "Compares available adapters and their capture status in the selected workspace." },
  provider_overview_provider: { title: "Provider", text: "Open the provider’s setup and telemetry details." },
  provider_overview_enabled: { title: "Workspace status", text: "Shows whether this provider is selected in Agent Setup." },
  provider_reporting: { title: "Telemetry status", text: "Shows whether this agent has stored telemetry in the selected date range and whether it has reported before." },
  provider_last_retained: { title: "Last seen", text: "The most recent stored telemetry for this provider across retained history, even outside the selected date range." },
  provider_show_all: { title: "Supported agents", text: "Include available providers alongside agents selected in Agent Setup or reporting in the selected date range." },
  provider_signal_filter: { title: "Signal provider", text: "Choose the provider whose supported signals and endpoints you want to inspect." },
  provider_registered_metrics: { title: "Registered OTLP metrics", text: "Metric names the receiver recognizes. Each point still needs a supported data type, unit, and producer metadata." },
  provider_registered_instrument: { title: "Instrument", text: "The exact metric name accepted by the receiver." },
  provider_registered_source: { title: "Provider", text: "An instrument namespace can identify the provider. Shared names use resource metadata for attribution." },
  provider_request_surfaces: { title: "Request coverage by surface", text: "Shows which client surfaces supplied retained requests and how many of those requests included token usage or cache reuse." },
  provider_request_surface: { title: "Client surface", text: "The desktop app, CLI, IDE, or other client recorded on the request." },
  provider_request_tokens: { title: "With token usage", text: "Requests with a positive input, output, cache, or reasoning token count." },
  provider_request_cache: { title: "With cache reuse", text: "Requests that reported a positive count of input tokens read from cache." },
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
    text: "Telemetry events written to PostgreSQL by the ingest pipeline, alongside deduplicated retries, captures discarded under workspace privacy or retention settings, and average batch flush latency.",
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
    text: "Daily telemetry messages ingested into PostgreSQL, duplicate retries skipped, captures discarded under workspace policy, and payloads quarantined to the Dead-Letter Queue.",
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
  sys_storage_table_name: {
    title: "Table Name",
    text: "PostgreSQL relation name in the Metis schema.",
  },
  sys_storage_rows: {
    title: "Approximate Rows",
    text: "Estimated live tuple count reported by PostgreSQL table statistics.",
  },
  sys_storage_bytes: {
    title: "Disk Size",
    text: "Total on-disk footprint for this table including its heap, TOAST data, and indexes.",
  },
  sys_runtime_config: {
    title: "Runtime Configuration",
    text: "Active Metis server version, ingest backend, authentication mode, stream queue state, and retention configuration.",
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
    text: "Originating stage (Edge HTTP rejection on otlp.* or Stream worker quarantine on metis.*), signal, topic, partition, and offset.",
  },
  sys_stream_topics: {
    title: "Redpanda Stream Topics",
    text: "Domain-partitioned Kafka/Redpanda topics: usage (API/tool events), metrics (high-volume telemetry), content (opt-in captures), and dlq (quarantined metadata).",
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
  workspace_pending_invitations: {
    title: "Pending Invitations",
    text: "Unclaimed workspace invitation links. Revoke an invitation to invalidate its link before it is accepted.",
  },
  workspace_create: {
    title: "Create a workspace",
    text: "Creates a separate workspace that you own. Metis switches to it when creation succeeds.",
  },
  workspace_delete: {
    title: "Delete workspace",
    text: "Workspace owners can permanently delete an additional workspace and its data. The confirmation shows exactly which workspace will be removed.",
  },
  workspace_billing: {
    title: "Hosted Plan & Billing",
    text: "Manage your hosted Metis Cloud subscription and seat tier via Stripe. Self-hosted deployments do not use billing or plan limits.",
  },
  workspace_cancel_checkout: {
    title: "Cancel pending checkout",
    text: "Close the pending Stripe Checkout Session so you can choose a different plan or delete this workspace.",
  },
  workspace_seat_limit: {
    title: "Licensed Seats & Plan Limit",
    text: "Active licensed developer seats compared to the maximum seats allowed by your current hosted billing plan.",
  },
  privacy_mode: {
    title: "Telemetry Privacy Mode",
    text: "Metadata-only mode drops prompts, responses, and tool arguments before the broker. Content capture routes supported payloads to an isolated topic and database table.",
  },
  content_retention_days: {
    title: "Content Capture Retention",
    text: "Number of days (1–90) captured prompts, responses, and tool arguments are kept in PostgreSQL before automatic pruning.",
  },
  purge_content_captures: {
    title: "Purge Stored Captures",
    text: "Delete stored captures and stop captures already queued from appearing later. Usage and cost metrics are preserved.",
  },
  content_captures_table: {
    title: "Captured Content Payloads",
    text: "Recent prompt, response, and tool-argument payloads stored when content capture is enabled for this workspace.",
  },
  captures_total: {
    title: "Captured Payloads",
    text: "Total number of prompt, response, exchange, and tool-argument records matching the active date range and filters.",
  },
  captures_volume: {
    title: "Captured Volume",
    text: "Combined UTF-8 payload byte size across the loaded content capture entries.",
  },
  captures_retention: {
    title: "Content Retention",
    text: "Workspace retention period (1–90 days) after which stored content captures are automatically deleted.",
  },
  captures_filter_type: {
    title: "Filter by Capture Type",
    text: "Narrow captured payloads to user prompts, assistant responses, paired exchanges, or tool call arguments.",
  },
  captures_avg_prompt_chars: {
    title: "Average Prompt Length",
    text: "Mean character length of captured prompts alongside median and 95th-percentile prompt sizes.",
  },
  captures_retry_rate: {
    title: "Repeat / Retry Prompt Rate",
    text: "Share of analyzed prompts that match an earlier prompt in the same window verbatim or near-verbatim.",
  },
  captures_code_context: {
    title: "Code & Trace Context Share",
    text: "Share of captured prompts containing fenced code blocks, stack traces, or inline source definitions.",
  },
  captures_correlated_spend: {
    title: "Correlated Session Spend",
    text: "Known API spend and token consumption from API events matching the same session IDs as captured payloads.",
  },
  captures_daily_chart: {
    title: "Daily Captures & Prompt Length",
    text: "Daily captured payload volume paired with average prompt character length in the workspace time zone.",
  },
  captures_intent_chart: {
    title: "Prompt Intent Breakdown",
    text: "Automatic workflow classification of captured prompts (debugging, code generation, testing, refactoring, review, and Q&A).",
  },
  captures_length_efficiency_chart: {
    title: "Prompt Length vs. Session Efficiency",
    text: "Compares average correlated session tokens across prompt size buckets so oversized-context overhead is easy to spot.",
  },
  captures_top_sessions: {
    title: "Top Correlated Sessions",
    text: "Sessions with captured prompts linked to API usage metrics. Click a row to filter the payload inspector to that session.",
  },
  captures_top_users: {
    title: "Top Prompting Developers",
    text: "Developers ranked by captured payload volume alongside distinct sessions, prompt length, and correlated API spend.",
  },
  captures_search: {
    title: "Search Captured Payloads",
    text: "Filter captured records by prompt text, assistant response, tool name/arguments, model ID, developer, or session ID.",
  },
  captures_session_cost: {
    title: "Correlated Session Cost",
    text: "Total known API spend recorded in the same session ID and reporting window.",
  },
  captures_session_tokens: {
    title: "Correlated Session Tokens",
    text: "Combined input, output, cache read, and cache creation tokens recorded for the same session ID.",
  },
  captures_session_id: {
    title: "Session",
    text: "Coding session identifier linked to captured payloads and API telemetry. Select a session to filter the payload inspector.",
  },
  captures_row_count: {
    title: "Captured Payloads",
    text: "Count of prompt, response, exchange, and tool-argument records captured in the selected window.",
  },
  captures_user_team: {
    title: "Team",
    text: "Engineering team assigned to this developer in the workspace roster or via ingest key defaults.",
  },
  home_prompt_intelligence: {
    title: "Prompt Intelligence Summary",
    text: "High-level summary of opt-in captured prompts, leading developer workflow, and retry signals while content capture is enabled.",
  },
  user_prompt_profile: {
    title: "Developer Prompt & Capture Profile",
    text: "Prompt workflows, average length, retry signals, and recent opt-in captures recorded for this developer.",
  },
  setup_unified_sync: {
    title: "Workspace-Synced Installer",
    text: "Runs one script with one ingest key. It reads this workspace's selected agents and privacy mode from /v1/agent-config and configures your machine automatically.",
  },
  setup_unified_uninstall: {
    title: "Local Uninstall",
    text: "Removes only Metis's telemetry keys, TOML blocks, hooks, and shell env markers from local config files. Provider accounts are never modified, and no API key is required.",
  },
  workspace_provider_subscriptions: {
    title: "Provider Subscriptions",
    text: "Configure flat per-seat subscription plans once per provider (such as Google Pro, Claude Team, or OpenAI Codex) instead of entering fees per user.",
  },
  subscription_provider: {
    title: "Subscription provider",
    text: "The coding agent whose per-seat subscription plan this rule represents.",
  },
  subscription_plan_name: {
    title: "Plan label",
    text: "Optional plan name (such as Google Pro, Claude Team, or OpenAI Codex) shown on provider and developer seat breakdowns.",
  },
  subscription_seat_cost: {
    title: "Seat cost (USD)",
    text: "Price paid per developer seat in USD for the chosen billing cycle. Annual plans are divided by 12 for monthly seat spend calculations.",
  },
  subscription_billing_cycle: {
    title: "Billing cycle",
    text: "Choose monthly or annual billing for this provider's seat price.",
  },
  subscription_include_all_models: {
    title: "Include all models in subscription",
    text: "Mark all models used under this provider as included in the subscription unless overridden by an explicit per-model metered rule below.",
  },
  subscription_rule_actions: {
    title: "Subscription rule actions",
    text: "Edit or remove a provider subscription. Developer monthly seat fees update automatically from observed provider usage.",
  },
  seat_cost_mode: {
    title: "Seat fee pricing mode",
    text: "Automatic sums the monthly seat fees of configured provider subscriptions this developer uses. Choose custom override only for individual exceptions.",
  },
  total_monthly_seat_spend: {
    title: "Total monthly seat spend",
    text: "Combined monthly seat cost across all licensed developers in the current view based on configured provider subscriptions or overrides.",
  },
  table_rows_per_page: {
    title: "Rows Per Page",
    text: "Number of records displayed per page. Switch between 25, 50, or 100 rows and use Prev/Next to browse additional pages.",
  },
  usage_telemetry: {
    title: "Anonymous product telemetry",
    text: "Sends coarse instance adoption milestones and daily aggregate counts to help improve Metis. Never includes prompts, user IDs, emails, workspace names, API keys, or IPs.",
  },
  usage_telemetry_toggle: {
    title: "Share anonymous usage telemetry",
    text: "Enabled by default unless disabled via DO_NOT_TRACK=1, METIS_TELEMETRY_ENABLED=false, or this toggle. Environment variables lock this control when explicitly set.",
  },
  usage_telemetry_preview: {
    title: "Preview exact payload",
    text: "Inspect the live JSON payload generated by this Metis instance before or after opting out.",
  },
  usage_telemetry_instance_id: {
    title: "Anonymous instance ID",
    text: "Random UUIDv4 generated only when telemetry is enabled. Never derived from hostnames, domains, or workspace identifiers.",
  },
  // ── Collector Health & Setup Mode ────────────────────────────────────────
  collector_health_section: {
    title: "Collector Health",
    text: "Tracks local and gateway Metis collectors that buffer OTLP telemetry on encrypted disk when offline and report periodic heartbeats.",
  },
  collector_completeness: {
    title: "Ingestion Completeness",
    text: "Combines current delivery health with losses first reported during the selected period. The default loss window is 24 hours. This is not a guarantee that every source event arrived.",
  },
  collector_registered: {
    title: "Registered Collectors",
    text: "Total local and gateway collectors registered in this workspace, broken down by healthy, degraded, and offline heartbeat status.",
  },
  collector_pending_events: {
    title: "Pending Events",
    text: "Telemetry events currently queued on collector disks waiting for delivery to Metis, along with the age of the oldest buffered event.",
  },
  collector_dropped_events: {
    title: "Dropped Events",
    text: "New drops first reported by registered collectors during the selected period, or the last 24 hours without a filter. The original events may be older. Lifetime totals reflect current collector counters.",
  },
  collector_last_delivery: {
    title: "Last Delivery",
    text: "Most recent timestamp when any registered collector successfully delivered buffered telemetry to this workspace.",
  },
  collector_table: {
    title: "Registered Collectors",
    text: "Per-collector status, deployment mode, queued backlog, disk buffer utilization, dropped events, and recent heartbeat times.",
  },
  collector_col_host: {
    title: "Host / Developer",
    text: "Machine hostname, optional developer identifier, platform, and collector version reported by the agent collector.",
  },
  collector_col_mode: {
    title: "Deployment Mode",
    text: "Whether the collector runs locally on a developer machine or as a shared gateway forwarding telemetry for multiple clients.",
  },
  collector_col_status: {
    title: "Collector Status",
    text: "Current collector state reported on heartbeat, plus a Stale indicator when no heartbeat has arrived within the offline threshold.",
  },
  collector_col_pending: {
    title: "Pending Backlog",
    text: "Number of buffered events waiting on disk to be sent and the age of the oldest queued event.",
  },
  collector_col_buffer: {
    title: "Disk Buffer Utilization",
    text: "Percentage of the collector's maximum local disk buffer currently used. Levels at or above 80% are highlighted in amber.",
  },
  collector_col_dropped: {
    title: "Dropped & Rejected Events",
    text: "Events dropped locally when the disk buffer reached capacity or TTL, plus invalid payloads rejected by Metis.",
  },
  collector_col_last_delivery: {
    title: "Last Delivery",
    text: "Most recent time this collector successfully flushed buffered telemetry to the Metis server.",
  },
  collector_col_heartbeat: {
    title: "Last Heartbeat",
    text: "Most recent health heartbeat received from this collector.",
  },
  setup_collector_mode: {
    title: "Delivery Mode",
    text: "Direct sends OTLP straight to Metis. Local Collector adds an offline-capable 512 MB / 7-day encrypted disk buffer that runs independently of Docker.",
  },
  empty_state_clear_filters: {
    title: "Clear active filters",
    text: "Reset provider, team, and date filters to check whether records exist outside the current filter selection.",
  },
  empty_state_open_setup: {
    title: "Open Agent Setup",
    text: "Configure an AI coding agent or local collector to begin sending telemetry to this workspace.",
  },
  table_export_csv: {
    title: "Export table CSV",
    text: "Download the currently filtered and sorted table rows as a formula-safe CSV file.",
  },
  chart_export: {
    title: "Export chart",
    text: "Download this chart as a theme-matched PNG image or export its underlying series as CSV when available.",
  },
  spend_by_provider: {
    title: "Spend by Provider",
    text: "Breaks down known API spend, active developers, requests, and token volume by coding agent provider.",
  },
  spend_provider_developers: {
    title: "Active developers",
    text: "Distinct developers with recorded model activity for this coding agent provider in the selected period.",
  },
  cache_by_team: {
    title: "Cache Efficiency by Team",
    text: "Compares prompt cache hit ratio, cache read volume, estimated savings, and savings upside across engineering teams.",
  },
  cache_by_model: {
    title: "Cache Efficiency by Model",
    text: "Compares prompt cache hit ratio, cache read volume, estimated savings, and savings upside across models.",
  },
  cache_team_developers: {
    title: "Active developers",
    text: "Distinct developers with recorded prompt token usage in this team during the selected period.",
  },
  cache_model_developers: {
    title: "Active developers",
    text: "Distinct developers who sent prompts to this model during the selected period.",
  },
  reliability_status_errors: {
    title: "API Errors by HTTP Status",
    text: "Breaks down failed API calls by recorded HTTP status code (such as 400, 401/403, 429, and 5xx), or marks events without a status code as Unreported.",
  },
  reliability_status_code: {
    title: "HTTP Status Code",
    text: "HTTP status code recorded on the failed API event, or Unreported when the provider omitted a numeric status.",
  },
  reliability_status_category: {
    title: "Error Category",
    text: "Normalized HTTP error group distinguishing bad requests, auth failures, rate limits, server errors, and unreported statuses.",
  },
  reliability_status_share: {
    title: "Share of Errors",
    text: "Percentage of all recorded API errors in the selected window attributable to this HTTP status code.",
  },
  api_errors_by_status: {
    title: "API Errors by HTTP Status",
    text: "Groups failed API calls by recorded HTTP status code (400, 401/403, 429, 5xx) without storing prompt or response content.",
  },
  compare_previous_period: {
    title: "Compare previous period",
    text: "Overlays the immediately preceding date window of equal length as a dashed line aligned day-for-day against the current period.",
  },
} as const satisfies Record<string, TooltipEntry>;

export type TooltipKey = keyof typeof TOOLTIPS;

export function getTooltip(key: TooltipKey): TooltipEntry {
  return TOOLTIPS[key];
}
