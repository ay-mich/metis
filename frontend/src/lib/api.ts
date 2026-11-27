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

export interface SetupResponse {
  org_name: string;
  public_url: string;
  keys: Array<{
    id: string;
    name: string;
    key_prefix: string;
    default_team: string | null;
    last_used_at: string | null;
    created_at: string;
  }>;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { credentials: "include", ...init });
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
  seats: (days: number, dormantDays: number, team: string) =>
    fetchJson<SeatsResponse>(
      `/api/v1/seats${buildQuery({ days, dormant_days: dormantDays, team })}`
    ),
  importSeats: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetchJson<{ imported: number }>("/api/v1/seats/import", {
      method: "POST",
      body: fd,
    });
  },
  spend: (days: number, team: string) =>
    fetchJson<SpendResponse>(`/api/v1/spend${buildQuery({ days, team })}`),
  cache: (days: number, team: string) =>
    fetchJson<CacheResponse>(`/api/v1/cache${buildQuery({ days, team })}`),
  adoption: (weeks: number, team: string) =>
    fetchJson<AdoptionResponse>(`/api/v1/adoption${buildQuery({ weeks, team })}`),
  setup: () => fetchJson<SetupResponse>("/api/v1/setup"),
  createKey: (name: string, defaultTeam?: string) =>
    fetchJson<{ id: string; name: string; key_prefix: string; key: string }>("/api/v1/keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, default_team: defaultTeam || null }),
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
