import { formatMoney } from "./money.ts";

export type InsightSeverity = "positive" | "info" | "warning" | "critical";
type InsightKind =
  | "anomaly"
  | "forecast"
  | "opportunity"
  | "outlier"
  | "trend"
  | "benchmark";

export interface InsightCard {
  id: string;
  kind: InsightKind;
  severity: InsightSeverity;
  title: string;
  metric: string;
  detail: string;
  action?: string | null;
  action_target?: "seats" | "spend" | "cache" | "adoption" | "setup" | "captures";
}

interface SeatInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    stickiness_pct: number;
    nominal_seat_cost_usd: number;
    effective_seat_cost_usd: number;
    annual_reclaimable_usd: number;
    median_active_requests: number;
    tiers: {
      power: number;
      regular: number;
      light: number;
      dormant: number;
    };
    by_team_utilization: Array<{
      team_name: string;
      total: number;
      active: number;
      dormant: number;
      utilization_pct: number;
      reclaimable_monthly_usd: number;
    }>;
  };
  anomalies: Array<Record<string, unknown>>;
}

interface SpendInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    avg_daily_cost_usd: number;
    projected_30d_cost_usd: number;
    annualized_cost_usd: number;
    trend_pct: number | null;
    median_user_cost_usd: number;
    top_share_pct: number;
    outlier_user_count: number;
    anomaly_count: number;
  };
  forecast: Array<{
    day: string;
    projected_cost_usd: number;
    low_usd: number;
    high_usd: number;
  }>;
  anomalies: Array<{
    day: string;
    value: number;
    baseline: number;
    z_score: number;
    direction: string;
    delta_pct: number;
  }>;
}

interface CacheInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    reuse_multiplier: number;
    reuse_mode?: "explicit" | "implicit" | "none";
    target_hit_ratio_pct: number;
    avg_daily_hit_ratio_pct: number;
    potential_extra_savings_usd: number;
    potential_extra_savings_available?: boolean;
    low_cache_user_count: number;
    avg_savings_per_read_token: number;
    anomaly_count: number;
  };
  anomalies: Array<{
    day: string;
    value: number;
    baseline: number;
    z_score: number;
    direction: string;
    delta_pp: number;
  }>;
}

interface AdoptionInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    interval?: AdoptionInterval;
    projected_next_wau: number;
    projected_next_active_users?: number;
    wau_4w_change_pct: number | null;
    period_change_pct?: number | null;
    hours_per_active_user: number;
    avg_error_rate_pct: number;
    dominant_surface: { surface: string; share_pct: number } | null;
    anomaly_count: number;
  };
  anomalies: Array<{
    week_start: string;
    period_start?: string;
    error_rate_pct: number;
    baseline: number;
  }>;
}

export interface ReliabilityInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    error_rate_pct: number;
    rate_limit_share_pct: number;
    p95_ms: number;
    p95_p50_ratio: number | null;
    latency_anomaly_count: number;
    rate_limit_burst_count: number;
    outdated_client_users: number;
    version_fragmentation_providers: number;
  };
  anomalies: Array<{
    day: string;
    metric: string;
    value: number;
    baseline: number;
    z_score: number;
    delta_pct?: number;
  }>;
}

export interface McpInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    mcp_share_pct: number;
    unique_servers: number;
    failing_server_count: number;
    slow_server_count: number;
    overall_recovery_rate_pct: number | null;
    low_recovery_tool_count: number;
    high_failure_tool_count: number;
  };
}

export interface ProductivityInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    loc_trend_pct: number | null;
    pr_trend_pct: number | null;
    short_session_pct: number;
    multi_model_share_pct: number;
    tool_success_rate_pct: number | null;
    pr_merge_rate_pct: number | null;
    ci_pass_rate_pct: number | null;
    deploy_failure_rate_pct: number | null;
  };
}

interface SeatSummary {
  licensed_seats: number;
  active_7d: number;
  active_30d: number;
  dormant_seats: number;
  dormant_threshold_days: number;
  utilization_pct: number;
  reclaimable_monthly_usd: number;
  total_monthly_seat_spend_usd?: number;
}

type SeatCostSource = "provider_subscription" | "custom_override" | "workspace_default";

interface SeatProviderBreakdown {
  agent_type: string;
  plan_name: string;
  monthly_seat_cost_usd: number;
  billing_cycle: "monthly" | "annual";
}

export interface CostCoverage {
  reported: number;
  estimated: number;
  historical: number;
  subscription?: number;
  unavailable: number;
}

type CostSource = "reported" | "estimated" | "historical" | "subscription" | "unavailable";

export interface SeatRow {
  user_identifier: string;
  display_name: string;
  team_name: string;
  is_licensed: boolean;
  monthly_seat_cost: number;
  seat_cost_source?: SeatCostSource;
  custom_seat_cost_override?: boolean;
  provider_subscriptions?: SeatProviderBreakdown[];
  first_seen_at: string | null;
  last_seen_at: string | null;
  requests: number;
  sessions: number;
  cost_usd: number;
  cost_coverage?: CostCoverage;
  active_hours: number;
  total_tokens: number;
  status: "active" | "dormant";
}

export interface SeatsResponse {
  summary: SeatSummary;
  previous_summary?: {
    active_30d: number;
    utilization_pct: number;
  };
  seats: SeatRow[];
  insights?: SeatInsights;
}

export interface SpendSummary {
  total_cost_usd: number;
  cost_coverage?: CostCoverage;
  total_requests: number;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
}

export interface SpendDailyPoint {
  day: string;
  aligned_day?: string;
  cost_usd: number;
  cost_coverage?: CostCoverage;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
}

export interface SpendResponse {
  days?: number;
  summary: SpendSummary;
  previous_summary?: SpendSummary;
  daily: SpendDailyPoint[];
  previous_daily?: SpendDailyPoint[];
  by_provider?: Array<{
    agent_type: string;
    active_users: number;
    requests: number;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    total_tokens: number;
  }>;
  by_model: Array<{
    model: string;
    requests: number;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    total_tokens: number;
  }>;
  by_team: Array<{
    team_name: string;
    active_users: number;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    total_tokens: number;
  }>;
  top_users: Array<{
    user_identifier: string;
    display_name: string;
    team_name: string;
    requests: number;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
  }>;
  insights?: SpendInsights;
}

export interface CacheSummary {
  cache_hit_ratio_pct: number;
  estimated_savings_usd: number;
  net_cache_savings_usd?: number | null;
  priced_cache_reads?: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  uncached_input_tokens: number;
}

export interface CacheDailyPoint {
  day: string;
  aligned_day?: string;
  cache_hit_ratio_pct: number;
  cache_read_tokens: number;
}

export interface CacheResponse {
  days?: number;
  summary: CacheSummary;
  previous_summary?: Omit<CacheSummary, "cache_hit_ratio_pct"> & {
    cache_hit_ratio_pct: number | null;
  };
  session_phases?: { phase: "first" | "later"; requests: number; cache_reads: number; prompt_tokens: number }[];
  daily: CacheDailyPoint[];
  previous_daily?: CacheDailyPoint[];
  by_user: Array<{
    user_identifier: string;
    display_name: string;
    team_name: string;
    cache_hit_ratio_pct: number;
    estimated_savings_usd: number;
    cache_upside_usd: number | null;
    priced_cache_reads?: number;
    cache_read_tokens: number;
    cache_creation_tokens?: number;
    uncached_input_tokens?: number;
    total_prompt_tokens: number;
  }>;
  by_team?: Array<{
    team_name: string;
    active_users: number;
    cache_hit_ratio_pct: number;
    estimated_savings_usd: number;
    cache_upside_usd: number | null;
    priced_cache_reads?: number;
    cache_read_tokens: number;
    cache_creation_tokens?: number;
    uncached_input_tokens?: number;
    total_prompt_tokens: number;
  }>;
  by_model?: Array<{
    model: string;
    active_users: number;
    cache_hit_ratio_pct: number;
    estimated_savings_usd: number;
    cache_upside_usd: number | null;
    priced_cache_reads?: number;
    cache_read_tokens: number;
    cache_creation_tokens?: number;
    uncached_input_tokens?: number;
    total_prompt_tokens: number;
  }>;
  insights?: CacheInsights;
}

export type AdoptionInterval = "day" | "week" | "month";
export type ActiveTimeSource = "measured" | "estimated" | "mixed" | "unavailable";

interface AdoptionPeriod {
  period_start: string;
  active_users: number;
  is_complete: boolean;
  sessions: number;
  sessions_per_user: number;
  active_hours: number;
  active_time_source?: ActiveTimeSource;
  requests: number;
  errors: number;
  error_rate_pct: number;
}

export interface AdoptionWindowSummary {
  active_users: number;
  sessions: number;
  sessions_per_user: number;
  active_hours: number;
  active_time_source: ActiveTimeSource;
  requests: number;
  errors: number;
  error_rate_pct: number;
  total_tool_calls: number;
}

