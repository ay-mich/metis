import type { AdoptionInterval, ReportSection, WorkspaceMode } from "./api";
import { reportSpanDays } from "./reportDates.ts";
import type { InsightTab } from "./insightPages";

export type Tab =
  | "home"
  | "all-insights"
  | "changes"
  | InsightTab
  | "captures"
  | "system"
  | "keys"
  | "setup"
  | "telemetry"
  | "settings"
  | "exports"
  | "profile";

export type SettingsTab = "preferences" | "workspace" | "analytics" | "imports" | "exports";

export interface RouteState {
  tab: Tab;
  selectedUser: string | null;
  selectedTool: string | null;
  selectedModel: string | null;
  selectedClient: { agent: string; version: string } | null;
  selectedProvider: string | null;
  selectedKeyId: string | null;
  settingsSection?: Exclude<SettingsTab, "exports" | "preferences">;
  exportReport?: ReportSection;
  exportDeveloper?: string;
  changesEntityType?: string;
  changesEntityId?: string;
  adoptionInterval?: AdoptionInterval;
  hasExplicitDateRange: boolean;
  days: number;
  startDate: string; // YYYY-MM-DD or ""
  endDate: string; // YYYY-MM-DD or ""
  teams: string[]; // empty = All Teams
  agents: string[]; // empty = All Providers
  workspace: WorkspaceMode;
}

export function routeForTab(tab: Tab) {
  return {
    tab,
    settingsSection: undefined,
    selectedUser: null,
    selectedTool: null,
    selectedModel: null,
    selectedClient: null,
    selectedProvider: null,
    selectedKeyId: null,
    exportReport: undefined,
    exportDeveloper: undefined,
    changesEntityType: undefined,
    changesEntityId: undefined,
  };
}

const TAB_PATHS: Record<Tab, string> = {
  home: "/",
  "all-insights": "/overview/insights",
  changes: "/changes",
  seats: "/seats",
  spend: "/spend",
  cache: "/cache",
  adoption: "/adoption",
  productivity: "/productivity",
  mcp: "/mcp",
  reliability: "/reliability",
  captures: "/captures",
  system: "/system",
  keys: "/keys",
  setup: "/setup",
  telemetry: "/health/telemetry",
  settings: "/settings",
  exports: "/settings/exports",
  profile: "/profile",
};

const PATH_TO_TAB = new Map<string, Tab>([
  ...Object.entries(TAB_PATHS).map(([tab, path]): [string, Tab] => [path, tab as Tab]),
  ["/home", "home"],
  ["/insights", "productivity"],
  ["/deep-insights", "productivity"],
  ["/setup/telemetry", "telemetry"],
]);

const SETTINGS_SECTIONS = new Map<string, NonNullable<RouteState["settingsSection"]>>([
  ["/settings/workspace", "workspace"],
  ["/settings/analytics", "analytics"],
  ["/settings/imports", "imports"],
]);

