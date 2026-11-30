import type { InsightTab } from "./insightPages";
import { formatMoney } from "./money.ts";

export type InsightSeverity = "positive" | "info" | "warning" | "critical";
export type InsightKind =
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
  action_target?: "seats" | "spend" | "cache" | "adoption" | "setup";
}

export interface SeatInsights {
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

export interface SpendInsights {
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

export interface CacheInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    reuse_multiplier: number;
    target_hit_ratio_pct: number;
    avg_daily_hit_ratio_pct: number;
    potential_extra_savings_usd: number;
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

export interface AdoptionInsights {
  headline: string;
  highlights: InsightCard[];
  metrics: {
    projected_next_wau: number;
    wau_4w_change_pct: number | null;
    hours_per_active_user: number;
    avg_error_rate_pct: number;
    dominant_surface: { surface: string; share_pct: number } | null;
    anomaly_count: number;
  };
  anomalies: Array<{
    week_start: string;
    error_rate_pct: number;
    baseline: number;
  }>;
}

export interface SeatSummary {
  licensed_seats: number;
  active_7d: number;
  active_30d: number;
  dormant_seats: number;
  dormant_threshold_days: number;
  utilization_pct: number;
  reclaimable_monthly_usd: number;
}

export interface CostCoverage {
  reported: number;
  estimated: number;
  historical: number;
  unavailable: number;
}

export type CostSource = "reported" | "estimated" | "historical" | "unavailable";

export interface SeatRow {
  user_identifier: string;
  display_name: string;
  team_name: string;
  is_licensed: boolean;
  monthly_seat_cost: number;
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
  seats: SeatRow[];
  insights?: SeatInsights;
}

export interface SpendResponse {
  summary: {
    total_cost_usd: number;
    cost_coverage?: CostCoverage;
    total_requests: number;
    total_tokens: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
  };
  daily: Array<{
    day: string;
    cost_usd: number;
    cost_coverage?: CostCoverage;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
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

export interface CacheResponse {
  summary: {
    cache_hit_ratio_pct: number;
    estimated_savings_usd: number;
    priced_cache_reads?: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
    uncached_input_tokens: number;
  };
  daily: Array<{
    day: string;
    cache_hit_ratio_pct: number;
    cache_read_tokens: number;
  }>;
  by_user: Array<{
    user_identifier: string;
    display_name: string;
    team_name: string;
    cache_hit_ratio_pct: number;
    estimated_savings_usd: number;
    priced_cache_reads?: number;
    cache_read_tokens: number;
    total_prompt_tokens: number;
  }>;
  insights?: CacheInsights;
}

export type AdoptionInterval = "day" | "week" | "month";

export interface AdoptionPeriod {
  period_start: string;
  active_users: number;
  is_complete: boolean;
  sessions: number;
  sessions_per_user: number;
  active_hours: number;
  requests: number;
  errors: number;
  error_rate_pct: number;
}

export interface AdoptionResponse {
  total_tool_calls: number;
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
  insights?: AdoptionInsights;
}

export interface UserDetailResponse {
  profile: {
    user_identifier: string;
    display_name: string;
    team_name: string;
    is_licensed: boolean;
    monthly_seat_cost: number;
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
    accept_rate_pct: number | null;
    avg_duration_ms: number;
  }>;
  errors: Array<{
    error_type: string;
    count: number;
  }>;
}

export interface UserActivityEvent {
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

export interface SetupResponse {
  org_name: string;
  public_url: string;
  enabled_agents: string[];
  onboarding_completed: boolean;
  observed_agents: string[];
  keys: IngestKeyStats[];
}

export type AuditCategory = "account" | "provider" | "api_key" | "budget" | "system";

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
  summary: {
    total_changes: number;
    by_category: Record<string, number>;
    unique_actors: number;
    latest_change_at: string | null;
  };
  actors: string[];
  changes: AuditChangeEntry[];
}

export interface ProviderSignal {
  signal_name: string;
  endpoint: string;
  signal_type: "log_event" | "metric" | "trace_span";
  category: string;
  support: "native" | "estimated" | "via_hooks" | "unsupported";
  capture_key: string;
  description: string;
  metis_views: Array<{ tab: "seats" | "spend" | "cache" | "adoption"; label: string }>;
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
  last_seen_at: string | null;
}

export interface LatencyReliabilityRow {
  model: string;
  agent_type: string;
  requests: number;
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
  estimated_monthly_savings_usd: number;
}

export interface ToolHotspotRow {
  tool_name: string;
  calls: number;
  failure_count: number;
  failure_rate_pct: number;
  reject_count: number;
  reject_rate_pct: number;
  avg_duration_ms: number;
  p95_duration_ms: number;
}

export interface DeepInsightsResponse {
  days: number;
  productivity: {
    summary: {
      loc_added: number;
      loc_removed: number;
      net_loc: number;
      commits: number;
      prs: number;
      loc_per_commit: number;
    };
    daily: Array<{
      day: string;
      loc_added: number;
      loc_removed: number;
      commits: number;
      prs: number;
    }>;
    by_team: TeamProductivityRow[];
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
      total_errors: number;
      rate_limit_errors: number;
      error_rate_pct: number;
      p50_ms: number;
      p95_ms: number;
      p99_ms: number;
    };
    by_model: LatencyReliabilityRow[];
  };
  right_sizing: {
    summary: {
      frontier_total_sessions: number;
      frontier_short_sessions: number;
      priced_short_sessions: number;
      short_session_pct: number;
      frontier_short_cost_usd: number;
      estimated_monthly_savings_usd: number;
    };
    candidates: RightSizingCandidateRow[];
  };
  tool_hotspots: ToolHotspotRow[];
}

export interface DeepInsightSections {
  spend: Pick<DeepInsightsResponse, "reasoning" | "right_sizing">;
  adoption: Pick<DeepInsightsResponse, "heatmap" | "cohorts">;
  productivity: Pick<DeepInsightsResponse, "productivity" | "session_depth">;
  mcp: Pick<DeepInsightsResponse, "mcp" | "tool_hotspots">;
  reliability: Pick<DeepInsightsResponse, "latency_reliability" | "client_versions">;
}

export type ReportSection = InsightTab | "changes" | "developer";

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

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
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

async function fetchResponse(url: string, init?: RequestInit): Promise<Response> {
  const requestSession = sessionGeneration;
  const headers = new Headers(init?.headers);
  headers.set(
    "X-Metis-Workspace",
    currentWorkspace === "demo" ? "demo" : currentWorkspaceSlug || "live"
  );
  if (init?.method && !["GET", "HEAD", "OPTIONS"].includes(init.method.toUpperCase())) {
    headers.set("X-Metis-CSRF", "1");
  }
  const res = await fetch(url, { ...init, credentials: "same-origin", cache: "no-store", headers });
  if (!res.ok) {
    if (res.status === 401 && requestSession === sessionGeneration && !url.startsWith("/api/v1/auth/")) {
      ++sessionGeneration;
      sessionEvents.dispatchEvent(new Event("expired"));
    }
    let message = `Request failed (HTTP ${res.status}).`;
    if (res.status < 500 && res.headers.get("content-type")?.includes("application/json")) {
      const body: unknown = await res.json().catch(() => null);
      if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
        message = body.detail;
      }
    }
    throw new ApiError(res.status, message);
  }
  if (url === "/api/v1/auth/login" || url === "/api/v1/auth/logout") ++sessionGeneration;
  return res;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  return (await fetchResponse(url, init)).json() as Promise<T>;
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
  billingStatus: () => fetchJson<BillingStatusResponse>("/api/v1/billing/status"),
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
  teams: () => fetchJson<{ teams: string[] }>("/api/v1/teams"),
  seats: (
    days: number,
    dormantDays: number,
    team: string,
    agent?: string,
    startDate?: string,
    endDate?: string
  ) =>
    fetchJson<SeatsResponse>(
      `/api/v1/seats${buildQuery({
        days,
        dormant_days: dormantDays,
        team,
        agent,
        start_date: startDate,
        end_date: endDate,
      })}`
    ),
  bulkUpdateDevelopers: (payload: {
    identifiers: string[];
    team_name?: string;
    monthly_seat_cost?: number;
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
    endDate?: string
  ) =>
    fetchJson<SpendResponse>(
      `/api/v1/spend${buildQuery({ days, team, agent, start_date: startDate, end_date: endDate })}`
    ),
  cache: (
    days: number,
    team: string,
    agent?: string,
    startDate?: string,
    endDate?: string
  ) =>
    fetchJson<CacheResponse>(
      `/api/v1/cache${buildQuery({ days, team, agent, start_date: startDate, end_date: endDate })}`
    ),
  adoption: (days: number, team: string, agent: string, startDate?: string, endDate?: string, interval: AdoptionInterval = "week") =>
    fetchJson<AdoptionResponse>(
      `/api/v1/adoption${buildQuery({ days, team, agent, start_date: startDate, end_date: endDate, interval })}`
    ),
  userDetail: (
    userIdentifier: string,
    days: number,
    agent?: string,
    startDate?: string,
    endDate?: string,
    dormantDays?: number
  ) =>
    fetchJson<UserDetailResponse>(
      `/api/v1/users/${encodeURIComponent(userIdentifier)}${buildQuery({
        days,
        agent,
        start_date: startDate,
        end_date: endDate,
        dormant_days: dormantDays,
      })}`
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
    }
  ) =>
    fetchJson<UserEventsResponse>(
      `/api/v1/users/${encodeURIComponent(userIdentifier)}/events${buildQuery(params)}`
    ),
  updateUserProfile: (
    userIdentifier: string,
    payload: {
      display_name?: string | null;
      team_name?: string;
      monthly_seat_cost?: number;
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
  setup: () => fetchJson<SetupResponse>("/api/v1/setup"),
  updatePreferences: (enabledAgents: string[], onboardingCompleted?: boolean) =>
    fetchJson<{ enabled_agents: string[]; onboarding_completed: boolean }>(
      "/api/v1/setup/preferences",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled_agents: enabledAgents,
          ...(onboardingCompleted !== undefined
            ? { onboarding_completed: onboardingCompleted }
            : {}),
        }),
      }
    ),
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
    endDate?: string
  ) =>
    fetchJson<ChangesResponse>(
      `/api/v1/changes${buildQuery({
        days,
        category,
        actor,
        search,
        start_date: startDate,
        end_date: endDate,
      })}`
    ),
  providerDetail: (agentId: string) =>
    fetchJson<ProviderDetailResponse>(`/api/v1/providers/${encodeURIComponent(agentId)}`),
  testProvider: (agentId: string) =>
    fetchJson<ProviderTestResult>(`/api/v1/providers/${encodeURIComponent(agentId)}/test`, {
      method: "POST",
    }),
  deepInsights: <S extends keyof DeepInsightSections>(
    section: S,
    { days, team, agent, startDate, endDate }: AnalyticsFilters
  ) =>
    fetchJson<DeepInsightSections[S]>(
      `/api/v1/deep-insights${buildQuery({
        section,
        days,
        team,
        agent,
        start_date: startDate,
        end_date: endDate,
      })}`
    ),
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
  systemHealth: (days: number, startDate?: string, endDate?: string) =>
    fetchJson<PlatformHealthResponse>(
      `/api/v1/system/health${buildQuery({ days, start_date: startDate, end_date: endDate })}`
    ),
  updateDlqStatus: (eventId: number, status: DlqEventStatus) =>
    fetchJson<{ id: number; status: DlqEventStatus }>(`/api/v1/system/dlq/${eventId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    }),
};

export type DateFormatOption = "iso" | "dmy" | "mdy" | "medium";
export type TimeFormatOption = "24h" | "12h";
export type WeekStartOption = "monday" | "sunday";

export type DisplayCurrency = "auto" | "USD" | "AUD";
export type LocaleOption = "auto" | "en-US" | "en-AU" | "en-GB";

export interface DisplayExchangeRate {
  aud_per_usd: number;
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

export interface PlatformRuntime {
  status: "healthy" | "degraded" | string;
  version: string;
  python_version: string;
  started_at: string;
  process_uptime_sec: number;
  memory_rss_mb: number;
  cpu_user_sec: number;
  cpu_sys_sec: number;
  ingest_backend: string;
  run_mode: string;
  auth_mode: string;
  retention_days: number;
  db_ok: boolean;
  db_ping_ms: number;
  db_size_bytes: number;
  db_pool_size: number;
  db_pool_in_use: number;
  db_pool_free: number;
  db_pool_max: number;
  queue_depth: number;
  queue_capacity: number;
  uses_stream: boolean;
  stream_connected: boolean;
  worker_state: string;
  oldest_unprocessed_event_age_sec: number | null;
  events_topic?: string | null;
  dlq_topic?: string | null;
  table_storage: PlatformTableStorage[];
}

export interface AuthUser {
  id: string;
  email: string;
  display_name: string;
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
  plan: string;
  status: string;
  seat_limit: number | null;
  current_period_end: string | null;
  has_customer?: boolean;
}

export interface PlatformHealthSummary {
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

export interface PlatformDailyPoint {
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
  source_topic: string;
  source_partition: number;
  source_offset: number;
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

export interface PlatformSnapshot {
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

export { formatMoney, formatMoneyAxis } from "./money.ts";

export function knownCost(amount: number, coverage?: CostCoverage): number | null {
  if (coverage && amount === 0 && coverage.unavailable > 0 &&
      coverage.reported + coverage.estimated + coverage.historical === 0) return null;
  return amount;
}

export function formatKnownCost(amount: number, coverage?: CostCoverage): string {
  const known = knownCost(amount, coverage);
  return known === null ? "Unavailable" : formatMoney(known);
}

export function formatCacheSavings(amount: number, cacheReads: number, pricedReads = cacheReads): string {
  return cacheReads > 0 && pricedReads === 0 ? "Unavailable" : formatMoney(amount);
}

export function formatCostCoverage(coverage?: CostCoverage): string | undefined {
  if (!coverage) return undefined;
  const entries = Object.entries(coverage).filter(([, count]) => count > 0);
  return entries.length > 0
    ? entries.map(([source, count]) => `${count.toLocaleString()} ${source}`).join(" · ")
    : "No API requests";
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
  const abs = Math.abs(diffSec);
  if (abs < 60) return "Just now";
  if (abs < 3600) return rtf.format(Math.round(diffSec / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diffSec / 3600), "hour");
  if (abs < 2592000) return rtf.format(Math.round(diffSec / 86400), "day");
  if (abs < 31536000) return rtf.format(Math.round(diffSec / 2592000), "month");
  return rtf.format(Math.round(diffSec / 31536000), "year");
}