export interface AdoptionResponse {
  days?: number;
  total_tool_calls: number;
  summary?: AdoptionWindowSummary;
  previous_summary?: AdoptionWindowSummary;
  weekly?: Array<Omit<AdoptionPeriod, "period_start" | "active_users"> & { week_start: string; wau: number }>;
  periods?: AdoptionPeriod[];
  surfaces: Array<{
    surface: string;
    users: number;
    requests: number;
  }>;
  top_tools: Array<{
    tool_name: string;
    calls: number;
    accepted: number;
    rejected: number;
    accept_rate_pct: number | null;
    avg_duration_ms: number;
  }>;
  errors: Array<{
    error_type: string;
    count: number;
  }>;
  errors_by_status?: Array<{
    status_code: number | null;
    count: number;
  }>;
  insights?: AdoptionInsights;
}

export interface UserDetailResponse {
  profile: {
    user_identifier: string;
    display_name: string;
    team_name: string;
    is_licensed: boolean;
    monthly_seat_cost: number;
    seat_cost_source?: SeatCostSource;
    custom_seat_cost_override?: boolean;
    provider_subscriptions?: SeatProviderBreakdown[];
    first_seen_at: string | null;
    last_seen_at: string | null;
    status: "active" | "dormant";
  };
  days: number;
  summary: {
    total_cost_usd: number;
    cost_coverage?: CostCoverage;
    prev_cost_usd: number;
    cost_change_pct: number | null;
    total_requests: number;
    prev_requests: number;
    requests_change_pct: number | null;
    sessions: number;
    prev_sessions: number;
    sessions_change_pct: number | null;
    active_hours: number;
    prev_active_hours: number;
    active_hours_change_pct: number | null;
    active_time_source?: ActiveTimeSource;
    total_tokens: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
    cache_hit_ratio_pct: number;
    prev_cache_hit_ratio_pct: number | null;
    estimated_savings_usd: number;
    priced_cache_reads?: number;
    errors: number;
    error_rate_pct: number;
    avg_latency_ms: number;
    tool_calls: number;
  };
  daily: Array<{
    day: string;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    requests: number;
    sessions: number;
    active_hours: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
    cache_hit_ratio_pct: number;
    errors: number;
  }>;
  weekly: Array<{
    week_start: string;
    sessions: number;
    requests: number;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    active_hours: number;
    errors: number;
    error_rate_pct: number;
  }>;
  by_model: Array<{
    model: string;
    requests: number;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    total_tokens: number;
  }>;
  surfaces: Array<{
    surface: string;
    requests: number;
    cost_usd: number;
    cost_coverage?: CostCoverage;
  }>;
  top_tools: Array<{
    tool_name: string;
    calls: number;
    accepted: number;
    rejected: number;
    failed?: number;
    accept_rate_pct: number | null;
    avg_duration_ms: number;
  }>;
  errors: Array<{
    error_type: string;
    count: number;
  }>;
}

interface UserActivityEvent {
  kind: "api" | "tool";
  occurred_at: string;
  session_id: string;
  agent_type: string;
  client_surface: string | null;
  name: string;
  event_type: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  total_tokens: number;
  cache_hit_ratio_pct: number | null;
  cost_usd: number;
  cost_source: CostSource | null;
  duration_ms: number;
  status_code: number | null;
  error_type: string | null;
  decision: string | null;
  success: boolean | null;
}

export interface UserEventsResponse {
  total: number;
  limit: number;
  offset: number;
  events: UserActivityEvent[];
}

export interface IngestKeyStats {
  id: string;
  name: string;
  key_prefix: string;
  default_team: string | null;
  status: "active" | "unused" | "stale" | "expired" | "revoked";
  created_at: string;
  first_used_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  expires_at: string | null;
  request_count: number;
  error_count: number;
  error_rate_pct: number;
  events_ingested: number;
  bytes_ingested: number;
  avg_latency_ms: number;
  logs_requests: number;
  metrics_requests: number;
  traces_requests: number;
  last_status_code: number | null;
  last_signal: string | null;
  window_requests: number;
  window_errors: number;
  window_error_rate_pct: number;
  window_events: number;
  window_bytes: number;
  window_avg_latency_ms: number;
  window_max_latency_ms: number;
  active_days: number;
  avg_daily_requests: number;
  requests_24h: number;
  requests_7d: number;
  requests_30d: number;
}

export interface IngestKeysOverviewResponse {
  days: number;
  summary: {
    total_keys: number;
    active_keys: number;
    unused_keys: number;
    stale_keys: number;
    expired_keys: number;
    revoked_keys: number;
    total_requests: number;
    window_requests: number;
    window_errors: number;
    window_events: number;
    window_bytes: number;
    error_rate_pct: number;
    avg_latency_ms: number;
  };
  keys: IngestKeyStats[];
}

export interface IngestKeyDetailResponse {
  days: number;
  key: {
    id: string;
    name: string;
    key_prefix: string;
    default_team: string | null;
    status: IngestKeyStats["status"];
    created_at: string;
    first_used_at: string | null;
    last_used_at: string | null;
    revoked_at: string | null;
    expires_at: string | null;
    request_count: number;
    error_count: number;
    error_rate_pct: number;
    events_ingested: number;
    bytes_ingested: number;
    avg_latency_ms: number;
    logs_requests: number;
    metrics_requests: number;
    traces_requests: number;
    last_status_code: number | null;
    last_signal: string | null;
  };
  window_summary: {
    requests: number;
    errors: number;
    error_rate_pct: number;
    events_ingested: number;
    bytes_ingested: number;
    avg_latency_ms: number;
    max_latency_ms: number;
    active_days: number;
    avg_daily_requests: number;
    events_per_request: number;
    bytes_per_request: number;
  };
  signals: Array<{
    signal: "logs" | "metrics" | "traces";
    requests: number;
    share_pct: number;
  }>;
  daily: Array<{
    day: string;
    requests: number;
    errors: number;
    error_rate_pct: number;
    events_ingested: number;
    bytes_ingested: number;
    avg_latency_ms: number;
    max_latency_ms: number;
    logs_requests: number;
    metrics_requests: number;
    traces_requests: number;
  }>;
}

export type PrivacyMode = "privacy_first" | "full_capture";

export interface SetupResponse {
  org_name: string;
  public_url: string;
  enabled_agents: string[];
  onboarding_completed: boolean;
  privacy_mode: PrivacyMode;
  content_retention_days: number;
  observed_agents: string[];
  keys: IngestKeyStats[];
}

export interface ContentCaptureRow {
  id: number;
  occurred_at: string;
  session_id: string;
  user_identifier: string;
  display_name: string;
  team_name: string;
  agent_type: string;
  model: string;
  tool_name: string | null;
  capture_type: "prompt" | "response" | "tool_call" | "exchange";
  prompt_text: string | null;
  response_text: string | null;
  tool_arguments: string | null;
  content_bytes: number;
  intent: string;
  intent_label: string;
  prompt_chars: number;
  has_code_context: boolean;
  session_requests: number;
  session_tokens: number;
  session_cost_usd: number;
}

interface ContentCaptureSummary {
  total_captures: number;
  unique_sessions: number;
  unique_users: number;
  total_bytes: number;
  prompt_count: number;
  analyzed_prompt_count: number;
  avg_prompt_chars: number;
  median_prompt_chars: number;
  p95_prompt_chars: number;
  prompts_with_code_count: number;
  prompts_with_code_pct: number;
  duplicate_prompt_count: number;
  duplicate_prompt_rate_pct: number;
  sensitive_pattern_count: number;
  correlated_requests: number;
  correlated_tokens: number;
  correlated_cost_usd: number;
}

interface ContentCaptureDailyPoint {
  day: string;
  captures: number;
  unique_sessions: number;
  avg_prompt_chars: number;
  total_bytes: number;
}

interface ContentCaptureIntentRow {
  intent: string;
  label: string;
  captures: number;
  share_pct: number;
  avg_prompt_chars: number;
  sessions: number;
  avg_session_tokens: number;
  avg_session_cost_usd: number;
}

interface ContentCaptureLengthBucket {
  bucket: string;
  label: string;
  captures: number;
  share_pct: number;
  avg_prompt_chars: number;
  avg_session_tokens: number;
  avg_session_cost_usd: number;
}

export interface ContentCaptureSessionRow {
  session_id: string;
  user_identifier: string;
  display_name: string;
  team_name: string;
  agent_type: string;
  model: string;
  captures: number;
  avg_prompt_chars: number;
  total_bytes: number;
  api_requests: number;
  total_tokens: number;
  cost_usd: number;
  cost_per_capture: number;
  last_occurred_at: string;
}

export interface ContentCaptureUserRow {
  user_identifier: string;
  display_name: string;
  team_name: string;
  captures: number;
  unique_sessions: number;
  avg_prompt_chars: number;
  total_bytes: number;
  api_requests: number;
  total_tokens: number;
  cost_usd: number;
}

