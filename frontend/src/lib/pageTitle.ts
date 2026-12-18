import { AGENT_BY_ID, isAgentId } from "./agents.ts";
import { PRODUCT_NAME } from "./brand.ts";
import type { RouteState, SettingsTab, Tab } from "./router.ts";

export const SETTINGS_TABS: Array<{ id: SettingsTab; label: string }> = [
  { id: "preferences", label: "Preferences" },
  { id: "workspace", label: "Workspace" },
  { id: "analytics", label: "Costs & Reporting" },
  { id: "imports", label: "Data Imports" },
  { id: "exports", label: "Data Exports" },
];

const SETTINGS_TAB_LABELS: Record<SettingsTab, string> = Object.fromEntries(
  SETTINGS_TABS.map(({ id, label }) => [id, label])
) as Record<SettingsTab, string>;

const TAB_TITLE_LABELS: Record<Tab, string> = {
  home: "Home",
  "all-insights": "All Insights",
  changes: "Changes",
  adoption: "Adoption",
  seats: "Seat Utilization",
  spend: "Spend",
  cache: "Cache Efficiency",
  productivity: "Productivity",
  reliability: "Reliability",
  mcp: "MCP",
  captures: "Prompt Captures",
  telemetry: "Telemetry Coverage",
  system: "System Health",
  setup: "Agent Setup",
  keys: "API Keys",
  settings: "Application Settings",
  exports: "Data Exports",
  profile: "Profile",
};

export interface PageTitleOptions {
  authenticated: boolean;
  selectedUserName?: string | null;
  selectedKeyName?: string | null;
}

function formatProviderName(providerId: string): string {
  return isAgentId(providerId) ? AGENT_BY_ID[providerId].name : providerId;
}

/**
 * Resolve the browser document title for the current route and drill-down state.
 */
export function resolvePageTitle(route: RouteState, options: PageTitleOptions): string {
  if (!options.authenticated) {
    return PRODUCT_NAME;
  }
  if (route.selectedUser) {
    return `${options.selectedUserName || route.selectedUser} | ${PRODUCT_NAME}`;
  }
  if (route.selectedTool) {
    return `${route.selectedTool} | ${PRODUCT_NAME}`;
  }
  if (route.selectedModel) {
    return `${route.selectedModel} | ${PRODUCT_NAME}`;
  }
  if (route.selectedClient) {
    const providerLabel = formatProviderName(route.selectedClient.agent);
    return `${providerLabel} v${route.selectedClient.version} | ${PRODUCT_NAME}`;
  }
  if (route.selectedProvider) {
    return `${formatProviderName(route.selectedProvider)} | ${PRODUCT_NAME}`;
  }
  if (route.tab === "keys" && route.selectedKeyId) {
    return options.selectedKeyName
      ? `${options.selectedKeyName} | API Keys | ${PRODUCT_NAME}`
      : `API Key | ${PRODUCT_NAME}`;
  }
  if (route.tab === "settings" || route.tab === "exports") {
    const settingsTab: SettingsTab =
      route.tab === "exports"
        ? "exports"
        : route.workspace === "demo"
          ? "workspace"
          : route.settingsSection ?? "preferences";
    const sectionLabel = SETTINGS_TAB_LABELS[settingsTab];
    const parentLabel = route.workspace === "demo" ? "Demo Settings" : "Application Settings";
    return `${sectionLabel} | ${parentLabel} | ${PRODUCT_NAME}`;
  }
  const title = TAB_TITLE_LABELS[route.tab];
  return title ? `${title} | ${PRODUCT_NAME}` : PRODUCT_NAME;
}