const VALID_DAYS = new Set([7, 14, 30, 90]);
const VALID_INTERVALS = new Set<AdoptionInterval>(["day", "week", "month"]);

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
  const spanDays = reportSpanDays(rawStart, rawEnd);
  const startDate = spanDays !== null ? rawStart : "";
  const endDate = spanDays !== null ? rawEnd : "";
  const rawDaysParam = params.get("days");
  const rawDays = rawDaysParam !== null && rawDaysParam.trim() !== "" ? Number(rawDaysParam) : NaN;
  const hasValidDays = VALID_DAYS.has(rawDays);
  const hasExplicitDateRange = spanDays !== null || hasValidDays;
  const days = spanDays !== null ? Math.min(365, spanDays) : hasValidDays ? rawDays : 30;

  const rawInterval = params.get("interval");
  const adoptionInterval: AdoptionInterval | undefined =
    rawInterval && VALID_INTERVALS.has(rawInterval as AdoptionInterval)
      ? (rawInterval as AdoptionInterval)
      : undefined;

  const teams = parseListParam(params.get("team"));
  const agents = parseListParam(params.get("agent"));

  // Detail routes
  const resolveFromTab = (fallback: Tab): Tab => {
    const rawFrom = params.get("from");
    return rawFrom === "insights"
      ? "productivity"
      : rawFrom && Object.hasOwn(TAB_PATHS, rawFrom)
        ? (rawFrom as Tab)
        : fallback;
  };

  if (normPath.startsWith("/users/")) {
    const userId = safeDecode(normPath.slice("/users/".length)).trim();
    if (userId) {
      return {
        tab: resolveFromTab("seats"),
        selectedUser: userId,
        selectedTool: null,
        selectedModel: null,
        selectedClient: null,
        selectedProvider: null,
        selectedKeyId: null,
        adoptionInterval,
        hasExplicitDateRange,
        days,
        startDate,
        endDate,
        teams,
        agents,
        workspace,
      };
    }
  }

  if (normPath.startsWith("/tools/")) {
    const toolName = safeDecode(normPath.slice("/tools/".length)).trim();
    if (toolName) {
      return {
        tab: resolveFromTab("adoption"),
        selectedUser: null,
        selectedTool: toolName,
        selectedModel: null,
        selectedClient: null,
        selectedProvider: null,
        selectedKeyId: null,
        adoptionInterval,
        hasExplicitDateRange,
        days,
        startDate,
        endDate,
        teams,
        agents,
        workspace,
      };
    }
  }

  if (normPath.startsWith("/models/")) {
    const modelName = safeDecode(normPath.slice("/models/".length)).trim();
    if (modelName) {
      return {
        tab: resolveFromTab("spend"),
        selectedUser: null,
        selectedTool: null,
        selectedModel: modelName,
        selectedClient: null,
        selectedProvider: null,
        selectedKeyId: null,
        adoptionInterval,
        hasExplicitDateRange,
        days,
        startDate,
        endDate,
        teams,
        agents,
        workspace,
      };
    }
  }

  if (normPath.startsWith("/clients/")) {
    const rest = normPath.slice("/clients/".length);
    const slashIdx = rest.indexOf("/");
    if (slashIdx > 0) {
      const agentType = safeDecode(rest.slice(0, slashIdx)).trim();
      const clientVersion = safeDecode(rest.slice(slashIdx + 1)).trim();
      if (agentType && clientVersion) {
        return {
          tab: resolveFromTab("reliability"),
          selectedUser: null,
          selectedTool: null,
          selectedModel: null,
          selectedClient: { agent: agentType, version: clientVersion },
          selectedProvider: null,
          selectedKeyId: null,
          adoptionInterval,
          hasExplicitDateRange,
          days,
          startDate,
          endDate,
          teams,
          agents,
          workspace,
        };
      }
    }
  }

  const providerPath = /^\/(?:setup\/providers|health\/telemetry)\/(.+)$/.exec(normPath);
  if (providerPath) {
    const providerId = safeDecode(providerPath[1]).trim();
    if (providerId) {
      return {
        tab: "telemetry",
        selectedUser: null,
        selectedTool: null,
        selectedModel: null,
        selectedClient: null,
        selectedProvider: providerId,
        selectedKeyId: null,
        adoptionInterval,
        hasExplicitDateRange,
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
        selectedTool: null,
        selectedModel: null,
        selectedClient: null,
        selectedProvider: null,
        selectedKeyId: keyId,
        adoptionInterval,
        hasExplicitDateRange,
        days,
        startDate,
        endDate,
        teams,
        agents,
        workspace,
      };
    }
  }

  const settingsSection = SETTINGS_SECTIONS.get(normPath);
  const tab: Tab = settingsSection ? "settings" : PATH_TO_TAB.get(normPath) ?? "home";
  const rawReport = params.get("report");
  const exportDeveloper = tab === "exports" ? params.get("developer")?.trim() || undefined : undefined;
  const exportReport =
    tab === "exports" && rawReport && /^[a-z][a-z0-9_-]{0,63}$/.test(rawReport) &&
    (rawReport !== "developer" || exportDeveloper)
      ? rawReport as ReportSection : undefined;
  const changesEntityType =
    tab === "changes" ? params.get("entity_type")?.trim() || undefined : undefined;
  const changesEntityId =
    tab === "changes" ? params.get("entity_id")?.trim() || undefined : undefined;
  return {
    tab,
    ...(settingsSection ? { settingsSection } : {}),
    exportReport,
    exportDeveloper,
    ...(changesEntityType ? { changesEntityType } : {}),
    ...(changesEntityId ? { changesEntityId } : {}),
    adoptionInterval,
    hasExplicitDateRange,
    selectedUser: null,
    selectedTool: null,
    selectedModel: null,
    selectedClient: null,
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
  const hasDetail = Boolean(
    state.selectedUser || state.selectedTool || state.selectedModel || state.selectedClient
  );

  if (state.selectedUser) {
    pathname = `/users/${encodeURIComponent(state.selectedUser)}`;
    if (state.tab !== "seats") {
      params.set("from", state.tab);
    }
  } else if (state.selectedTool) {
    pathname = `/tools/${encodeURIComponent(state.selectedTool)}`;
    if (state.tab !== "adoption") {
      params.set("from", state.tab);
    }
  } else if (state.selectedModel) {
    pathname = `/models/${encodeURIComponent(state.selectedModel)}`;
    if (state.tab !== "spend") {
      params.set("from", state.tab);
    }
  } else if (state.selectedClient) {
    pathname = `/clients/${encodeURIComponent(state.selectedClient.agent)}/${encodeURIComponent(state.selectedClient.version)}`;
    if (state.tab !== "reliability") {
      params.set("from", state.tab);
    }
  } else if (state.selectedProvider) {
    pathname = `/health/telemetry/${encodeURIComponent(state.selectedProvider)}`;
  } else if (state.tab === "keys" && state.selectedKeyId) {
    pathname = `/keys/${encodeURIComponent(state.selectedKeyId)}`;
  } else if (state.tab === "settings" && state.settingsSection) {
    pathname = `/settings/${state.settingsSection}`;
  } else {
    pathname = TAB_PATHS[state.tab];
  }

  if (state.tab === "exports" && !hasDetail) {
    if (state.exportReport) params.set("report", state.exportReport);
    if (state.exportDeveloper) params.set("developer", state.exportDeveloper);
  }
  if (state.tab === "changes" && !hasDetail) {
    if (state.changesEntityType) params.set("entity_type", state.changesEntityType);
    if (state.changesEntityId) params.set("entity_id", state.changesEntityId);
  }
  if (
    state.adoptionInterval &&
    state.adoptionInterval !== "week" &&
    (state.tab === "adoption" || (state.tab === "exports" && !hasDetail))
  ) {
    params.set("interval", state.adoptionInterval);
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
  } else if (state.hasExplicitDateRange && !state.startDate) {
    params.set("days", String(state.days));
  }

  const qs = params.toString();
  return qs ? `${pathname}?${qs}` : pathname;
}

// A shared link must override the recipient's saved live/demo preference.
export function buildSharePath(state: RouteState, workspaceId?: string | null): string {
  const [path, query] = buildUrlFromRoute(state).split("?");
  // Keep the workspace ahead of long filters on the bounded OIDC return path.
  const params = new URLSearchParams({ workspace: state.workspace });
  if (state.workspace === "live" && workspaceId) params.set("workspace_id", workspaceId);
  new URLSearchParams(query).forEach((value, key) => {
    if (key !== "workspace") params.append(key, value);
  });
  return `${path}?${params}`;
}

export function buildShareUrl(origin: string, state: RouteState, workspaceId?: string | null): string {
  return `${origin.replace(/\/+$/, "")}${buildSharePath(state, workspaceId)}`;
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