interface ContentCaptureModelRow {
  agent_type: string;
  model: string;
  captures: number;
  avg_prompt_chars: number;
  total_bytes: number;
}

interface ContentCaptureInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    dominant_intent: string | null;
    dominant_intent_share_pct: number;
    avg_prompt_chars: number;
    p95_prompt_chars: number;
    duplicate_prompt_rate_pct: number;
    prompts_with_code_pct: number;
    sensitive_pattern_count: number;
  };
}

export interface ContentCapturesResponse {
  privacy_mode: PrivacyMode;
  content_retention_days: number;
  total_count: number;
  limit?: number;
  offset?: number;
  summary: ContentCaptureSummary;
  by_type: Array<{
    capture_type: ContentCaptureRow["capture_type"];
    captures: number;
    total_bytes: number;
  }>;
  daily: ContentCaptureDailyPoint[];
  by_intent: ContentCaptureIntentRow[];
  by_length_bucket: ContentCaptureLengthBucket[];
  by_model: ContentCaptureModelRow[];
  top_sessions: ContentCaptureSessionRow[];
  top_users: ContentCaptureUserRow[];
  captures: ContentCaptureRow[];
  insights: ContentCaptureInsights;
}

type AuditCategory = "account" | "provider" | "api_key" | "budget" | "collector" | "system";

export interface AuditChangeEntry {
  id: string;
  occurred_at: string;
  actor: string;
  category: AuditCategory | string;
  action: string;
  entity_type: string;
  entity_id: string;
  summary: string;
  changes: Record<string, unknown>;
}

export interface ChangesResponse {
  days: number;
  total?: number;
  limit?: number;
  offset?: number;
  summary: {
    total_changes: number;
    by_category: Record<string, number>;
    unique_actors: number;
    latest_change_at: string | null;
  };
  actors: string[];
  changes: AuditChangeEntry[];
}

export type ProviderReportTab = "seats" | "spend" | "cache" | "adoption" | "productivity";

export interface ProviderSignal {
  signal_name: string;
  endpoint: string;
  additional_endpoints?: string[];
  signal_type: "log_event" | "metric" | "trace_span";
  category: string;
  support: "native" | "estimated" | "via_hooks" | "unsupported";
  capture_key: string;
  description: string;
  metis_views: Array<{ tab: ProviderReportTab; label: string }>;
  status: "capturing" | "not_seen" | "unsupported";
  observed_count: number;
  last_seen_at: string | null;
}

export interface ProviderDetailResponse {
  id: string;
  name: string;
  vendor: string;
  surfaces: string;
  transport: string;
  endpoints: string[];
  summary: string;
  capabilities: Record<string, string>;
  enabled: boolean;
  enabled_since: string | null;
  first_seen_at: string | null;
  last_seen_at: string | null;
  last_seen_in_range_at: string | null;
  stats: {
    active_seats: number;
    requests: number;
    errors: number;
    tool_calls: number;
    total_tokens: number;
    total_cost_usd: number;
    cost_coverage?: CostCoverage;
    models_seen: Array<{ model: string; requests: number }>;
    surfaces_seen: string[];
  };
  signals: ProviderSignal[];
  exporter: { points: number; instruments: number; last_seen_at: string | null };
  schema_observations: ProviderSchemaObservation[];
  request_surfaces: ProviderRequestSurface[];
}

export interface ProviderRequestSurface {
  client_surface: string;
  requests: number;
  with_tokens: number;
  with_cache: number;
  last_request_at: string | null;
}

export type ProviderOverviewEntry = Pick<ProviderDetailResponse,
  "id" | "name" | "enabled" | "transport" | "endpoints" | "signals" | "exporter" | "schema_observations" |
  "last_seen_at" | "last_seen_in_range_at">;

export type ProviderReportDates = Pick<AnalyticsFilters, "days" | "startDate" | "endDate">;

export interface ProviderMetricRegistration {
  name: string;
  provider: string;
}

export type CollectorStatus = "healthy" | "degraded" | "offline" | "paused" | "auth_error" | "recovering";
export type CollectorCompletenessStatus = "complete" | "backfilling" | "degraded" | "data_loss" | "direct_only";

export interface CollectorEntry {
  collector_id: string;
  hostname: string;
  developer_identifier: string | null;
  collector_version: string;
  os_platform: string;
  deployment_mode: "local" | "gateway";
  status: CollectorStatus;
  reported_status: CollectorStatus;
  effective_status: CollectorStatus;
  heartbeat_stale: boolean;
  pending_events: number;
  pending_bytes: number;
  max_buffer_bytes: number;
  buffer_utilization_pct: number;
  dropped_events: number;
  rejected_events: number;
  oldest_pending_event_at: string | null;
  oldest_pending_age_sec: number | null;
  last_successful_delivery_at: string | null;
  last_heartbeat_at: string;
  first_seen_at: string;
  key_prefix: string;
}

export interface CollectorHealthSummary {
  registered: number;
  reported_drops: number;
  healthy: number;
  degraded: number;
  offline: number;
  pending_events: number;
  pending_bytes: number;
  dropped_events: number;
  rejected_events: number;
  oldest_pending_event_at: string | null;
  oldest_pending_age_sec: number | null;
  last_successful_delivery_at: string | null;
  completeness_status: CollectorCompletenessStatus;
}

export interface CollectorHealthData {
  summary: CollectorHealthSummary;
  collectors: CollectorEntry[];
  offline_threshold_minutes: number;
}

export interface ProviderOverviewResponse {
  providers: ProviderOverviewEntry[];
  metrics: ProviderMetricRegistration[];
  unattributed_observations: ProviderSchemaObservation[];
  collector_health?: CollectorHealthData;
}
export interface ProviderSchemaObservation {
  signal: string;
  item_name: string;
  temporality: string;
  status: string;
  unit: string;
  point_kind: string;
  observations: number;
  last_seen_at: string;
}

export interface ProviderTestResult {
  provider_id: string;
  provider_name: string;
  mode: string;
  endpoint: string;
  scenario: string;
  passed: boolean;
  privacy_verified: boolean;
  canary_stripped_fields: string[];
  parsed_count: number;
  parsed_items: Array<Record<string, unknown>>;
}

export interface McpServerRow {
  server_name: string;
  calls: number;
  unique_users: number;
  accepted: number;
  rejected: number;
  accept_rate_pct: number | null;
  success_rate_pct: number | null;
  avg_duration_ms: number;
}

export interface TeamProductivityRow {
  team_name: string;
  loc_added: number;
  loc_removed: number;
  net_loc: number;
  commits: number;
  prs: number;
}

export interface ReasoningModelRow {
  model: string;
  agent_type: string;
  reasoning_tokens: number;
  output_tokens: number;
  reasoning_share_pct: number;
  requests: number;
}

export interface ClientVersionRow {
  agent_type: string;
  client_surface: string;
  client_version: string;
  active_users: number;
  requests: number;
  timed_requests?: number;
  p95_ms?: number | null;
  last_seen_at: string | null;
}

export interface LatencyReliabilityRow {
  model: string;
  agent_type: string;
  requests: number;
  timed_requests: number;
  errors: number;
  rate_limit_errors: number;
  error_rate_pct: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
}

export interface RightSizingCandidateRow {
  model: string;
  agent_type: string;
  total_sessions: number;
  short_sessions: number;
  priced_short_sessions: number;
  short_cost_usd: number;
  estimated_monthly_savings_usd: number | null;
  comparable_short_sessions: number;
  replacement_model: string | null;
}

export interface ExporterMetricRow {
  agent_type: string;
  model: string;
  metric_name: string;
  source_metric: string;
  total: number;
  samples: number;
  p50_upper_ms: number | null;
  p95_upper_ms: number | null;
  within_one_second?: number | null;
}

export interface ModelPricingRule {
  agent_type: string;
  model_pattern: string;
  billing_mode: "per_token" | "subscription";
  input_per_1m: number;
  output_per_1m: number;
  cache_read_per_1m: number;
  cache_write_per_1m: number;
  replacement_model: string | null;
}

export interface CatalogPricingRule {
  agent_type: string | null;
  model_pattern: string;
  billing_mode: "per_token" | "subscription";
  input_per_1m: number;
  output_per_1m: number;
  cache_read_per_1m: number;
  cache_write_per_1m: number;
  updated_at?: string;
}

export interface ProviderSubscriptionRule {
  agent_type: string;
  plan_name: string;
  seat_cost_usd: number;
  billing_cycle: "monthly" | "annual";
  monthly_seat_cost_usd: number;
  included_all_models: boolean;
  updated_at?: string;
  licensed_developers: number;
  observed_developers: number;
}

export interface ProviderSubscriptionInput {
  agent_type: string;
  plan_name: string;
  seat_cost_usd: number;
  billing_cycle: "monthly" | "annual";
  included_all_models: boolean;
}

