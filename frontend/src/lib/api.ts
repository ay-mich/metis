export interface SeatSummary {
  licensed_seats: number;
  active_7d: number;
  active_30d: number;
  dormant_seats: number;
  dormant_threshold_days: number;
  utilization_pct: number;
  reclaimable_monthly_usd: number;
}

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
  active_hours: number;
  total_tokens: number;
  status: "active" | "dormant";
}

export interface SeatsResponse {
  summary: SeatSummary;
  seats: SeatRow[];
}

export interface SpendResponse {
  summary: {
    total_cost_usd: number;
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
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
  }>;
  by_model: Array<{
    model: string;
    requests: number;
    cost_usd: number;
    total_tokens: number;
  }>;
  by_team: Array<{
    team_name: string;
    active_users: number;
    cost_usd: number;
    total_tokens: number;
  }>;
  top_users: Array<{
    user_identifier: string;
    display_name: string;
    team_name: string;
    requests: number;
    cost_usd: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
  }>;
}

export interface CacheResponse {
  summary: {
    cache_hit_ratio_pct: number;
    estimated_savings_usd: number;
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
    cache_read_tokens: number;
    total_prompt_tokens: number;
  }>;
}

export interface AdoptionResponse {
  weekly: Array<{
    week_start: string;
    wau: number;
    sessions: number;
    sessions_per_user: number;
    active_hours: number;
    requests: number;
    errors: number;
    error_rate_pct: number;
  }>;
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
    errors: number;
    error_rate_pct: number;
    avg_latency_ms: number;
    tool_calls: number;
  };
  daily: Array<{
    day: string;
    cost_usd: number;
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
    active_hours: number;
    errors: number;
    error_rate_pct: number;
  }>;
  by_model: Array<{
    model: string;
    requests: number;
    cost_usd: number;
    total_tokens: number;
  }>;
  surfaces: Array<{
    surface: string;
    requests: number;
    cost_usd: number;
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

export interface IngestKeyStats {
  id: string;
  name: string;
  key_prefix: string;
  default_team: string | null;
  status: "active" | "unused" | "stale" | "revoked";
  created_at: string;
  first_used_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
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
    status: "active" | "unused" | "stale" | "revoked";
    created_at: string;
    first_used_at: string | null;
    last_used_at: string | null;
    revoked_at: string | null;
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

export type WorkspaceMode = "live" | "demo";

let currentWorkspace: WorkspaceMode = "live";

export function setApiWorkspace(ws: WorkspaceMode): void {
  currentWorkspace = ws;
}

export function getApiWorkspace(): WorkspaceMode {
  return currentWorkspace;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  headers.set("X-Metis-Workspace", currentWorkspace);
  const res = await fetch(url, { credentials: "include", ...init, headers });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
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
    fetchJson<{ auth_mode: string; authenticated: boolean; demo_mode: boolean }>(
      "/api/v1/auth/status"
    ),
  login: (password: string) =>
    fetchJson<{ authenticated: boolean }>("/api/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password }),
    }),
  logout: () => fetchJson<{ authenticated: boolean }>("/api/v1/auth/logout", { method: "POST" }),
  teams: () => fetchJson<{ teams: string[] }>("/api/v1/teams"),
  seats: (days: number, dormantDays: number, team: string, agent?: string) =>
    fetchJson<SeatsResponse>(
      `/api/v1/seats${buildQuery({ days, dormant_days: dormantDays, team, agent })}`
    ),
  importSeats: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetchJson<{ imported: number }>("/api/v1/seats/import", {
      method: "POST",
      body: fd,
    });
  },
  spend: (days: number, team: string, agent?: string) =>
    fetchJson<SpendResponse>(`/api/v1/spend${buildQuery({ days, team, agent })}`),
  cache: (days: number, team: string, agent?: string) =>
    fetchJson<CacheResponse>(`/api/v1/cache${buildQuery({ days, team, agent })}`),
  adoption: (weeks: number, team: string, agent?: string) =>
    fetchJson<AdoptionResponse>(`/api/v1/adoption${buildQuery({ weeks, team, agent })}`),
  userDetail: (userIdentifier: string, days: number, agent?: string) =>
    fetchJson<UserDetailResponse>(
      `/api/v1/users/${encodeURIComponent(userIdentifier)}${buildQuery({ days, agent })}`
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
    fetchJson<IngestKeyDetailResponse>(`/api/v1/keys/${id}${buildQuery({ days })}`),
  createKey: (name: string, defaultTeam?: string) =>
    fetchJson<{ id: string; name: string; key_prefix: string; key: string }>("/api/v1/keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, default_team: defaultTeam || null }),
    }),
  updateKey: (id: string, payload: { name?: string; default_team?: string | null }) =>
    fetchJson<{ id: string; name: string; default_team: string | null }>(`/api/v1/keys/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  revokeKey: (id: string) =>
    fetchJson<{ revoked: boolean }>(`/api/v1/keys/${id}`, { method: "DELETE" }),
};

export function formatNumber(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString();
}

export function formatUsd(n: number): string {
  return `$${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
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
