import type { WorkspaceMode } from "./api";

export type Tab =
  | "home"
  | "changes"
  | "seats"
  | "spend"
  | "cache"
  | "adoption"
  | "insights"
  | "keys"
  | "setup"
  | "settings";

export interface RouteState {
  tab: Tab;
  selectedUser: string | null;
  selectedProvider: string | null;
  selectedKeyId: string | null;
  days: number;
  startDate: string; // YYYY-MM-DD or ""
  endDate: string; // YYYY-MM-DD or ""
  teams: string[]; // empty = All Teams
  agents: string[]; // empty = All Providers
  workspace: WorkspaceMode;
}

export const TAB_PATHS: Record<Tab, string> = {
  home: "/",
  changes: "/changes",
  seats: "/seats",
  spend: "/spend",
  cache: "/cache",
  adoption: "/adoption",
  insights: "/insights",
  keys: "/keys",
  setup: "/setup",
  settings: "/settings",
};

const PATH_TO_TAB: Record<string, Tab> = {
  "/": "home",
  "/home": "home",
  "/changes": "changes",
  "/seats": "seats",
  "/spend": "spend",
  "/cache": "cache",
  "/adoption": "adoption",
  "/insights": "insights",
  "/keys": "keys",
  "/setup": "setup",
  "/settings": "settings",
};

const VALID_DAYS = new Set([7, 14, 30, 90]);
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function normalizePathname(pathname: string): string {
  if (!pathname || pathname === "/") return "/";
  return pathname.endsWith("/") ? pathname.slice(0, -1) : pathname;
}

function safeDecode(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

function parseListParam(raw: string | null): string[] {
  if (!raw) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of raw.split(",")) {
    const trimmed = part.trim();
    if (trimmed && !seen.has(trimmed)) {
      seen.add(trimmed);
      out.push(trimmed);
    }
  }
  return out;
}

/**
 * Parse the current browser URL (`pathname` + `search`) into typed app route & filter state.
 * Falls back gracefully to the saved workspace in localStorage and sensible defaults.
 */
export function parseRouteFromLocation(
  pathname: string,
  search: string,
  fallbackWorkspace: WorkspaceMode = "live"
): RouteState {
  const normPath = normalizePathname(pathname);
  const params = new URLSearchParams(search);

  const rawWs = params.get("workspace");
  const workspace: WorkspaceMode =
    rawWs === "demo" ? "demo" : rawWs === "live" ? "live" : fallbackWorkspace;

  const rawStart = (params.get("start") ?? "").trim();
  const rawEnd = (params.get("end") ?? "").trim();
  const hasCustomDates =
    ISO_DATE_RE.test(rawStart) && ISO_DATE_RE.test(rawEnd) && rawStart <= rawEnd;

  const startDate = hasCustomDates ? rawStart : "";
  const endDate = hasCustomDates ? rawEnd : "";

  let days = 30;
  if (hasCustomDates) {
    const diffMs =
      new Date(`${endDate}T00:00:00`).getTime() -
      new Date(`${startDate}T00:00:00`).getTime();
    days = Math.max(1, Math.min(365, Math.round(diffMs / 86_400_000) + 1));
  } else {
    const rawDays = Number(params.get("days"));
    days = VALID_DAYS.has(rawDays) ? rawDays : 30;
  }

  const teams = parseListParam(params.get("team"));
  const agents = parseListParam(params.get("agent"));

  // Detail routes
  if (normPath.startsWith("/users/")) {
    const userId = safeDecode(normPath.slice("/users/".length)).trim();
    if (userId) {
      const rawFrom = params.get("from");
      const fromTab: Tab =
        rawFrom && rawFrom in TAB_PATHS ? (rawFrom as Tab) : "seats";
      return {
        tab: fromTab,
        selectedUser: userId,
        selectedProvider: null,
        selectedKeyId: null,
        days,
        startDate,
        endDate,
        teams,
        agents,
        workspace,
      };
    }
  }

  if (normPath.startsWith("/setup/providers/")) {
    const providerId = safeDecode(normPath.slice("/setup/providers/".length)).trim();
    if (providerId) {
      return {
        tab: "setup",
        selectedUser: null,
        selectedProvider: providerId,
        selectedKeyId: null,
        days,
        startDate,
        endDate,
        teams,
        agents,
        workspace,
      };
    }
  }

  if (normPath.startsWith("/keys/")) {
    const keyId = safeDecode(normPath.slice("/keys/".length)).trim();
    if (keyId) {
      return {
        tab: "keys",
        selectedUser: null,
        selectedProvider: null,
        selectedKeyId: keyId,
        days,
        startDate,
        endDate,
        teams,
        agents,
        workspace,
      };
    }
  }

  const tab: Tab = PATH_TO_TAB[normPath] ?? "home";
  return {
    tab,
    selectedUser: null,
    selectedProvider: null,
    selectedKeyId: null,
    days,
    startDate,
    endDate,
    teams,
    agents,
    workspace,
  };
}

/**
 * Serialize app route & filter state into a clean, canonical relative URL (`pathname?search`).
 * Default filter values (`days=30`, `workspace=live`, empty `teams`/`agents`) are omitted for clean URLs.
 */
export function buildUrlFromRoute(state: RouteState): string {
  let pathname: string;
  const params = new URLSearchParams();

  if (state.selectedUser) {
    pathname = `/users/${encodeURIComponent(state.selectedUser)}`;
    if (state.tab !== "seats") {
      params.set("from", state.tab);
    }
  } else if (state.selectedProvider) {
    pathname = `/setup/providers/${encodeURIComponent(state.selectedProvider)}`;
  } else if (state.tab === "keys" && state.selectedKeyId) {
    pathname = `/keys/${encodeURIComponent(state.selectedKeyId)}`;
  } else {
    pathname = TAB_PATHS[state.tab];
  }

  if (state.workspace === "demo") {
    params.set("workspace", "demo");
  }
  if (state.agents.length > 0) {
    params.set("agent", state.agents.join(","));
  }
  if (state.teams.length > 0) {
    params.set("team", state.teams.join(","));
  }
  if (state.startDate && state.endDate) {
    params.set("start", state.startDate);
    params.set("end", state.endDate);
  } else if (state.days !== 30) {
    params.set("days", String(state.days));
  }

  const qs = params.toString();
  return qs ? `${pathname}?${qs}` : pathname;
}

/**
 * Check whether a click on an `<a href>` should be handled by client-side routing
 * (normal unmodified primary-button click) vs. letting the browser open a new tab/window.
 */
export function isPlainLeftClick(event: React.MouseEvent<HTMLAnchorElement>): boolean {
  return (
    event.button === 0 &&
    !event.metaKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey
  );
}