export interface ModelPricingOverview {
  rules: ModelPricingRule[];
  catalog_rules: CatalogPricingRule[];
  provider_subscriptions: ProviderSubscriptionRule[];
  unpriced_models: { agent_type: string; model: string; requests: number; requests_with_usage: number }[];
  schema_observations: {
    agent_type: string; item_name: string; temporality: string; status: string; seen_count: number;
    unit?: string; point_kind?: string; last_seen_at?: string;
  }[];
}

export interface ToolHotspotRow {
  tool_name: string;
  calls: number;
  failure_count: number;
  failure_rate_pct: number | null;
  reject_count: number;
  reject_rate_pct: number | null;
  avg_duration_ms: number;
  p95_duration_ms: number;
  eligible_failures: number;
  followups: number;
  followed_by_success: number;
  median_recovery_seconds: number | null;
}

export interface TelemetryCoverageRow {
  agent_type: string;
  requests: number;
  with_usage: number;
  with_duration: number;
  with_version: number;
  with_cost: number;
  subscription_requests: number;
  tool_events: number;
  with_outcome: number;
  with_tool_duration: number;
  exporter_metrics: number;
  last_seen_at: string | null;
}

export interface AdoptionRetentionRow {
  cohort_week: string;
  new_developers: number;
  eligible_week_two: number;
  retained_week_two: number;
  eligible_week_four: number;
  retained_week_four: number;
}

export type ReportImportDataset = "billing" | "adoption" | "delivery";

export interface ReportImportFieldError {
  row: number | null;
  field: string | null;
  message: string;
}

export interface ReportImportBatchSummary {
  day: string;
  source: string;
  kind?: "pull_request" | "deployment" | null;
  agent_type: string;
  team_name: string;
  row_count: number;
  measures: string[];
  units: string[];
}

export interface ReportImportSummaryResponse {
  dataset: ReportImportDataset;
  total_rows: number;
  batches: ReportImportBatchSummary[];
}

export interface ImportedProviderRow {
  source: string;
  agent_type: string;
  team_name: string;
  measure: string;
  unit: string;
  day: string | null;
  amount: number;
  covered_days: number;
  latest_day: string;
}

export interface DeliveryOutcomeRow {
  agent_type: string;
  pull_requests: number;
  settled: number;
  merged: number;
  median_review_seconds: number | null;
  ci_known: number;
  ci_passed: number;
  deployments: number;
  failure_known: number;
  failed: number;
  rework_known: number;
  rework: number;
  median_lead_seconds: number | null;
  median_recovery_seconds: number | null;
}

interface DeepInsightsResponse {
  days: number;
  exporter_tokens?: ExporterMetricRow[];
  exporter_latency?: ExporterMetricRow[];
  exporter_cost?: ExporterMetricRow[];
  exporter_reliability_activity?: ExporterMetricRow[];
  exporter_productivity?: ExporterMetricRow[];
  exporter_mcp?: ExporterMetricRow[];
  exporter_mcp_latency?: ExporterMetricRow[];
  telemetry_coverage?: TelemetryCoverageRow[];
  adoption_retention?: AdoptionRetentionRow[];
  adoption_mix?: { active_developers?: number; multi_provider_developers?: number; returning_developers?: number };
  imported_billing?: ImportedProviderRow[];
  imported_adoption?: ImportedProviderRow[];
  delivery_outcomes?: DeliveryOutcomeRow[];
  productivity: {
    summary: {
      loc_added: number;
      loc_removed: number;
      net_loc: number;
      commits: number;
      prs: number;
      loc_per_commit: number;
      tool_events: number;
      successful_tools: number;
    };
    previous_summary?: {
      loc_added: number;
      loc_removed: number;
      net_loc: number;
      commits: number;
      prs: number;
      loc_per_commit: number;
      tool_events: number;
      successful_tools: number;
    };
    daily: Array<{
      day: string;
      loc_added: number;
      loc_removed: number;
      commits: number;
      prs: number;
    }>;
    by_team: TeamProductivityRow[];
    tool_activity: { day: string; tool_events: number; successful_tools: number }[];
  };
  mcp: {
    summary: {
      total_mcp_calls: number;
      total_tool_calls: number;
      mcp_share_pct: number;
      unique_servers: number;
    };
    servers: McpServerRow[];
  };
  session_depth: {
    summary: {
      total_sessions: number;
      model_observed_sessions?: number;
      multi_model_sessions?: number;
      avg_turns: number;
      median_turns: number;
      p90_turns: number;
      avg_cost_usd: number;
      priced_sessions: number;
      avg_tokens: number;
      avg_duration_min: number;
    };
    previous_summary?: {
      total_sessions: number;
      model_observed_sessions?: number;
      multi_model_sessions?: number;
      avg_turns: number;
      median_turns: number;
      p90_turns: number;
      avg_cost_usd: number;
      priced_sessions: number;
      avg_tokens: number;
      avg_duration_min: number;
    };
    buckets: Array<{
      bucket: string;
      sessions: number;
      avg_cost_usd: number | null;
      priced_sessions?: number;
    }>;
  };
  heatmap: {
    timezone?: string;
    cells: Array<{
      dow: number;
      hour: number;
      requests: number;
      active_users: number;
    }>;
    peak_dow: number | null;
    peak_hour: number | null;
    peak_requests: number;
  };
  cohorts: {
    total_seats: number;
    summary: Array<{
      tier: string;
      label: string;
      users: number;
      pct: number;
      total_requests: number;
      total_cost_usd: number;
    }>;
    by_team: Array<{
      team_name: string;
      power: number;
      regular: number;
      casual: number;
      dormant: number;
      total: number;
    }>;
  };
  reasoning: {
    summary: {
      total_reasoning_tokens: number;
      total_output_tokens: number;
      reasoning_share_pct: number;
      requests_with_reasoning: number;
    };
    by_model: ReasoningModelRow[];
  };
  client_versions: ClientVersionRow[];
  latency_reliability: {
    summary: {
      total_requests: number;
      timed_requests: number;
      total_errors: number;
      rate_limit_errors: number;
      error_rate_pct: number;
      p50_ms: number;
      p95_ms: number;
      p99_ms: number;
    };
    previous_summary?: {
      total_requests: number;
      timed_requests: number;
      total_errors: number;
      rate_limit_errors: number;
      error_rate_pct: number;
      p50_ms: number;
      p95_ms: number;
      p99_ms: number;
    };
    by_model: LatencyReliabilityRow[];
    daily: Array<{
      day: string;
      requests: number;
      errors: number;
      timed_requests: number;
      rate_limit_errors: number;
      p50_ms: number | null;
      p95_ms: number | null;
    }>;
    errors_by_status?: Array<{
      status_code: number | null;
      count: number;
    }>;
  };
  right_sizing: {
    summary: {
      frontier_total_sessions: number;
      frontier_short_sessions: number;
      priced_short_sessions: number;
      comparable_short_sessions: number;
      short_session_pct: number;
      frontier_short_cost_usd: number;
      estimated_monthly_savings_usd: number | null;
    };
    candidates: RightSizingCandidateRow[];
  };
  tool_hotspots: ToolHotspotRow[];
  productivity_insights?: ProductivityInsights;
  mcp_insights?: McpInsights;
  reliability_insights?: ReliabilityInsights;
}

export interface DeepInsightSections {
  spend: Pick<DeepInsightsResponse, "reasoning" | "right_sizing" | "exporter_tokens" | "exporter_cost" | "imported_billing">;
  adoption: Pick<DeepInsightsResponse, "heatmap" | "cohorts" | "adoption_retention" | "adoption_mix" | "imported_adoption">;
  productivity: Pick<DeepInsightsResponse, "productivity" | "session_depth" | "exporter_productivity" | "delivery_outcomes" | "productivity_insights"> & { days?: number };
  mcp: Pick<DeepInsightsResponse, "mcp" | "tool_hotspots" | "exporter_mcp" | "exporter_mcp_latency" | "mcp_insights">;
  reliability_overview: Pick<DeepInsightsResponse, "latency_reliability" | "client_versions" | "telemetry_coverage" | "reliability_insights"> & { days?: number };
  reliability_exporter: Pick<DeepInsightsResponse, "exporter_latency" | "exporter_reliability_activity">;
}

export type ReportSection = string;

interface ReportExportCatalog {
  reports: Array<{
    id: ReportSection;
    label: string;
    requires_developer: boolean;
    description: string | null;
  }>;
}

export interface ReportExportRequest {
  sections: ReportSection[];
  days: number;
  start_date?: string;
  end_date?: string;
  team?: string;
  agent?: string;
  adoption_interval?: AdoptionInterval;
  developer_id?: string;
}

export interface AnalyticsFilters {
  days: number;
  team: string;
  agent: string;
  startDate?: string;
  endDate?: string;
}

export type WorkspaceMode = "live" | "demo";
export type DashboardRole = "admin" | "viewer";

interface DashboardSession {
  authenticated: boolean;
  role: DashboardRole | null;
}

export class ApiError extends Error {
  readonly status: number;
  readonly errors?: ReportImportFieldError[];

  constructor(status: number, message: string, errors?: ReportImportFieldError[]) {
    super(message);
    this.status = status;
    this.errors = errors;
  }
}

let currentWorkspace: WorkspaceMode = "live";
let currentWorkspaceSlug: string | null = null;
let sessionGeneration = 0;
const sessionEvents = new EventTarget();

export function onSessionExpired(listener: () => void): () => void {
  sessionEvents.addEventListener("expired", listener);
  return () => sessionEvents.removeEventListener("expired", listener);
}

export function setApiWorkspace(ws: WorkspaceMode): void {
  currentWorkspace = ws;
}

export function setApiWorkspaceSlug(slug: string | null): void {
  currentWorkspaceSlug = slug;
}

export function getApiWorkspaceSlug(): string | null {
  return currentWorkspaceSlug;
}

export function getApiWorkspace(): WorkspaceMode {
  return currentWorkspace;
}

async function fetchResponse(url: string, init?: RequestInit, workspace?: string): Promise<Response> {
  const requestSession = sessionGeneration;
  const headers = new Headers(init?.headers);
  headers.set(
    "X-Metis-Workspace",
    workspace ?? (currentWorkspace === "demo" ? "demo" : currentWorkspaceSlug || "live")
  );
  if (init?.method && !["GET", "HEAD", "OPTIONS"].includes(init.method.toUpperCase())) {
    headers.set("X-Metis-CSRF", "1");
  }
  const res = await fetch(url, { ...init, credentials: "same-origin", cache: "no-store", headers });
  init?.signal?.throwIfAborted();
  if (!res.ok) {
    if (res.status === 401 && requestSession === sessionGeneration && !url.startsWith("/api/v1/auth/")) {
      ++sessionGeneration;
      sessionEvents.dispatchEvent(new Event("expired"));
    }
    let message = `Request failed (HTTP ${res.status}).`;
    let errors: ReportImportFieldError[] | undefined;
    if (res.status < 500 && res.headers.get("content-type")?.includes("application/json")) {
      const body: unknown = await res.json().catch(() => null);
      if (body && typeof body === "object") {
        if ("detail" in body && typeof body.detail === "string") {
          message = body.detail;
        }
        if ("errors" in body && Array.isArray(body.errors)) {
          errors = body.errors.filter(
            (item): item is ReportImportFieldError =>
              Boolean(item) &&
              typeof item === "object" &&
              ("row" in item ? item.row === null || typeof item.row === "number" : false) &&
              ("field" in item ? item.field === null || typeof item.field === "string" : false) &&
              "message" in item &&
              typeof item.message === "string"
          );
        }
      }
    }
    throw new ApiError(res.status, message, errors);
  }
  if (url === "/api/v1/auth/login" || url === "/api/v1/auth/logout") ++sessionGeneration;
  return res;
}

async function fetchJson<T>(url: string, init?: RequestInit, workspace?: string): Promise<T> {
  return (await fetchResponse(url, init, workspace)).json() as Promise<T>;
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export const api = {
  authStatus: () =>
    fetchJson<AuthStatusResponse>("/api/v1/auth/status"),
  workspaces: () =>
    fetchJson<{ workspaces: WorkspaceSummary[] }>("/api/v1/workspaces"),
  createWorkspace: (name: string, slug?: string) =>
    fetchJson<WorkspaceSummary>("/api/v1/workspaces", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, ...(slug ? { slug } : {}) }),
    }),
  deleteWorkspace: (workspaceId: string) =>
    fetchJson<{ deleted: boolean; id: string; slug: string }>(
      `/api/v1/workspaces/${encodeURIComponent(workspaceId)}`,
      { method: "DELETE" }
    ),
  workspaceMembers: () =>
    fetchJson<{ members: WorkspaceMember[]; invitations: WorkspaceInvitation[] }>(
      "/api/v1/workspaces/members"
    ),
  inviteWorkspaceMember: (email: string, role: "admin" | "viewer") =>
    fetchJson<WorkspaceInvitation & { invite_token: string; invite_url: string }>(
      "/api/v1/workspaces/invitations",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, role }),
      }
    ),
  acceptWorkspaceInvitation: (token: string) =>
    fetchJson<{ accepted: boolean; workspace: Omit<WorkspaceSummary, "created_at"> }>(
      "/api/v1/workspaces/invitations/accept",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      }
    ),
  revokeWorkspaceInvitation: (invitationId: string) =>
    fetchJson<{ revoked: boolean; id: string }>(
      `/api/v1/workspaces/invitations/${encodeURIComponent(invitationId)}`,
      { method: "DELETE" }
    ),
  updateWorkspaceMember: (userId: string, role: "owner" | "admin" | "viewer") =>
    fetchJson<{ user_id: string; role: string }>(
      `/api/v1/workspaces/members/${encodeURIComponent(userId)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role }),
      }
    ),
  removeWorkspaceMember: (userId: string) =>
    fetchJson<{ removed: boolean; user_id: string }>(
      `/api/v1/workspaces/members/${encodeURIComponent(userId)}`,
      { method: "DELETE" }
    ),
  billingStatus: (workspace: string) => fetchJson<BillingStatusResponse>("/api/v1/billing/status", undefined, workspace),
  cancelCheckout: (workspace: string, attempt: string) =>
    fetchJson<{ canceled: boolean }>(`/api/v1/billing/checkout${buildQuery({ attempt })}`, { method: "DELETE" }, workspace),
  createCheckout: (plan: "pro" | "team") =>
    fetchJson<{ checkout_url: string }>("/api/v1/billing/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan }),
    }),
  createBillingPortal: () =>
    fetchJson<{ portal_url: string }>("/api/v1/billing/portal", { method: "POST" }),
  login: (password: string) =>
    fetchJson<DashboardSession>("/api/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    }),
  logout: () => fetchJson<{ authenticated: boolean }>("/api/v1/auth/logout", { method: "POST" }),
  logoutAll: () =>
    fetchJson<{ authenticated: boolean; revoked_sessions: number }>("/api/v1/auth/logout-all", {
      method: "POST",
    }),
  myProfile: () => fetchJson<UserProfileResponse>("/api/v1/auth/me"),
  updateMyProfile: (displayName: string) =>
    fetchJson<UserProfileResponse>("/api/v1/auth/me", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: displayName }),
    }),
  teams: () => fetchJson<{ teams: string[] }>("/api/v1/teams"),
  seats: (
    days: number,
    dormantDays: number,
    team: string,
    agent?: string,
    startDate?: string,
    endDate?: string,
    signal?: AbortSignal
  ) =>
    fetchJson<SeatsResponse>(
      `/api/v1/seats${buildQuery({
        days,
        dormant_days: dormantDays,
        team,
        agent,
        start_date: startDate,
        end_date: endDate,
      })}`,
      { signal }
    ),
  bulkUpdateDevelopers: (payload: {
    identifiers: string[];
    team_name?: string;
    monthly_seat_cost?: number;
    use_provider_pricing?: boolean;
    is_licensed?: boolean;
  }) =>
    fetchJson<{ updated: number; selected: number }>("/api/v1/seats/bulk", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  importSeats: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetchJson<{ imported: number }>("/api/v1/seats/import", {
      method: "POST",
      body: fd,
    });
  },
  spend: (
    days: number,
    team: string,
    agent?: string,
    startDate?: string,
    endDate?: string,
    signal?: AbortSignal
  ) =>
    fetchJson<SpendResponse>(
      `/api/v1/spend${buildQuery({ days, team, agent, start_date: startDate, end_date: endDate })}`,
      { signal }
    ),
  cache: (
    days: number,
    team: string,
    agent?: string,
    startDate?: string,
    endDate?: string,
    signal?: AbortSignal
  ) =>
    fetchJson<CacheResponse>(
      `/api/v1/cache${buildQuery({ days, team, agent, start_date: startDate, end_date: endDate })}`,
      { signal }
    ),
  adoption: (days: number, team: string, agent: string, startDate?: string, endDate?: string, interval: AdoptionInterval = "week", signal?: AbortSignal) =>
    fetchJson<AdoptionResponse>(
      `/api/v1/adoption${buildQuery({ days, team, agent, start_date: startDate, end_date: endDate, interval })}`,
      { signal }
    ),
  userDetail: (
    userIdentifier: string,
    days: number,
    agent?: string,
    startDate?: string,
    endDate?: string,
    dormantDays?: number,
    signal?: AbortSignal
  ) =>
    fetchJson<UserDetailResponse>(
      `/api/v1/users/${encodeURIComponent(userIdentifier)}${buildQuery({
        days,
        agent,
        start_date: startDate,
        end_date: endDate,
        dormant_days: dormantDays,
      })}`,
      { signal }
    ),
  toolDetail: (
    toolName: string,
    days: number,
    team?: string,
    agent?: string,
    startDate?: string,
    endDate?: string,
    signal?: AbortSignal
  ) =>
    fetchJson<ToolDetailResponse>(
      `/api/v1/tools/${encodeURIComponent(toolName)}${buildQuery({
        days,
        team,
        agent,
        start_date: startDate,
        end_date: endDate,
      })}`,
      { signal }
    ),
  toolEvents: (filters: ToolEventSelection, signal?: AbortSignal) =>
    fetchJson<ToolEventPage>(`/api/v1/tool-events${buildQuery({ ...filters })}`, { signal }),
  modelDetail: (
    modelName: string,
    days: number,
    team?: string,
    agent?: string,
    startDate?: string,
    endDate?: string,
    signal?: AbortSignal
  ) =>
    fetchJson<ModelDetailResponse>(
      `/api/v1/models/${encodeURIComponent(modelName)}${buildQuery({
        days,
        team,
        agent,
        start_date: startDate,
        end_date: endDate,
      })}`,
      { signal }
    ),
  clientVersionDetail: (
    agentType: string,
    clientVersion: string,
    days: number,
    team?: string,
    startDate?: string,
    endDate?: string,
    signal?: AbortSignal
  ) =>
    fetchJson<ClientVersionDetailResponse>(
      `/api/v1/clients/${encodeURIComponent(agentType)}/${encodeURIComponent(clientVersion)}${buildQuery({
        days,
        team,
        start_date: startDate,
        end_date: endDate,
      })}`,
      { signal }
    ),
  userEvents: (
    userIdentifier: string,
    params: {
      days: number;
      agent?: string;
      start_date?: string;
      end_date?: string;
      kind?: "all" | "api" | "tool";
      search?: string;
      sort_by?: "occurred_at" | "duration_ms" | "cost_usd" | "tokens" | "cache_hit_ratio_pct" | "name";
      sort_dir?: "asc" | "desc";
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal
  ) =>
    fetchJson<UserEventsResponse>(
      `/api/v1/users/${encodeURIComponent(userIdentifier)}/events${buildQuery(params)}`,
      { signal }
    ),
  updateUserProfile: (
    userIdentifier: string,
    payload: {
      display_name?: string | null;
      team_name?: string;
      monthly_seat_cost?: number;
      use_provider_pricing?: boolean;
      is_licensed?: boolean;
    }
  ) =>
    fetchJson<{ profile: UserDetailResponse["profile"] }>(
      `/api/v1/users/${encodeURIComponent(userIdentifier)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),
  setup: (signal?: AbortSignal) => fetchJson<SetupResponse>("/api/v1/setup", { signal }),
  modelPricing: (signal?: AbortSignal) => fetchJson<ModelPricingOverview>("/api/v1/pricing", { signal }),
  importProviderReport: (dataset: ReportImportDataset, file: File) => {
    const isCsv = file.name.toLowerCase().endsWith(".csv") || file.type === "text/csv";
    return fetchJson<{ processed: number; changed: number }>(`/api/v1/report-import/${dataset}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": isCsv ? "text/csv" : "application/json" },
    });
  },
  reportImportSummary: (dataset: ReportImportDataset, signal?: AbortSignal) =>
    fetchJson<ReportImportSummaryResponse>(`/api/v1/report-import/${dataset}`, { signal }),
  deleteReportImport: (
    dataset: ReportImportDataset,
    params?: { day?: string; source?: string; kind?: string; agent_type?: string; team_name?: string }
  ) => {
    const sp = new URLSearchParams();
    if (params) {
      for (const [k, v] of Object.entries(params)) {
        if (v !== undefined) sp.set(k, v);
      }
    }
    const qs = sp.toString();
    return fetchJson<{ deleted: number }>(
      `/api/v1/report-import/${dataset}${qs ? `?${qs}` : ""}`,
      { method: "DELETE" }
    );
  },
  saveModelPricing: (rule: ModelPricingRule) => fetchJson<ModelPricingRule>("/api/v1/pricing", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(rule),
  }),
  deleteModelPricing: (agent: string, model: string) => fetchJson<{ deleted: boolean }>(
    `/api/v1/pricing/${encodeURIComponent(model)}${buildQuery({ agent_type: agent })}`, { method: "DELETE" },
  ),
  saveProviderSubscription: (rule: ProviderSubscriptionInput) =>
    fetchJson<ProviderSubscriptionRule>("/api/v1/pricing/subscriptions", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(rule),
    }),
  deleteProviderSubscription: (agentType: string) =>
    fetchJson<{ deleted: boolean; agent_type: string }>(
      `/api/v1/pricing/subscriptions/${encodeURIComponent(agentType)}`,
      { method: "DELETE" },
    ),
  recalculatePricing: () => fetchJson<{ events_updated: number; daily_rows_updated: number }>(
    "/api/v1/pricing/recalculate", { method: "POST" },
  ),
  updatePreferences: (
    enabledAgents: string[],
    onboardingCompleted?: boolean,
    privacyMode?: PrivacyMode,
    contentRetentionDays?: number
  ) =>
    fetchJson<{
      enabled_agents: string[];
      onboarding_completed: boolean;
      privacy_mode: PrivacyMode;
      content_retention_days: number;
    }>(
      "/api/v1/setup/preferences",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled_agents: enabledAgents,
          ...(onboardingCompleted !== undefined
            ? { onboarding_completed: onboardingCompleted }
            : {}),
          ...(privacyMode !== undefined ? { privacy_mode: privacyMode } : {}),
          ...(contentRetentionDays !== undefined
            ? { content_retention_days: contentRetentionDays }
            : {}),
        }),
      }
    ),
  contentCaptures: (
    params: {
      days?: number;
      start_date?: string;
      end_date?: string;
      provider?: string;
      team?: string;
      capture_type?: string;
      search?: string;
      user_identifier?: string;
      session_id?: string;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal
  ) =>
    fetchJson<ContentCapturesResponse>(
      `/api/v1/content-captures${buildQuery(params)}`,
      { signal }
    ),
  purgeContentCaptures: () =>
    fetchJson<{ deleted: number }>("/api/v1/content-captures", {
      method: "DELETE",
    }),
  keys: (days = 30, includeRevoked = true) =>
    fetchJson<IngestKeysOverviewResponse>(
      `/api/v1/keys${buildQuery({ days, include_revoked: includeRevoked ? "true" : "false" })}`
    ),
  keyDetail: (id: string, days = 30) =>
    fetchJson<IngestKeyDetailResponse>(`/api/v1/keys/${encodeURIComponent(id)}${buildQuery({ days })}`),
  createKey: (name: string, defaultTeam?: string) =>
    fetchJson<{ id: string; name: string; key_prefix: string; key: string; expires_at: string }>("/api/v1/keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, default_team: defaultTeam || null }),
    }),
  updateKey: (id: string, payload: { name?: string; default_team?: string | null }) =>
    fetchJson<{ id: string; name: string; default_team: string | null }>(`/api/v1/keys/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  revokeKey: (id: string) =>
    fetchJson<{ revoked: boolean }>(`/api/v1/keys/${encodeURIComponent(id)}`, { method: "DELETE" }),
  changes: (
    days = 30,
    category?: string,
    actor?: string,
    search?: string,
    startDate?: string,
    endDate?: string,
    limit?: number,
    offset?: number,
    sortBy?: "occurred_at" | "actor" | "category" | "action",
    sortDir?: "asc" | "desc",
    signal?: AbortSignal,
    entityType?: string,
    entityId?: string
  ) =>
    fetchJson<ChangesResponse>(
      `/api/v1/changes${buildQuery({
        days,
        category,
        actor,
        entity_type: entityType,
        entity_id: entityId,
        search,
        start_date: startDate,
        end_date: endDate,
        limit,
        offset,
        sort_by: sortBy,
        sort_dir: sortDir,
      })}`,
      { signal }
    ),
  providerOverview: ({ days, startDate, endDate }: ProviderReportDates, signal?: AbortSignal) =>
    fetchJson<ProviderOverviewResponse>(
      `/api/v1/providers/overview${buildQuery({ days, start_date: startDate, end_date: endDate })}`,
      { signal }
    ),
  removeCollector: (collectorId: string) =>
    fetchJson<{ deleted: boolean; collector_id: string }>(`/api/v1/collectors/${encodeURIComponent(collectorId)}`, {
      method: "DELETE",
    }),
  providerDetail: (agentId: string, { days, startDate, endDate }: ProviderReportDates, signal?: AbortSignal) =>
    fetchJson<ProviderDetailResponse>(
      `/api/v1/providers/${encodeURIComponent(agentId)}${buildQuery({ days, start_date: startDate, end_date: endDate })}`,
      { signal }
    ),
  testProvider: (agentId: string) =>
    fetchJson<ProviderTestResult>(`/api/v1/providers/${encodeURIComponent(agentId)}/test`, {
      method: "POST",
    }),
  deepInsights: <S extends keyof DeepInsightSections>(
    section: S,
    { days, team, agent, startDate, endDate }: AnalyticsFilters,
    signal?: AbortSignal
  ) =>
    fetchJson<DeepInsightSections[S]>(
      `/api/v1/deep-insights${buildQuery({
        section,
        days,
        team,
        agent,
        start_date: startDate,
        end_date: endDate,
      })}`,
      { signal }
    ),
  reportExportCatalog: (signal?: AbortSignal) =>
    fetchJson<ReportExportCatalog>("/api/v1/exports/catalog", { signal }),
  exportReports: async (payload: ReportExportRequest) =>
    (await fetchResponse("/api/v1/exports", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })).blob(),
  getSettings: () => fetchJson<AppSettingsResponse>("/api/v1/settings"),
  updateSettings: (payload: UpdateAppSettingsPayload) =>
    fetchJson<AppSettingsResponse>("/api/v1/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  systemHealth: (days: number, startDate?: string, endDate?: string, signal?: AbortSignal) =>
    fetchJson<PlatformHealthResponse>(
      `/api/v1/system/health${buildQuery({ days, start_date: startDate, end_date: endDate })}`,
      { signal }
    ),
  updateDlqStatus: (eventId: number, status: DlqEventStatus) =>
    fetchJson<{ id: number; status: DlqEventStatus }>(`/api/v1/system/dlq/${eventId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    }),
  usageTelemetry: (signal?: AbortSignal) =>
    fetchJson<UsageTelemetryStatus>("/api/v1/system/telemetry", { signal }),
  updateUsageTelemetry: (payload: UsageTelemetryUpdateRequest) =>
    fetchJson<UsageTelemetryStatus>("/api/v1/system/telemetry", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  usageTelemetryPreview: (signal?: AbortSignal) =>
    fetchJson<UsageTelemetryPreviewResponse>("/api/v1/system/telemetry-preview", { signal }),
};

export interface UsageTelemetryStatus {
  can_manage: boolean;
  effective_enabled: boolean;
  ui_override: boolean | null;
  env_locked: boolean;
  env_locked_reason:
    | "do_not_track"
    | "ci"
    | "pytest"
    | "unconfigured"
    | "env_disabled"
    | "env_enabled"
    | null;
  prompt_dismissed: boolean;
  show_notice_banner: boolean;
  instance_id: string | null;
  installed_at: string | null;
  last_heartbeat_at: string | null;
  milestones_sent: string[];
  endpoint_configured: boolean;
}

export interface UsageTelemetryUpdateRequest {
  enabled?: boolean | null;
  dismiss_prompt?: boolean;
}

export interface UsageTelemetryPreviewResponse {
  endpoint: string;
  payload: Record<string, unknown>;
}

export type DateFormatOption = "iso" | "dmy" | "mdy" | "medium";
export type TimeFormatOption = "24h" | "12h";
type WeekStartOption = "monday" | "sunday";

export type SupportedCurrency = "USD" | "AUD" | "EUR" | "GBP" | "CAD" | "NZD" | "SGD" | "JPY";
export type DisplayCurrency = "auto" | SupportedCurrency;
export type LocaleOption = "auto" | "en-US" | "en-AU" | "en-GB";

export interface DisplayExchangeRate {
  currency: SupportedCurrency;
  rate_per_usd: number;
  as_of: string;
}

export interface AppSettings {
  timezone: string;
  locale: LocaleOption;
  display_currency: DisplayCurrency;
  date_format: DateFormatOption;
  time_format: TimeFormatOption;
  week_starts_on: WeekStartOption;
  default_date_range_days: 7 | 14 | 30 | 90;
  default_dormant_days: number;
  cache_hit_target_pct: number;
  default_seat_cost_usd: number;
}

export interface AppSettingsResponse {
  org_name: string;
  storage_timezone: string;
  display_exchange_rate?: DisplayExchangeRate | null;
  settings: AppSettings;
}

export interface UpdateAppSettingsPayload {
  org_name?: string;
  locale?: LocaleOption;
  display_currency?: DisplayCurrency;
  timezone?: string;
  date_format?: DateFormatOption;
  time_format?: TimeFormatOption;
  week_starts_on?: WeekStartOption;
  default_date_range_days?: 7 | 14 | 30 | 90;
  default_dormant_days?: number;
  cache_hit_target_pct?: number;
  default_seat_cost_usd?: number;
}

export type DlqEventStatus = "quarantined" | "acknowledged" | "resolved";

export interface PlatformTableStorage {
  table_name: string;
  total_bytes: number;
  approx_rows: number;
}

interface PlatformRuntime {
  scope?: "instance" | "workspace";
  status: "healthy" | "degraded" | string;
  version: string;
  python_version: string | null;
  started_at: string | null;
  process_uptime_sec: number | null;
  memory_rss_mb: number | null;
  cpu_user_sec: number | null;
  cpu_sys_sec: number | null;
  ingest_backend: string | null;
  run_mode: string | null;
  auth_mode: string;
  retention_days: number;
  db_ok: boolean;
  db_ping_ms: number | null;
  db_size_bytes: number | null;
  db_pool_size: number | null;
  db_pool_in_use: number | null;
  db_pool_free: number | null;
  db_pool_max: number | null;
  queue_depth: number | null;
  queue_capacity: number | null;
  uses_stream: boolean | null;
  stream_connected: boolean | null;
  worker_state: string | null;
  oldest_unprocessed_event_age_sec: number | null;
  events_topic?: string | null;
  usage_topic?: string | null;
  metrics_topic?: string | null;
  content_topic?: string | null;
  dlq_topic?: string | null;
  table_storage: PlatformTableStorage[];
}

export interface ToolEventSelection {
  tool_name: string;
  days?: number;
  team?: string;
  agent?: string;
  user_identifier?: string;
  team_name?: string;
  agent_type?: string;
  start_date?: string;
  end_date?: string;
  outcome: "all" | "failed" | "accepted" | "rejected";
  limit?: number;
  offset?: number;
}

export interface ToolEventRow {
  occurred_at: string;
  user_identifier: string;
  team_name: string;
  agent_type: string;
  success: boolean | null;
  decision: string | null;
  duration_ms: number;
}

interface ToolEventPage {
  events: ToolEventRow[];
  has_more: boolean;
}

export interface ToolDetailUserRow {
  user_identifier: string;
  display_name: string;
  team_name: string;
  calls: number;
  accepted: number;
  rejected: number;
  accept_rate_pct: number | null;
  failed: number;
  failure_rate_pct: number | null;
  avg_duration_ms: number;
}

export interface ToolDetailProviderRow {
  agent_type: string;
  team_name: string;
  calls: number;
  unique_users: number;
  accept_rate_pct: number | null;
  failed: number;
  avg_duration_ms: number;
}

export interface ToolDetailResponse {
  tool_name: string;
  days: number;
  summary: {
    calls: number;
    unique_users: number;
    accepted: number;
    rejected: number;
    accept_rate_pct: number | null;
    succeeded: number;
    failed: number;
    success_rate_pct: number | null;
    failure_rate_pct: number | null;
    avg_duration_ms: number;
    p95_duration_ms: number;
  };
  daily: Array<{
    day: string;
    calls: number;
    failed: number;
    accept_rate_pct: number | null;
    avg_duration_ms: number;
  }>;
  by_user: ToolDetailUserRow[];
  by_provider: ToolDetailProviderRow[];
}

export interface ModelDetailUserRow {
  user_identifier: string;
  display_name: string;
  team_name: string;
  requests: number;
  errors: number;
  cost_usd: number;
  priced_requests: number;
  total_tokens: number;
  reasoning_tokens: number;
}

export interface ModelDetailErrorRow {
  error_type: string;
  agent_type: string;
  count: number;
}

export interface ModelDetailResponse {
  model: string;
  days: number;
  summary: {
    requests: number;
    errors: number;
    rate_limit_errors: number;
    error_rate_pct: number;
    unique_users: number;
    cost_usd: number;
    priced_requests: number;
    cost_coverage: CostCoverage;
    total_tokens: number;
    reasoning_tokens: number;
    reasoning_share_pct: number;
    cache_hit_ratio_pct: number;
    p50_ms: number;
    p95_ms: number;
    p99_ms: number;
  };
  daily: Array<{
    day: string;
    requests: number;
    errors: number;
    cost_usd: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
    reasoning_tokens: number;
    p50_ms: number;
    p95_ms: number;
  }>;
  by_user: ModelDetailUserRow[];
  errors_by_type: ModelDetailErrorRow[];
}

export interface ClientVersionDetailUserRow {
  user_identifier: string;
  display_name: string;
  team_name: string;
  client_surface: string;
  requests: number;
  errors: number;
  last_seen_at: string | null;
}

export interface ClientVersionDetailResponse {
  agent_type: string;
  client_version: string;
  days: number;
  summary: {
    active_users: number;
    requests: number;
    errors: number;
    rate_limit_errors: number;
    error_rate_pct: number;
    avg_ms: number;
    p95_ms: number;
    last_seen_at: string | null;
  };
  daily: Array<{
    day: string;
    active_users: number;
    requests: number;
    errors: number;
    error_rate_pct: number;
    avg_ms: number;
  }>;
  by_user: ClientVersionDetailUserRow[];
}

export interface AuthUser {
  id: string;
  email: string;
  display_name: string;
}

interface UserProfileWorkspace {
  id: string;
  name: string;
  slug: string;
  role: "owner" | "admin" | "viewer";
  joined_at: string | null;
}

export interface UserProfileResponse {
  authenticated: boolean;
  auth_mode: string;
  auth_method: string;
  auth_provider_name: string;
  role: "admin" | "viewer" | null;
  user: {
    id: string;
    email: string;
    display_name: string;
    avatar_url: string | null;
    auth_provider: string;
    email_verified: boolean;
    created_at: string | null;
    last_login_at: string | null;
  } | null;
  session: {
    expires_at: string | null;
    active_sessions: number;
  };
  workspaces: UserProfileWorkspace[];
}

export interface AuthStatusResponse extends DashboardSession {
  auth_mode: string;
  oidc_enabled?: boolean;
  oidc_provider_name?: string | null;
  password_enabled?: boolean;
  public_signup_enabled?: boolean;
  billing_enabled?: boolean;
  demo_mode: boolean;
  user?: AuthUser | null;
  version?: string;
}

export interface WorkspaceSummary {
  id: string;
  name: string;
  slug: string;
  role: "owner" | "admin" | "viewer";
  created_at: string;
  can_delete: boolean;
}

export interface WorkspaceMember {
  user_id: string;
  email: string;
  display_name: string;
  avatar_url: string | null;
  role: "owner" | "admin" | "viewer";
  joined_at: string;
  last_login_at: string | null;
}

export interface WorkspaceInvitation {
  id: string;
  email: string;
  role: "admin" | "viewer";
  expires_at: string;
  created_at: string;
}

export interface BillingStatusResponse {
  billing_enabled: boolean;
  workspace_id?: string;
  plan: string;
  status: string;
  seat_limit: number | null;
  licensed_seats?: number;
  current_period_end: string | null;
  has_customer?: boolean;
  checkout_pending?: boolean;
  checkout_attempt?: string | null;
}

interface PlatformHealthSummary {
  total_requests: number;
  status_2xx: number;
  error_4xx: number;
  error_5xx: number;
  error_rate_pct: number;
  rate_limited_count: number;
  avg_latency_ms: number;
  max_latency_ms: number;
  bytes_in: number;
  bytes_out: number;
  total_bandwidth_bytes: number;
  messages_received: number;
  messages_published: number;
  messages_consumed: number;
  messages_deduplicated: number;
  captures_policy_discarded?: number;
  dlq_count: number;
  publish_timeouts: number;
  offset_commit_failures: number;
  flush_batches: number;
  flush_errors: number;
  avg_flush_ms: number;
  max_flush_ms: number;
  max_queue_depth: number;
  max_lag_sec: number;
  login_success_count: number;
  login_failure_count: number;
  logout_count: number;
  unique_login_ips: number;
}

interface PlatformDailyPoint {
  day: string;
  requests: number;
  errors: number;
  errors_5xx: number;
  bytes_in: number;
  bytes_out: number;
  avg_latency_ms: number;
  rate_limited: number;
  messages_received: number;
  messages_consumed: number;
  messages_deduplicated: number;
  captures_policy_discarded?: number;
  dlq_count: number;
  max_queue_depth: number;
  login_success: number;
  login_failure: number;
}

export interface PlatformRouteRow {
  route_group: string;
  requests: number;
  status_2xx: number;
  status_4xx: number;
  status_5xx: number;
  error_rate_pct: number;
  bytes_in: number;
  bytes_out: number;
  avg_latency_ms: number;
  max_latency_ms: number;
  rate_limited_count: number;
}

export interface PlatformDlqEvent {
  id: number;
  occurred_at: string;
  source_topic: string | null;
  source_partition: number | null;
  source_offset: number | null;
  error_type: string;
  signal: string;
  payload_bytes: number;
  payload_omitted: boolean;
  status: DlqEventStatus;
}

export interface PlatformAuthEvent {
  id: number;
  occurred_at: string;
  event_type: "login_success" | "login_failure" | "logout" | string;
  actor: string;
  client_ip: string;
  user_agent: string | null;
  auth_mode: string;
  failure_reason: string | null;
}

interface PlatformSnapshot {
  captured_at: string;
  process_uptime_sec: number;
  memory_rss_mb: number;
  cpu_user_sec: number;
  cpu_sys_sec: number;
  db_pool_size: number;
  db_pool_free: number;
  db_pool_in_use: number;
  db_pool_max: number;
  db_ping_ms: number;
  queue_depth: number;
  queue_capacity: number;
  stream_connected: boolean;
  worker_state: string;
  db_size_bytes: number;
}

export interface PlatformHealthResponse {
  window_days: number;
  runtime: PlatformRuntime;
  summary: PlatformHealthSummary;
  daily: PlatformDailyPoint[];
  by_route: PlatformRouteRow[];
  dlq_summary: {
    total: number;
    quarantined: number;
    acknowledged: number;
    resolved: number;
    by_error_type: Array<{ error_type: string; signal: string; count: number }>;
  };
  dlq_events: PlatformDlqEvent[];
  auth_events: PlatformAuthEvent[];
  snapshots: PlatformSnapshot[];
  insights: {
    headline: string;
    highlights: InsightCard[];
    metrics: {
      avg_daily_bandwidth_bytes: number;
      pool_utilization_pct: number;
      peak_memory_rss_mb: number;
      login_failure_rate_pct: number;
      anomaly_count: number;
    };
    anomalies: Array<{
      day: string;
      value: number;
      baseline: number;
      z_score: number;
      direction: string;
      delta_pct: number;
    }>;
  };
}

export function formatNumber(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString();
}

export { formatMoney } from "./money.ts";

export function knownCost(amount: number, coverage?: CostCoverage): number | null {
  if (coverage && amount === 0 && coverage.unavailable > 0 &&
      coverage.reported + coverage.estimated + coverage.historical === 0) return null;
  return amount;
}

export function formatKnownCost(amount: number, coverage?: CostCoverage): string {
  if (amount === 0 && coverage && !coverage.unavailable && coverage.subscription &&
      coverage.reported + coverage.estimated + coverage.historical === 0) return "Subscription included";
  const known = knownCost(amount, coverage);
  return known === null ? "Unavailable" : formatMoney(known);
}

export function formatCacheSavings(amount: number, cacheReads: number, pricedReads = cacheReads): string {
  if (cacheReads === 0) return "—";
  return cacheReads > 0 && pricedReads === 0 ? "Unavailable" : formatMoney(amount);
}

export function formatCostCoverage(coverage?: CostCoverage): string | undefined {
  if (!coverage) return undefined;
  const entries = Object.entries(coverage).filter(([, count]) => count > 0);
  return entries.length > 0
    ? entries.map(([source, count]) => `${count.toLocaleString()} ${source === "subscription" ? "subscription included" : source}`).join(" · ")
    : "No API requests";
}

export function formatActiveTimeSource(source?: ActiveTimeSource): string {
  switch (source) {
    case "estimated": return "Estimated from session activity";
    case "measured": return "Reported by agents";
    case "mixed": return "Reported and estimated";
    default: return "No active-time measurements";
  }
}


export function formatBytes(bytes: number): string {
  if (bytes >= 1_073_741_824) return `${(bytes / 1_073_741_824).toFixed(2)} GB`;
  if (bytes >= 1_048_576) return `${(bytes / 1_048_576).toFixed(1)} MB`;
  if (bytes >= 1_024) return `${(bytes / 1_024).toFixed(1)} KB`;
  return `${bytes} B`;
}

const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });

export function formatRelativeTime(iso: string | null): string {
  if (!iso) return "Never";
  const diffSec = Math.round((new Date(iso).getTime() - Date.now()) / 1000);
  if (!Number.isFinite(diffSec)) return "Unknown";
  const abs = Math.abs(diffSec);
  if (abs < 60) return "Just now";
  if (abs < 3600) return rtf.format(Math.round(diffSec / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diffSec / 3600), "hour");
  if (abs < 2592000) return rtf.format(Math.round(diffSec / 86400), "day");
  if (abs < 31536000) return rtf.format(Math.round(diffSec / 2592000), "month");
  return rtf.format(Math.round(diffSec / 31536000), "year");
}
