import { checkoutReturnWorkspace, parseBillingReturn } from "./lib/billingReturn";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Activity,
  Check,
  History,
  Home,
  KeyRound,
  Link2,
  LogOut,
  Menu,
  MessageSquareText,
  RefreshCw,
  Server,
  Settings,
  Shield,
  Sparkles,
  SlidersHorizontal,
  Users,
  X,
} from "lucide-react";
import { AnalyticsError } from "./components/AnalyticsError";
import { AlertBanner, Button } from "./components/ui";
import { ReportExportLink } from "./components/ReportExportLink";
import { SettingsLayout } from "./components/SettingsLayout";
import { DemoWorkspacePreference } from "./components/DemoWorkspacePreference";
import { DateRangePicker, formatDateRangeLabel } from "./components/DateRangePicker";
import { InfoTooltip } from "./components/InfoTooltip";
import { InsightHeading } from "./components/InsightHeading";
import { InsightSection } from "./components/InsightSection";
import { IntervalSelect } from "./components/IntervalSelect";
import { OnboardingModal } from "./components/OnboardingModal";
import { ProviderMultiSelect, type ProviderOption } from "./components/ProviderMultiSelect";
import { ReportErrorBoundary } from "./components/ReportErrorBoundary";
import { SidebarThemeSwitcher } from "./components/ThemeSwitcher";
import { TeamMultiSelect } from "./components/TeamMultiSelect";
import { TelemetryNoticeBanner } from "./components/TelemetryNoticeBanner";
import { AGENT_BY_ID, isAgentId, AGENT_CATALOG } from "./lib/agents";
import { resolvePageTitle, SETTINGS_TABS } from "./lib/pageTitle";
import { api, ApiError, getApiWorkspace, getApiWorkspaceSlug, onSessionExpired, setApiWorkspace, setApiWorkspaceSlug, type AppSettingsResponse, type AuthUser, type DashboardRole, type ReportSection, type SetupResponse, type UsageTelemetryStatus, type WorkspaceMode, type WorkspaceSummary } from "./lib/api";
import { DEFAULT_APP_SETTINGS, setAppSettings, useAppSettings } from "./lib/localization";
import { getMoneyDisplay } from "./lib/money";
import { isDemoHidden, setDemoHidden } from "./lib/demoVisibility";
import { PRODUCT_NAME } from "./lib/brand";
import { getTooltip } from "./lib/tooltips";
import { ReportRefreshContext } from "./lib/useAnalyticsData";
import { useReportToday } from "./lib/useReportToday";
import { INSIGHT_PAGES } from "./lib/insightPages";
import {
  buildSharePath,
  buildShareUrl,
  isPlainLeftClick,
  parseRouteFromLocation,
  routeForTab,
  type RouteState,
  type SettingsTab,
  type Tab,
} from "./lib/router";
import {
  clearAllHeaderFilters,
  reportReturnPath,
  takeReportPath,
  getActiveFilterChips,
  removeFilterChip,
} from "./lib/headerFilters";

const sourceUrl: string | undefined = import.meta.env.VITE_METIS_SOURCE_URL;

const ApiKeysSettings = lazy(() => import("./components/ApiKeysSettings").then((module) => ({ default: module.ApiKeysSettings })));
const WorkspaceAccessSettings = lazy(() => import("./components/WorkspaceAccessSettings").then((module) => ({ default: module.WorkspaceAccessSettings })));
const AllInsightsPage = lazy(() => import("./pages/AllInsightsPage").then((module) => ({ default: module.AllInsightsPage })));
const HomePage = lazy(() => import("./pages/HomePage").then((module) => ({ default: module.HomePage })));
const ChangesPage = lazy(() => import("./pages/ChangesPage").then((module) => ({ default: module.ChangesPage })));
const SeatUtilization = lazy(() => import("./pages/SeatUtilization").then((module) => ({ default: module.SeatUtilization })));
const SpendTokenBurn = lazy(() => import("./pages/SpendTokenBurn").then((module) => ({ default: module.SpendTokenBurn })));
const CacheEfficiency = lazy(() => import("./pages/CacheEfficiency").then((module) => ({ default: module.CacheEfficiency })));
const Adoption = lazy(() => import("./pages/Adoption").then((module) => ({ default: module.Adoption })));
const Productivity = lazy(() => import("./pages/Productivity").then((module) => ({ default: module.Productivity })));
const Mcp = lazy(() => import("./pages/Mcp").then((module) => ({ default: module.Mcp })));
const Reliability = lazy(() => import("./pages/Reliability").then((module) => ({ default: module.Reliability })));
const SystemHealth = lazy(() => import("./pages/SystemHealth").then((module) => ({ default: module.SystemHealth })));
const SetupPage = lazy(() => import("./pages/SetupPage").then((module) => ({ default: module.SetupPage })));
const AppSettingsPage = lazy(() => import("./pages/AppSettingsPage").then((module) => ({ default: module.AppSettingsPage })));
const ReportExportPage = lazy(() => import("./pages/ReportExportPage").then((module) => ({ default: module.ReportExportPage })));
const ProviderDetail = lazy(() => import("./pages/ProviderDetail").then((module) => ({ default: module.ProviderDetail })));
const ProviderOverview = lazy(() => import("./pages/ProviderOverview").then((module) => ({ default: module.ProviderOverview })));
const UserDetail = lazy(() => import("./pages/UserDetail").then((module) => ({ default: module.UserDetail })));
const ToolDetail = lazy(() => import("./pages/ToolDetail").then((module) => ({ default: module.ToolDetail })));
const ModelDetail = lazy(() => import("./pages/ModelDetail").then((module) => ({ default: module.ModelDetail })));
const ClientVersionDetail = lazy(() => import("./pages/ClientVersionDetail").then((module) => ({ default: module.ClientVersionDetail })));
const ProfilePage = lazy(() => import("./pages/ProfilePage").then((module) => ({ default: module.ProfilePage })));
const ContentCapturesPage = lazy(() => import("./pages/ContentCapturesPage").then((module) => ({ default: module.ContentCapturesPage })));

interface NavItem {
  id: Tab;
  label: string;
  icon: typeof Users;
}

const OVERVIEW_NAV_ITEMS: NavItem[] = [
  { id: "home", label: "Home", icon: Home },
  { id: "all-insights", label: "All Insights", icon: Sparkles },
  { id: "changes", label: "Changes", icon: History },
];

const ADMIN_NAV_ITEMS: NavItem[] = [
  { id: "setup", label: "Agent Setup", icon: Settings },
  { id: "keys", label: "API Keys", icon: KeyRound },
  { id: "settings", label: "Application Settings", icon: SlidersHorizontal },
];

const HEALTH_NAV_ITEMS: NavItem[] = [
  { id: "telemetry", label: "Telemetry Coverage", icon: Activity },
  { id: "system", label: "System Health", icon: Server },
];

const CAPTURES_NAV_ITEM: NavItem = {
  id: "captures",
  label: "Prompt Captures",
  icon: MessageSquareText,
};

const NAV_ITEMS: NavItem[] = [
  ...OVERVIEW_NAV_ITEMS,
  ...INSIGHT_PAGES,
  CAPTURES_NAV_ITEM,
  ...HEALTH_NAV_ITEMS,
  ...ADMIN_NAV_ITEMS,
];

function parseOidcErrorParam(search: string): string | null {
  const params = new URLSearchParams(search);
  const err = params.get("error")?.trim();
  const desc = params.get("error_description")?.trim();
  if (!err && !desc) return null;
  if (desc && err && desc !== err) return `${desc} (${err})`;
  return desc || err || null;
}

function getInitialRoute(): RouteState {
  const report = takeReportPath(window.location.search, sessionStorage);
  if (report) window.history.replaceState(null, "", report);
  const savedWs = window.localStorage.getItem("metis_workspace");
  const fallbackWs: WorkspaceMode = savedWs === "demo" ? "demo" : "live";
  let initial = parseRouteFromLocation(
    window.location.pathname,
    window.location.search,
    fallbackWs
  );
  if (initial.tab === "settings" && parseBillingReturn(window.location.search)) {
    initial = { ...initial, workspace: "live", settingsSection: "workspace" };
  }
  setApiWorkspace(initial.workspace);
  if (!new URLSearchParams(window.location.search).has("workspace")) {
    window.localStorage.setItem("metis_workspace", initial.workspace);
  }
  return initial;
}

export default function App() {
  const { t } = useTranslation();
  const [route, setRoute] = useState<RouteState>(getInitialRoute);
  // Keep a linked workspace scoped to this tab until the user switches workspaces.
  const sharedWorkspaceId = useRef(
    route.workspace === "live" ? new URLSearchParams(window.location.search).get("workspace_id") : null
  );
  const viewUrl = useCallback(
    (state: RouteState) => buildSharePath(state, sharedWorkspaceId.current), []
  );
  const appSettings = useAppSettings();
  const today = useReportToday(appSettings.timezone);
  const { requestedCurrency, usingFallback } = getMoneyDisplay();
  const {
    tab,
    selectedUser,
    selectedTool,
    selectedModel,
    selectedClient,
    selectedProvider,
    selectedKeyId,
    days,
    startDate,
    endDate,
    teams: selectedTeams,
    agents: selectedAgents,
    workspace,
  } = route;

  const teamParam = selectedTeams.join(",");
  const settingsTab = tab === "exports" ? "exports" : workspace === "demo" ? "workspace" : route.settingsSection ?? "preferences";
  const agentParam = selectedAgents.join(",");
  const analyticsFilters = { days, startDate, endDate, team: teamParam, agent: agentParam };

  const [reportRefresh, setReportRefresh] = useState(0);
  const [linkCopyState, setLinkCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const linkCopyTimerRef = useRef<number | null>(null);
  const [teams, setTeams] = useState<string[]>([]);
  const [settingsData, setSettingsData] = useState<AppSettingsResponse | null>(null);
  const [settingsFailed, setSettingsFailed] = useState(false);
  const [setupData, setSetupData] = useState<SetupResponse | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const mobileNavRef = useRef<HTMLDialogElement>(null);
  const mobileNavTriggerRef = useRef<HTMLButtonElement>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [authError, setAuthError] = useState(false);
  const [authMode, setAuthMode] = useState("none");
  const [oidcEnabled, setOidcEnabled] = useState(false);
  const [oidcProviderName, setOidcProviderName] = useState("Google");
  const [passwordEnabled, setPasswordEnabled] = useState(true);
  const [publicSignupEnabled, setPublicSignupEnabled] = useState(false);
  const [billingEnabled, setBillingEnabled] = useState(false);
  const [billingReturn, setBillingReturn] = useState(() =>
    parseBillingReturn(window.location.search)
  );
  const billingReturnRef = useRef(billingReturn);
  billingReturnRef.current = billingReturn;
  const [oidcError, setOidcError] = useState<string | null>(() =>
    parseOidcErrorParam(window.location.search)
  );
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [activeWorkspaceSlug, setActiveWorkspaceSlug] = useState<string | null>(null);
  const activeWorkspace = workspaces.find((item) => item.slug === activeWorkspaceSlug) ?? null;
  const billingBanner = billingReturn && (
    !authUser || (activeWorkspace?.id === billingReturn.workspaceId && activeWorkspace.role === "owner")
  ) ? billingReturn.result : null;
  const [authenticated, setAuthenticated] = useState(false);
  const [role, setRole] = useState<DashboardRole | null>(null);
  const isAdmin = role === "admin" && workspace === "live";
  const [demoAvailable, setDemoAvailable] = useState(false);
  const [demoMode, setDemoMode] = useState(false);
  const [appVersion, setAppVersion] = useState("0.6.0");
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [logoutFailed, setLogoutFailed] = useState(false);
  const [usageTelemetryStatus, setUsageTelemetryStatus] = useState<UsageTelemetryStatus | null>(null);
  const [resolvedUserTitle, setResolvedUserTitle] = useState<{ id: string; name: string } | null>(null);
  const [resolvedKeyTitle, setResolvedKeyTitle] = useState<{ id: string; name: string } | null>(null);

  const demoModeRef = useRef(demoMode);
  demoModeRef.current = demoMode;
  const workspaceRef = useRef(workspace);
  workspaceRef.current = workspace;
  const routeRef = useRef(route);
  routeRef.current = route;

  const teamsRequest = useRef(0);
  const setupRequest = useRef(0);
  const settingsRequest = useRef(0);

  const loadTeams = useCallback(() => {
    const request = ++teamsRequest.current;
    api
      .teams()
      .then((res) => { if (request === teamsRequest.current) setTeams(res.teams); })
      .catch(() => {});
  }, []);

  const loadSetup = useCallback((isDemo: boolean, offerOnboarding = true) => {
    const request = ++setupRequest.current;
    api
      .setup()
      .then((res) => {
        if (request !== setupRequest.current) return;
        setSetupData(res);
        if (offerOnboarding && !res.onboarding_completed && !isDemo && res.observed_agents.length === 0) {
          setShowOnboarding(true);
        }
      })
      .catch(() => {});
  }, []);

  const applySettings = useCallback((result: AppSettingsResponse) => {
    setSettingsData(result);
    setAppSettings(result.settings, result.display_exchange_rate);
    setSetupData((setup) => setup ? { ...setup, org_name: result.org_name } : setup);
    setRoute((prev) => {
      if (
        prev.hasExplicitDateRange ||
        prev.startDate ||
        prev.days === result.settings.default_date_range_days
      ) {
        return prev;
      }
      return {
        ...prev,
        days: result.settings.default_date_range_days,
        hasExplicitDateRange: false,
      };
    });
  }, []);

  const loadSettings = useCallback(() => {
    const request = ++settingsRequest.current;
    setSettingsFailed(false);
    api.getSettings()
      .then((result) => { if (request === settingsRequest.current) applySettings(result); })
      .catch(() => { if (request === settingsRequest.current) setSettingsFailed(true); });
  }, [applySettings]);

  // Normalize unknown/legacy URLs on initial load without adding a history entry
  useEffect(() => {
    const canonical = viewUrl(route);
    const current = `${window.location.pathname}${window.location.search}`;
    if (canonical !== current && !new URLSearchParams(window.location.search).has("invite")) {
      window.history.replaceState(null, "", canonical);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Sync browser Back/Forward navigation via popstate
  useEffect(() => {
    const onPopState = () => {
      const targetId = new URLSearchParams(window.location.search).get("workspace_id");
      if (targetId !== sharedWorkspaceId.current) {
        // Re-check membership before restoring a different workspace from browser history.
        window.location.reload();
        return;
      }
      let next = parseRouteFromLocation(
        window.location.pathname,
        window.location.search,
        "live"
      );
      if (authenticated && next.workspace === "demo" && !demoModeRef.current) {
        next = { ...next, ...routeForTab("home"), workspace: "live", agents: [], teams: [] };
        window.history.replaceState(null, "", viewUrl(next));
      }
      const wsChanged = next.workspace !== workspaceRef.current;
      if (wsChanged) {
        setTeams([]);
        setSetupData(null);
        setAppSettings(DEFAULT_APP_SETTINGS);
        setSettingsData(null);
        setShowOnboarding(false);
        setApiWorkspace(next.workspace);
        if (authenticated) {
          loadTeams();
          loadSetup(next.workspace === "demo" || role !== "admin");
          loadSettings();
        }
      }
      setRoute(next);
      setMobileNavOpen(false);
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [authenticated, role, loadSettings, loadSetup, loadTeams]);

  useEffect(() => {
    const dialog = mobileNavRef.current;
    if (!mobileNavOpen || !dialog) return;
    dialog.showModal();
    const desktop = window.matchMedia("(min-width: 768px)");
    const closeOnDesktop = () => {
      if (desktop.matches) setMobileNavOpen(false);
    };
    desktop.addEventListener("change", closeOnDesktop);
    return () => {
      desktop.removeEventListener("change", closeOnDesktop);
      dialog.close();
      mobileNavTriggerRef.current?.focus();
    };
  }, [mobileNavOpen]);

  const navigate = useCallback(
    (patch: Partial<RouteState>, options?: { replace?: boolean; scrollTop?: boolean }) => {
      const prev = routeRef.current;
      const next: RouteState = { ...prev, ...patch };
      routeRef.current = next;
      const nextUrl = viewUrl(next);
      const currentUrl = `${window.location.pathname}${window.location.search}`;
      if (nextUrl !== currentUrl) {
        if (options?.replace) {
          window.history.replaceState(null, "", nextUrl);
        } else {
          window.history.pushState(null, "", nextUrl);
        }
      }
      const viewChanged =
        prev.tab !== next.tab ||
        prev.settingsSection !== next.settingsSection ||
        prev.selectedUser !== next.selectedUser ||
        prev.selectedTool !== next.selectedTool ||
        prev.selectedModel !== next.selectedModel ||
        prev.selectedClient?.agent !== next.selectedClient?.agent ||
        prev.selectedClient?.version !== next.selectedClient?.version ||
        prev.selectedProvider !== next.selectedProvider ||
        prev.selectedKeyId !== next.selectedKeyId;
      if (options?.scrollTop ?? viewChanged) {
        window.scrollTo({ top: 0, behavior: "instant" });
      }
      setRoute(next);
      setMobileNavOpen(false);
    },
    [viewUrl]
  );

  const navigateTab = useCallback((nextTab: Tab) => navigate(routeForTab(nextTab)), [navigate]);

  function settingsTabRoute(section: SettingsTab): RouteState {
    return {
      ...route,
      ...routeForTab(section === "exports" ? "exports" : "settings"),
      settingsSection: section === "exports" || section === "preferences" ? undefined : section,
    };
  }

  const selectNamedWorkspace = useCallback((workspace: WorkspaceSummary, preserveRoute = false) => {
    setApiWorkspaceSlug(workspace.slug);
    setActiveWorkspaceSlug(workspace.slug);
    if (!preserveRoute || sharedWorkspaceId.current !== workspace.id) {
      sharedWorkspaceId.current = null;
      window.localStorage.setItem("metis_workspace_slug", workspace.slug);
    }
    setRole(workspace.role === "viewer" ? "viewer" : "admin");
    setTeams([]);
    setSetupData(null);
    setSettingsData(null);
    setShowOnboarding(false);
    setAppSettings(DEFAULT_APP_SETTINGS);
    if (!preserveRoute) {
      setBillingReturn((current) => current?.workspaceId === workspace.id ? current : null);
      setApiWorkspace("live");
      window.localStorage.setItem("metis_workspace", "live");
      navigate({
        workspace: "live",
        teams: [],
        agents: [],
        selectedUser: null,
        selectedTool: null,
        selectedModel: null,
        selectedClient: null,
        selectedProvider: null,
        selectedKeyId: null,
        exportDeveloper: undefined,
        changesEntityType: undefined,
        changesEntityId: undefined,
      }, { replace: true });
    }
    loadTeams();
    loadSetup((preserveRoute && workspaceRef.current === "demo") || workspace.role === "viewer");
    loadSettings();
  }, [loadSettings, loadSetup, loadTeams, navigate]);

  function handleWorkspacesChanged(nextList: WorkspaceSummary[], selectSlug?: string) {
    setWorkspaces(nextList);
    const selected = nextList.find((item) => item.slug === selectSlug);
    if (selected) selectNamedWorkspace(selected);
  }

  function handleWorkspaceDeleted(id: string) {
    const remaining = workspaces.filter((item) => item.id !== id);
    setWorkspaces(remaining);
    if (activeWorkspace?.id !== id) return;
    navigateTab("home");
    if (remaining[0]) {
      selectNamedWorkspace(remaining[0]);
    } else {
      ++teamsRequest.current;
      ++setupRequest.current;
      ++settingsRequest.current;
      setApiWorkspaceSlug(null);
      window.localStorage.removeItem("metis_workspace_slug");
      setActiveWorkspaceSlug(null);
      setRole("viewer");
      setTeams([]);
      setSetupData(null);
      setSettingsData(null);
      setAppSettings(DEFAULT_APP_SETTINGS);
    }
  }

  const getUserHref = useCallback(
    (userIdentifier: string) =>
      viewUrl({
        ...route,
        selectedUser: userIdentifier,
        selectedTool: null,
        selectedModel: null,
        selectedClient: null,
      }),
    [route, viewUrl]
  );
  const selectUser = useCallback(
    (userIdentifier: string) =>
      navigate({
        selectedUser: userIdentifier,
        selectedTool: null,
        selectedModel: null,
        selectedClient: null,
      }),
    [navigate]
  );
  const getToolHref = useCallback(
    (name: string) => viewUrl({ ...route, selectedTool: name }),
    [route, viewUrl]
  );
  const selectTool = useCallback(
    (toolName: string) =>
      navigate({
        selectedUser: null,
        selectedTool: toolName,
        selectedModel: null,
        selectedClient: null,
      }),
    [navigate]
  );
  const getModelHref = useCallback(
    (name: string) => viewUrl({ ...route, selectedModel: name }),
    [route, viewUrl]
  );
  const selectModel = useCallback(
    (modelName: string) =>
      navigate({
        selectedUser: null,
        selectedTool: null,
        selectedModel: modelName,
        selectedClient: null,
      }),
    [navigate]
  );
  const getClientHref = useCallback(
    (agent: string, version: string) =>
      viewUrl({ ...route, selectedClient: { agent, version } }),
    [route, viewUrl]
  );
  const selectClient = useCallback(
    (agentType: string, clientVersion: string) =>
      navigate({
        selectedUser: null,
        selectedTool: null,
        selectedModel: null,
        selectedClient: { agent: agentType, version: clientVersion },
      }),
    [navigate]
  );

  const availableAgents = useMemo<ProviderOption[]>(() => {
    const observedSet = new Set<string>(setupData?.observed_agents ?? []);
    const knownSet = new Set<string>([
      ...(setupData?.enabled_agents ?? []),
      ...(setupData?.observed_agents ?? []),
    ]);
    const ordered: ProviderOption[] = [];
    for (const def of AGENT_CATALOG) {
      if (knownSet.has(def.id)) {
        ordered.push({ id: def.id, label: def.name, observed: observedSet.has(def.id) });
        knownSet.delete(def.id);
      }
    }
    for (const extra of knownSet) {
      ordered.push({
        id: extra,
        label: isAgentId(extra) ? AGENT_BY_ID[extra].name : extra,
        observed: observedSet.has(extra),
      });
    }
    return ordered;
  }, [setupData?.enabled_agents, setupData?.observed_agents]);

  const handleWorkspaceChange = (next: WorkspaceMode, destination?: Tab) => {
    if (next === workspace) return;
    sharedWorkspaceId.current = null;
    setTeams([]);
    setSetupData(null);
    setAppSettings(DEFAULT_APP_SETTINGS);
    setSettingsData(null);
    setShowOnboarding(false);
    setApiWorkspace(next);
    window.localStorage.setItem("metis_workspace", next);
    navigate(
      {
        workspace: next,
        exportReport: route.exportReport === "developer" ? undefined : route.exportReport,
        exportDeveloper: undefined,
        teams: [],
        agents: [],
        selectedUser: null,
        selectedTool: null,
        selectedModel: null,
        selectedClient: null,
        selectedProvider: null,
        selectedKeyId: null,
        changesEntityType: undefined,
        changesEntityId: undefined,
        ...(destination ? routeForTab(destination) : {}),
      },
      { replace: true }
    );
    if (next === "live" && authUser && !activeWorkspace) return;
    loadTeams();
    loadSetup(next === "demo" || role !== "admin");
    loadSettings();
  };

  const changeDemoVisibility = (visible: boolean) => {
    setDemoHidden(authUser?.id ?? null, role, !visible);
    demoModeRef.current = visible;
    setDemoMode(visible);
    if (!visible && workspace === "demo") handleWorkspaceChange("live", "profile");
  };

  const checkAuth = useCallback(() => {
    setAuthChecked(false);
    setAuthError(false);
    api
      .authStatus()
      .then(async (res) => {
        const available = Boolean(res.demo_mode);
        const isDemo = available && !isDemoHidden(res.user?.id ?? null, res.role);
        setDemoAvailable(available);
        demoModeRef.current = isDemo;
        setAuthMode(res.auth_mode);
        setOidcEnabled(Boolean(res.oidc_enabled));
        setOidcProviderName(res.oidc_provider_name || "Google");
        setPasswordEnabled(res.password_enabled ?? res.auth_mode === "password");
        setPublicSignupEnabled(Boolean(res.public_signup_enabled));
        setBillingEnabled(Boolean(res.billing_enabled));
        setAuthUser(res.user ?? null);
        setAuthenticated(res.authenticated);
        setRole(res.role);
        setDemoMode(isDemo);
        if (res.authenticated) {
          setOidcError(null);
        }
        const activeMode = !res.authenticated || isDemo ? workspaceRef.current : "live";
        if (activeMode !== workspaceRef.current) {
          workspaceRef.current = activeMode;
          setApiWorkspace(activeMode);
          window.localStorage.setItem("metis_workspace", activeMode);
          navigate({ ...routeForTab("home"), workspace: activeMode, agents: [], teams: [] }, { replace: true });
        }
        if (res.version) setAppVersion(res.version);
        if (res.authenticated && res.user) {
          const url = new URL(window.location.href);
          const invite = url.searchParams.get("invite") ?? sessionStorage.getItem("metis_pending_invite");
          let invitation: Awaited<ReturnType<typeof api.acceptWorkspaceInvitation>> | null = null;
          if (invite) {
            try {
              invitation = await api.acceptWorkspaceInvitation(invite);
              setInviteError(null);
            } catch (err) {
              setInviteError(
                err instanceof ApiError
                  ? err.message
                  : "Could not accept the workspace invitation."
              );
            } finally {
              sessionStorage.removeItem("metis_pending_invite");
              url.searchParams.delete("invite");
              window.history.replaceState(null, "", url.pathname + url.search);
            }
          }
          const result = await api.workspaces();
          setWorkspaces(result.workspaces);
          const saved = invitation?.workspace.slug ?? window.localStorage.getItem("metis_workspace_slug");
          const checkoutWorkspace = checkoutReturnWorkspace(result.workspaces, billingReturnRef.current?.workspaceId);
          const requestedId = invitation || billingReturnRef.current ? null : sharedWorkspaceId.current;
          const linked = result.workspaces.find((item) => item.id === requestedId);
          sharedWorkspaceId.current = linked?.id ?? null;
          if (requestedId && !linked) {
            setInviteError("You do not have access to the workspace in this link.");
            navigate({ ...routeForTab("home"), teams: [], agents: [], startDate: undefined, endDate: undefined, days: 30 }, { replace: true });
          }
          const chosen = checkoutWorkspace ?? linked ?? result.workspaces.find((workspace) => workspace.slug === saved)
            ?? result.workspaces[0];
          if (billingReturnRef.current && !checkoutWorkspace) {
            setBillingReturn(null);
            navigate({ tab: "settings", settingsSection: undefined }, { replace: true });
          }
          if (chosen) selectNamedWorkspace(chosen, !invitation);
          else {
            setApiWorkspaceSlug(null);
            setActiveWorkspaceSlug(null);
            window.localStorage.removeItem("metis_workspace_slug");
            setRole("viewer");
          }
          setAuthChecked(true);
          return;
        }
        if (res.authenticated) {
          // Password sessions can only access the deployment's default workspace.
          const target = sharedWorkspaceId.current;
          if (target || res.auth_mode === "hybrid") {
            const { workspaces } = await api.workspaces();
            sharedWorkspaceId.current = workspaces[0]?.id ?? null;
          }
          if (target && target !== sharedWorkspaceId.current) {
            setInviteError("Sign in with a workspace account to open this report.");
            navigate({ ...routeForTab("home"), agents: [], teams: [], startDate: "", endDate: "", days: 30 }, { replace: true });
          }
          loadTeams();
          loadSetup(activeMode === "demo" || res.role !== "admin");
          loadSettings();
        }
        setAuthChecked(true);
      })
      .catch(() => {
        setAuthenticated(false);
        setRole(null);
        setAuthError(true);
        setSettingsFailed(true);
        setAuthChecked(true);
      });
  }, [loadSettings, loadSetup, loadTeams, navigate, selectNamedWorkspace]);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  useEffect(() => {
    if (!authenticated || !isAdmin) {
      setUsageTelemetryStatus(null);
      return;
    }
    const controller = new AbortController();
    api
      .usageTelemetry(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setUsageTelemetryStatus(res);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [authenticated, isAdmin, activeWorkspaceSlug]);

  const refreshCurrentUserAccess = useCallback(async () => {
    try {
      const result = await api.workspaces();
      setWorkspaces(result.workspaces);
      const current = result.workspaces.find((item) => item.slug === activeWorkspaceSlug);
      if (current) {
        setRole(current.role === "viewer" ? "viewer" : "admin");
        if (current.role === "viewer") {
          setShowOnboarding(false);
          navigateTab("home");
        }
        return;
      }
      const next = result.workspaces[0];
      if (next) {
        navigateTab("home");
        selectNamedWorkspace(next);
      } else {
        ++teamsRequest.current;
        ++setupRequest.current;
        ++settingsRequest.current;
        setApiWorkspaceSlug(null);
        window.localStorage.removeItem("metis_workspace_slug");
        setActiveWorkspaceSlug(null);
        setRole("viewer");
        setTeams([]);
        setSetupData(null);
        setSettingsData(null);
        setAppSettings(DEFAULT_APP_SETTINGS);
        navigateTab("home");
      }
    } catch {
      checkAuth();
    }
  }, [activeWorkspaceSlug, checkAuth, navigateTab, selectNamedWorkspace]);

  const clearSession = useCallback(() => {
    ++teamsRequest.current;
    ++setupRequest.current;
    ++settingsRequest.current;
    setTeams([]);
    setSettingsData(null);
    setSetupData(null);
    setShowOnboarding(false);
    setAppSettings(DEFAULT_APP_SETTINGS);
    setPassword("");
    setAuthUser(null);
    setBillingReturn(null);
    setWorkspaces([]);
    setActiveWorkspaceSlug(null);
    setApiWorkspaceSlug(null);
    window.localStorage.removeItem("metis_workspace_slug");
    setRole(null);
    setAuthenticated(false);
    setDemoAvailable(false);
    setDemoMode(false);
    navigateTab("home");
  }, [navigateTab]);

  useEffect(() => onSessionExpired(clearSession), [clearSession]);

  useEffect(() => () => {
    if (linkCopyTimerRef.current !== null) {
      window.clearTimeout(linkCopyTimerRef.current);
    }
  }, []);

  const selectedUserName =
    route.selectedUser && resolvedUserTitle?.id === route.selectedUser
      ? resolvedUserTitle.name
      : null;
  const selectedKeyName =
    route.selectedKeyId && resolvedKeyTitle?.id === route.selectedKeyId
      ? resolvedKeyTitle.name
      : null;

  const handleUserProfileName = useCallback((name: string) => {
    const userId = routeRef.current.selectedUser;
    if (!userId) return;
    setResolvedUserTitle((prev) =>
      prev?.id === userId && prev.name === name ? prev : { id: userId, name }
    );
  }, []);

  const handleSelectedKeyNameChange = useCallback((name: string | null) => {
    const keyId = routeRef.current.selectedKeyId;
    setResolvedKeyTitle((prev) => {
      if (!keyId || !name) return null;
      if (prev?.id === keyId && prev.name === name) return prev;
      return { id: keyId, name };
    });
  }, []);

  // Keep document.title in sync with every route
  useEffect(() => {
    document.title = resolvePageTitle(route, {
      authenticated,
      selectedUserName,
      selectedKeyName,
    });
  }, [authenticated, route, selectedUserName, selectedKeyName]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginError(null);
    setOidcError(null);
    try {
      const session = await api.login(password);
      setAuthenticated(session.authenticated);
      setRole(session.role);
      setLogoutFailed(false);
      if (session.authenticated) checkAuth();
    } catch (error) {
      setLoginError(error instanceof ApiError && error.status === 401
        ? "Invalid password."
        : error instanceof ApiError && error.status === 429
          ? "Too many sign-in attempts. Try again shortly."
          : "Could not sign in. Try again.");
    } finally {
      setPassword("");
    }
  };

  const handleLogout = async () => {
    setLogoutFailed(false);
    try {
      await api.logout();
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) {
        setLogoutFailed(true);
      }
    } finally {
      clearSession();
    }
  };

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-slate-500">
        Loading {PRODUCT_NAME}…
      </div>
    );
  }

  if (authError) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 p-4">
        <div className="w-full max-w-sm rounded-2xl border border-slate-800 bg-slate-900 p-6 text-center shadow-xl">
          <div className="flex items-center justify-center gap-2 text-white">
            <Shield className="h-5 w-5 text-indigo-400" aria-hidden="true" />
            <h1 className="text-lg font-semibold">Unable to reach {PRODUCT_NAME}</h1>
          </div>
          <p className="mt-2 text-xs text-slate-400" role="alert">
            Could not connect to the application server. Check that the server is running and try again.
          </p>
          <button
            type="button"
            onClick={checkAuth}
            className="mt-4 w-full rounded-lg bg-indigo-600 py-2 text-sm font-medium text-white hover:bg-indigo-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
          >
            Retry
          </button>
        </div>
      </main>
    );
  }

  if (!authenticated) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 p-4">
        <div className="w-full max-w-sm rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-xl">
          <div className="flex items-center gap-2 text-white">
            <Shield className="h-5 w-5 text-indigo-400" aria-hidden="true" />
            <h1 className="text-lg font-semibold">{PRODUCT_NAME}</h1>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Sign in to view AI coding agent analytics.
          </p>
          {oidcError && (
            <p
              role="alert"
              className="mt-3 rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-300"
            >
              {oidcError}
            </p>
          )}
          {oidcEnabled && (
            <a
              href={`/api/v1/auth/oidc/start?redirect_to=${encodeURIComponent(
                billingReturn ? `/settings/workspace?${new URLSearchParams({
                  billing: billingReturn.result,
                  ...(billingReturn.workspaceId ? { billing_workspace: billingReturn.workspaceId } : {}),
                })}` : buildSharePath(route, sharedWorkspaceId.current)
              )}`}
              onClick={(event) => {
                if (!billingReturn) {
                  const report = buildSharePath(route, sharedWorkspaceId.current);
                  event.currentTarget.href = "/api/v1/auth/oidc/start?redirect_to=" +
                    encodeURIComponent(reportReturnPath(report, sessionStorage));
                }
                setOidcError(null);
                const invite = new URLSearchParams(window.location.search).get("invite");
                if (invite) sessionStorage.setItem("metis_pending_invite", invite);
              }}
              className="mt-4 flex w-full items-center justify-center gap-2 rounded-lg border border-slate-700 bg-slate-800 py-2 text-sm font-medium text-white transition hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
            >
              Continue with {oidcProviderName}
            </a>
          )}
          {oidcEnabled && passwordEnabled && (
            <div className="my-4 flex items-center gap-3 text-[11px] text-slate-500">
              <div className="h-px flex-1 bg-slate-800" />
              <span>or</span>
              <div className="h-px flex-1 bg-slate-800" />
            </div>
          )}
          {passwordEnabled && (
            <form onSubmit={handleLogin}>
              <label
                htmlFor="admin-password"
                className="mt-3 block text-xs font-medium text-slate-300"
              >
                Password
              </label>
              <input
                id="admin-password"
                type="password"
                required
                autoComplete="current-password"
                placeholder="Enter password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-invalid={Boolean(loginError)}
                aria-describedby={loginError ? "login-error" : undefined}
                className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-white placeholder:text-slate-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500"
              />
              {loginError && (
                <p id="login-error" role="alert" className="mt-2 text-xs text-rose-400">
                  {loginError}
                </p>
              )}
              <button
                type="submit"
                className="mt-4 w-full rounded-lg bg-indigo-600 py-2 text-sm font-medium text-white hover:bg-indigo-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
              >
                Sign In
              </button>
            </form>
          )}
          {logoutFailed && (
            <p role="alert" className="mt-3 text-xs text-rose-400">
              Sign-out could not be confirmed.{" "}
              <button type="button" onClick={handleLogout} className="underline">Retry sign out</button>
            </p>
          )}
        </div>
      </main>
    );
  }

  const exportReport: ReportSection | undefined = selectedUser
    ? "developer"
    : selectedTool || selectedModel || selectedClient || selectedProvider ? undefined
    : tab === "changes" || tab === "captures" ? tab : INSIGHT_PAGES.find((item) => item.id === tab)?.id;
  const exportRoute: RouteState = {
    ...route,
    ...routeForTab("exports"),
    exportReport,
    exportDeveloper: selectedUser ?? undefined,
  };
  const canExportReports = isAdmin || workspace === "demo";
  const hasWorkspace = !(authUser && workspace === "live" && workspaces.length === 0);
  const workspaceName = workspace === "demo"
    ? setupData?.org_name || "Demo workspace"
    : activeWorkspace?.name || setupData?.org_name || settingsData?.org_name || "Live workspace";
  const refreshPage = () => {
    if (!hasWorkspace) {
      checkAuth();
      return;
    }
    setReportRefresh((value) => value + 1);
    if (tab !== "setup") loadSetup(workspace === "demo" || !isAdmin, false);
    if ((usesReportCalendar && tab !== "telemetry") || tab === "exports") loadTeams();
    if (tab === "settings") loadSettings();
  };
  const demoSettings = tab === "settings" && workspace === "demo";
  const adminRoute = !selectedProvider && !demoSettings && (
    (tab === "exports" && !canExportReports) || tab === "changes" || tab === "captures" || tab === "system"
    || ADMIN_NAV_ITEMS.some((item) => item.id === tab)
  );
  const usesReportCalendar = !["setup", "keys", "settings", "profile", "exports"].includes(tab)
    || Boolean(selectedUser || selectedTool || selectedModel || selectedClient);
  const reportCalendarKey = usesReportCalendar ? `${appSettings.timezone}:${startDate ? "" : today}` : "";
  const showHeaderFilters = hasWorkspace && (usesReportCalendar || tab === "exports");
  const canFilterProviders =
    showHeaderFilters &&
    tab !== "telemetry" &&
    !selectedClient &&
    Boolean(selectedUser || selectedTool || selectedModel || (tab !== "changes" && tab !== "system"));
  const canFilterTeams =
    showHeaderFilters &&
    !selectedUser &&
    tab !== "changes" &&
    tab !== "system" &&
    tab !== "telemetry";
  const activeFilterChips = getActiveFilterChips(route, {
    includeProviders: canFilterProviders,
    includeTeams: canFilterTeams,
    includeDateRange: showHeaderFilters,
    dateRangeLabel:
      startDate && endDate ? formatDateRangeLabel({ days, startDate, endDate }) : undefined,
  });
  const hasActiveReportFilters =
    activeFilterChips.length > 0 || days !== appSettings.default_date_range_days;
  const clearReportFilters = () =>
    navigate(clearAllHeaderFilters(appSettings.default_date_range_days), { replace: true });
  const openAgentSetup = () => navigateTab("setup");

  const handleCopyLink = async () => {
    if (linkCopyTimerRef.current !== null) {
      window.clearTimeout(linkCopyTimerRef.current);
      linkCopyTimerRef.current = null;
    }
    const canonicalUrl = buildShareUrl(window.location.origin, route, activeWorkspace?.id ?? sharedWorkspaceId.current);
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard API unavailable");
      }
      await navigator.clipboard.writeText(canonicalUrl);
      setLinkCopyState("copied");
      linkCopyTimerRef.current = window.setTimeout(() => {
        setLinkCopyState("idle");
        linkCopyTimerRef.current = null;
      }, 1500);
    } catch {
      setLinkCopyState("failed");
      linkCopyTimerRef.current = window.setTimeout(() => {
        setLinkCopyState("idle");
        linkCopyTimerRef.current = null;
      }, 2000);
    }
  };

  const renderNavList = (items: readonly NavItem[], labelId: string) => (
    <ul aria-labelledby={labelId} className="space-y-1">
      {items.map(({ id, label, icon: Icon }) => {
        const isDetail = Boolean(selectedUser || selectedTool || selectedModel || selectedClient || selectedProvider || selectedKeyId);
        const isExactPage = tab === id && !isDetail;
        const highlighted = tab === id || (id === "settings" && tab === "exports");
        const href = viewUrl({ ...route, ...routeForTab(id) });
        return (
          <li key={id}>
            <a
              href={href}
              aria-current={isExactPage ? "page" : undefined}
              onClick={(e) => {
                if (isPlainLeftClick(e)) {
                  e.preventDefault();
                  navigateTab(id);
                }
              }}
              className={`relative flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400 ${
                highlighted
                  ? "bg-indigo-600 font-semibold text-white"
                  : "font-medium text-slate-300 hover:bg-slate-800 hover:text-white"
              }`}
            >
              {highlighted && (
                <span
                  aria-hidden="true"
                  className="absolute inset-y-1.5 left-0 w-1 rounded-r-full bg-white"
                />
              )}
              <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{t(`nav.${id}`, { defaultValue: label })}</span>
            </a>
          </li>
        );
      })}
    </ul>
  );

  const renderSidebar = (surface: "desktop" | "mobile") => (
    <>
      <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
        <a
          href={viewUrl({ ...route, ...routeForTab("home") })}
          onClick={(e) => {
            if (isPlainLeftClick(e)) {
              e.preventDefault();
              navigateTab("home");
            }
          }}
          className="flex items-center gap-2.5 rounded-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
        >
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
            <Shield className="h-4 w-4" aria-hidden="true" />
          </div>
          <div>
            <div className="text-sm font-semibold text-white">{PRODUCT_NAME}</div>
            <div className="text-[11px] text-slate-400">AI Coding Agent Analytics</div>
          </div>
        </a>
        <button
          type="button"
          onClick={() => setMobileNavOpen(false)}
          aria-label="Close navigation menu"
          className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white focus-visible:outline-2 focus-visible:outline-indigo-400 md:hidden"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <nav className="flex flex-1 flex-col gap-5 p-3" aria-label="Primary">
        <div className="space-y-5">
          <div>
            <div
              id={`nav-group-overview-${surface}`}
              className="mb-1.5 px-3 text-[10px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Overview
            </div>
            {renderNavList(isAdmin ? OVERVIEW_NAV_ITEMS : OVERVIEW_NAV_ITEMS.filter(({ id }) => id !== "changes"), `nav-group-overview-${surface}`)}
          </div>

          <div>
            <div
              id={`nav-group-insights-${surface}`}
              className="mb-1.5 px-3 text-[10px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Insights
            </div>
            {renderNavList(
              isAdmin && setupData?.privacy_mode === "full_capture"
                ? [...INSIGHT_PAGES, CAPTURES_NAV_ITEM]
                : INSIGHT_PAGES,
              `nav-group-insights-${surface}`
            )}
          </div>
          <div>
            <div
              id={`nav-group-health-${surface}`}
              className="mb-1.5 px-3 text-[10px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Health
            </div>
            {renderNavList(isAdmin ? HEALTH_NAV_ITEMS : HEALTH_NAV_ITEMS.filter(({ id }) => id !== "system"), `nav-group-health-${surface}`)}
          </div>
        </div>

        {isAdmin && <div className="mt-auto border-t border-slate-800 pt-3">
          <div
            id={`nav-group-admin-${surface}`}
            className="mb-1.5 px-3 text-[10px] font-semibold uppercase tracking-wider text-slate-500"
          >
            Admin
          </div>
          {renderNavList(ADMIN_NAV_ITEMS, `nav-group-admin-${surface}`)}
        </div>}
        {workspace === "demo" && (
          <a
            href={viewUrl(settingsTabRoute("workspace"))}
            aria-current={demoSettings ? "page" : undefined}
            onClick={(event) => {
              if (!isPlainLeftClick(event)) return;
              event.preventDefault();
              navigate(settingsTabRoute("workspace"));
            }}
            className="mt-auto flex items-center gap-2 rounded-lg border-t border-slate-800 px-3 py-2 text-sm text-slate-300 hover:bg-slate-800 hover:text-white focus-visible:outline-2 focus-visible:outline-indigo-400"
          >
            <SlidersHorizontal className="h-4 w-4" aria-hidden="true" />
            Demo Settings
          </a>
        )}
      </nav>

      {/* Account, Workspace & Appearance Footer Group */}
      <div className="border-t border-slate-800 px-3 py-3 text-[11px] text-slate-400 space-y-2.5">
        {(demoMode || workspaces.length > 1) ? (
          <div className="px-1">
            <label
              htmlFor={`ws-select-${surface}`}
              className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400"
            >
              <span>Workspace</span>
              <InfoTooltip tooltipKey="workspace_switcher" />
            </label>
            <select
              id={`ws-select-${surface}`}
              value={workspace === "demo" ? "demo" : activeWorkspaceSlug || workspaces[0]?.slug || "live"}
              onChange={(e) => {
                const slug = e.target.value;
                const selected = workspaces.find((ws) => ws.slug === slug);
                if (slug === "demo") handleWorkspaceChange("demo");
                else if (selected) selectNamedWorkspace(selected);
                else handleWorkspaceChange("live");
              }}
              className="w-full rounded-lg border border-slate-700 bg-slate-800 px-2 py-1.5 text-xs text-slate-100 focus-visible:outline-2 focus-visible:outline-indigo-400"
            >
              {workspaces.length === 0 && <option value="live">Live Workspace</option>}
              {workspaces.map((ws) => (
                <option key={ws.id} value={ws.slug}>
                  {ws.name} ({ws.role})
                </option>
              ))}
              {demoMode && <option value="demo">Acme Corp (Demo)</option>}
            </select>
          </div>
        ) : workspaces.length === 1 ? (
          (() => {
            const singleWs = activeWorkspace ?? workspaces[0];
            return (
              <div className="px-1">
                <div className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  <span>Workspace</span>
                  <InfoTooltip tooltipKey="workspace_switcher" />
                </div>
                <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-800/60 px-2.5 py-1.5 text-xs text-slate-100">
                  <span className="truncate font-medium" title={singleWs.name}>
                    {singleWs.name}
                  </span>
                  <span className="shrink-0 rounded bg-slate-700/80 px-1.5 py-0.5 text-[10px] font-medium capitalize text-slate-200">
                    {singleWs.role}
                  </span>
                </div>
              </div>
            );
          })()
        ) : null}

        {(authUser || authMode !== "none" || demoAvailable) && (
          <div className="flex items-center gap-1.5">
            <a
              href={viewUrl({ ...route, ...routeForTab("profile") })}
              aria-current={tab === "profile" ? "page" : undefined}
              onClick={(e) => {
                if (isPlainLeftClick(e)) {
                  e.preventDefault();
                  navigateTab("profile");
                }
              }}
              className={`flex min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2 py-1.5 transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400 ${
                tab === "profile"
                  ? "bg-indigo-600 text-white"
                  : "text-slate-200 hover:bg-slate-800 hover:text-white"
              }`}
              title="View profile"
            >
              <span
                aria-hidden="true"
                className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${
                  tab === "profile"
                    ? "bg-white/20 text-white"
                    : "bg-indigo-600/80 text-white"
                }`}
              >
                {(authUser?.display_name || (isAdmin ? "AD" : "VW"))
                  .trim()
                  .split(/\s+/)
                  .slice(0, 2)
                  .map((p) => p[0])
                  .join("")
                  .toUpperCase()}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-xs font-medium leading-tight">
                  {authUser?.display_name || (authMode === "none" ? "Local Profile" : isAdmin ? "Administrator" : "Viewer")}
                </span>
                {authUser?.email && (
                  <span
                    className={`block truncate text-[10px] leading-tight ${
                      tab === "profile" ? "text-indigo-100" : "text-slate-400"
                    }`}
                  >
                    {authUser.email}
                  </span>
                )}
              </span>
            </a>

            {authMode !== "none" && (
              <button
                type="button"
                onClick={handleLogout}
                aria-label="Sign out"
                title="Sign out"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-800 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
              >
                <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
        )}

        <SidebarThemeSwitcher />
      </div>

      {/* System Status Footer Group */}
      <div className="border-t border-slate-800 px-4 py-3 text-[11px] text-slate-400">
        <div className="flex items-center justify-between">
          <span>Zero-proxy OTLP/HTTP</span>
          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
            v{appVersion}
          </span>
        </div>
        {setupData && <div className={setupData.privacy_mode === "full_capture" ? "text-indigo-400" : "text-emerald-400"}>
          {setupData.privacy_mode === "full_capture" ? "Content capture on" : "Metadata only"}
        </div>}
        {sourceUrl && (
          <a href={sourceUrl} className="mt-1 inline-block underline underline-offset-2 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400">
            Source code
          </a>
        )}
      </div>
    </>
  );

  return (
    <div className="metis-app-root flex min-h-screen bg-slate-50">
      <a href="#main-content" className="skip-link visually-hidden">
        Skip to main content
      </a>

      {/* Desktop Sidebar */}
      <aside className="metis-sidebar sticky top-0 hidden h-dvh w-60 shrink-0 flex-col overflow-y-auto bg-slate-900 text-slate-200 md:flex">
        {renderSidebar("desktop")}
      </aside>

      <dialog
        ref={mobileNavRef}
        id="primary-sidebar"
        aria-label="Navigation menu"
        onCancel={(event) => {
          event.preventDefault();
          setMobileNavOpen(false);
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) setMobileNavOpen(false);
        }}
        className="fixed inset-0 m-0 h-dvh max-h-none w-full max-w-none bg-transparent p-0 backdrop:bg-slate-950/50 backdrop:backdrop-blur-[1px] md:hidden"
      >
        {mobileNavOpen && (
          <aside className="metis-sidebar flex h-dvh w-64 max-w-[80vw] flex-col overflow-y-auto bg-slate-900 text-slate-200 shadow-2xl">
            {renderSidebar("mobile")}
          </aside>
        )}
      </dialog>

      {/* Main Content */}
      <div className="metis-main-shell flex min-w-0 flex-1 flex-col overflow-x-hidden">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              ref={mobileNavTriggerRef}
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation menu"
              aria-expanded={mobileNavOpen}
              aria-controls="primary-sidebar"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 md:hidden"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>

            {hasWorkspace && <span className="truncate text-sm font-semibold text-slate-900" title={workspaceName}>{workspaceName}</span>}
            {workspace === "demo" && (
              <span className="shrink-0 rounded-md bg-indigo-50 px-2 py-1 text-xs font-medium text-indigo-700">
                Sample data
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {showHeaderFilters && (
              <>
                {canFilterProviders && availableAgents.length > 0 && (
                  <div className="inline-flex items-center gap-1">
                    <ProviderMultiSelect
                      options={availableAgents}
                      selected={selectedAgents}
                      onChange={(nextAgents) => navigate({ agents: nextAgents }, { replace: true })}
                    />
                    <InfoTooltip tooltipKey="provider_filter" />
                  </div>
                )}
                {canFilterTeams && (
                  <div className="inline-flex items-center gap-1">
                    <TeamMultiSelect
                      teams={teams}
                      selected={selectedTeams}
                      onChange={(nextTeams) => navigate({ teams: nextTeams }, { replace: true })}
                    />
                    <InfoTooltip tooltipKey="team_filter" />
                  </div>
                )}
                <div className="inline-flex items-center gap-1">
                  <DateRangePicker
                    value={{ days, startDate, endDate }}
                    today={today}
                    defaultDays={appSettings.default_date_range_days}
                    onChange={(nextRange) =>
                      navigate(
                        {
                          days: nextRange.days,
                          startDate: nextRange.startDate,
                          endDate: nextRange.endDate,
                          hasExplicitDateRange: true,
                        },
                        { replace: true }
                      )
                    }
                  />
                  <InfoTooltip tooltipKey="date_range_filter" />
                </div>
                {tab === "adoption" && !selectedUser && !selectedTool && !selectedModel && !selectedClient && (
                  <div className="inline-flex items-center gap-1">
                    <IntervalSelect
                      value={route.adoptionInterval ?? "week"}
                      onChange={(next) => navigate({ adoptionInterval: next }, { replace: true })}
                    />
                    <InfoTooltip tooltipKey="adoption_interval" />
                  </div>
                )}
              </>
            )}
            {hasWorkspace && (
              <div className="flex shrink-0 items-center gap-1.5">
                {canExportReports && exportReport && tab !== "exports" && (
                  <ReportExportLink href={viewUrl(exportRoute)} onNavigate={() => navigate(exportRoute)} />
                )}
                <button
                  type="button"
                  onClick={handleCopyLink}
                  title={getTooltip("copy_link").text}
                  aria-label={
                    linkCopyState === "copied"
                      ? "Copied link to clipboard"
                      : linkCopyState === "failed"
                        ? "Could not copy link"
                        : "Copy link to current view"
                  }
                  className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
                    linkCopyState === "copied"
                      ? "border-emerald-300 bg-emerald-50 text-emerald-700"
                      : linkCopyState === "failed"
                        ? "border-rose-300 bg-rose-50 text-rose-700"
                        : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  {linkCopyState === "copied" ? (
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>
                    {linkCopyState === "copied"
                      ? "Copied"
                      : linkCopyState === "failed"
                        ? "Copy failed"
                        : "Copy link"}
                  </span>
                </button>
                <span className="sr-only" role="status" aria-live="polite">
                  {linkCopyState === "copied"
                    ? "Copied"
                    : linkCopyState === "failed"
                      ? "Could not copy link"
                      : ""}
                </span>
                <button
                  type="button"
                  onClick={refreshPage}
                  title={getTooltip("report_refresh").text}
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  Refresh
                </button>
                <span className="sr-only" role="status">{reportRefresh > 0 ? `Refresh requested (${reportRefresh})` : ""}</span>
              </div>
            )}
          </div>
          {activeFilterChips.length > 0 && (
            <div
              aria-label="Active filters"
              className="flex w-full flex-wrap items-center gap-1.5 border-t border-slate-100 pt-2.5"
            >
              <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500">
                Active filters
                <InfoTooltip tooltipKey="active_filter_chips" />
              </span>
              {activeFilterChips.map((chip) => (
                <span
                  key={chip.id}
                  className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-800"
                >
                  <span className="max-w-[240px] truncate">{chip.label}</span>
                  <button
                    type="button"
                    onClick={() =>
                      navigate(
                        removeFilterChip(route, chip, appSettings.default_date_range_days),
                        { replace: true }
                      )
                    }
                    aria-label={chip.ariaLabel}
                    className="inline-flex h-4 w-4 items-center justify-center rounded-full text-indigo-600 transition hover:bg-indigo-200/70 hover:text-indigo-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-indigo-600"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                </span>
              ))}
              <button
                type="button"
                onClick={() =>
                  navigate(clearAllHeaderFilters(appSettings.default_date_range_days), { replace: true })
                }
                aria-label="Clear all active filters"
                className="ml-auto rounded-md px-2 py-0.5 text-xs font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              >
                Clear filters
              </button>
            </div>
          )}
        </header>

        {usingFallback && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200 px-4 py-2 text-[11px] text-slate-600 sm:px-6">
            <span>{requestedCurrency} reference rate unavailable · showing USD</span>
            <InfoTooltip tooltipKey="display_currency" />
          </div>
        )}

        <main
          id="main-content"
          tabIndex={-1}
          className="mx-auto w-full max-w-7xl flex-1 p-4 focus:outline-none sm:p-6"
          key={`${workspace}:${activeWorkspaceSlug ?? ""}:${reportCalendarKey}`}
        >
          {isAdmin && (
            <TelemetryNoticeBanner
              status={usageTelemetryStatus}
              onStatusChange={setUsageTelemetryStatus}
            />
          )}
          {inviteError && (
            <div className="mb-4">
              <AlertBanner
                variant="rose"
                action={
                  <button
                    type="button"
                    onClick={() => setInviteError(null)}
                    aria-label="Dismiss workspace error"
                    className="rounded p-1 opacity-70 hover:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-600"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                }
              >
                <span role="alert">{inviteError}</span>
              </AlertBanner>
            </div>
          )}
          <ReportErrorBoundary
            key={JSON.stringify([tab, selectedUser, selectedTool, selectedModel, selectedClient, selectedProvider, selectedKeyId])}
          >
          <Suspense fallback={<p role="status" className="text-sm text-slate-500">Loading page…</p>}>
          <ReportRefreshContext.Provider value={reportRefresh}>
          {authUser && workspace === "live" && workspaces.length === 0 && tab !== "profile" ? (
            publicSignupEnabled ? (
              <WorkspaceAccessSettings
                authUser={authUser}
                billingEnabled={false}
                isDemo={false}
                activeWorkspace={null}
                onWorkspacesChanged={handleWorkspacesChanged}
              />
            ) : (
              <section className="mx-auto max-w-lg rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
                <h1 className="text-base font-semibold text-slate-900">No workspace access</h1>
                <p className="mt-2 text-xs leading-relaxed text-slate-600">
                  Your account ({authUser.email}) is signed in, but you do not belong to any workspace yet.
                  Ask a workspace owner or administrator to send you an invitation link.
                </p>
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <Button variant="primary" onClick={checkAuth}>
                    Refresh access
                  </Button>
                  {authMode !== "none" && (
                    <Button variant="secondary" onClick={handleLogout}>
                      Sign out
                    </Button>
                  )}
                </div>
              </section>
            )
          ) : !isAdmin && adminRoute ? (
            <p role="alert" className="text-sm text-slate-600">This page requires administrator access.</p>
          ) : selectedUser ? (
            <UserDetail
              userIdentifier={selectedUser}
              days={days}
              startDate={startDate}
              endDate={endDate}
              agent={agentParam}
              teams={teams}
              canEdit={isAdmin}
              privacyMode={setupData?.privacy_mode}
              canViewCaptures={isAdmin}
              backLabel={NAV_ITEMS.find((n) => n.id === tab)?.label ?? "Dashboard"}
              historyHref={
                isAdmin
                  ? viewUrl({
                      ...route,
                      ...routeForTab("changes"),
                      changesEntityType: "seat",
                      changesEntityId: selectedUser,
                    })
                  : undefined
              }
              onViewHistory={
                isAdmin
                  ? () =>
                      navigate({
                        ...routeForTab("changes"),
                        changesEntityType: "seat",
                        changesEntityId: selectedUser,
                      })
                  : undefined
              }
              onBack={() => navigate({ selectedUser: null })}
              onTeamsChanged={loadTeams}
              onUserNameLoaded={handleUserProfileName}
            />
          ) : selectedTool ? (
            <ToolDetail
              toolName={selectedTool}
              days={days}
              startDate={startDate}
              endDate={endDate}
              team={teamParam}
              agent={agentParam}
              backLabel={NAV_ITEMS.find((n) => n.id === tab)?.label ?? "Adoption"}
              onBack={() => navigate({ selectedTool: null })}
              onSelectUser={selectUser}
              getUserHref={getUserHref}
            />
          ) : selectedModel ? (
            <ModelDetail
              modelName={selectedModel}
              days={days}
              startDate={startDate}
              endDate={endDate}
              team={teamParam}
              agent={agentParam}
              backLabel={NAV_ITEMS.find((n) => n.id === tab)?.label ?? "Spend"}
              onBack={() => navigate({ selectedModel: null })}
              onSelectUser={selectUser}
              getUserHref={getUserHref}
            />
          ) : selectedClient ? (
            <ClientVersionDetail
              agentType={selectedClient.agent}
              clientVersion={selectedClient.version}
              days={days}
              startDate={startDate}
              endDate={endDate}
              team={teamParam}
              backLabel={NAV_ITEMS.find((n) => n.id === tab)?.label ?? "Reliability"}
              onBack={() => navigate({ selectedClient: null })}
              onSelectUser={selectUser}
              getUserHref={getUserHref}
            />
          ) : selectedProvider ? (
            <ProviderDetail
              providerId={selectedProvider}
              days={days}
              startDate={startDate}
              endDate={endDate}
              setup={setupData}
              setupHref={isAdmin ? viewUrl({ ...route, ...routeForTab("setup") }) : undefined}
              onSetup={() => navigateTab("setup")}
              canManage={isAdmin}
              onBack={() => navigateTab("telemetry")}
              onOpenView={(nextTab, nextAgent) =>
                navigate({
                  tab: nextTab,
                  agents: nextAgent ? [nextAgent] : [],
                  teams: [],
                  selectedProvider: null,
                  selectedUser: null,
                  selectedTool: null,
                  selectedModel: null,
                  selectedClient: null,
                  selectedKeyId: null,
                })
              }
            />
          ) : (
            <>
              {tab === "home" && (
                <HomePage
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  team={teamParam}
                  selectedAgents={selectedAgents}
                  setup={setupData}
                  canConfigure={isAdmin}
                  hasActiveFilters={hasActiveReportFilters}
                  onClearFilters={clearReportFilters}
                  onNavigate={(nextTab) => navigateTab(nextTab)}
                  onRedoOnboarding={() => setShowOnboarding(true)}
                />
              )}
              {tab === "all-insights" && (
                <AllInsightsPage
                  {...analyticsFilters}
                  includeCaptures={isAdmin && setupData?.privacy_mode === "full_capture"}
                  includeSystemHealth={isAdmin}
                  getReportHref={(reportTab) => viewUrl({
                    ...route,
                    ...routeForTab(reportTab),
                    adoptionInterval: reportTab === "adoption" ? "week" : undefined,
                  })}
                  onNavigate={(href) => {
                    const destination = new URL(href, window.location.origin);
                    navigate(parseRouteFromLocation(destination.pathname, destination.search, workspace));
                  }}
                />
              )}
              {tab === "changes" && (
                <ChangesPage
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  entityType={route.changesEntityType}
                  entityId={route.changesEntityId}
                  onClearEntityFilter={() =>
                    navigate({ changesEntityType: undefined, changesEntityId: undefined })
                  }
                  onSelectUser={(userId) => navigate({ selectedUser: userId })}
                />
              )}
              {tab === "seats" && (
                <SeatUtilization
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  team={teamParam}
                  availableTeams={teams}
                  canEdit={isAdmin}
                  agent={agentParam}
                  hasActiveFilters={hasActiveReportFilters}
                  onClearFilters={clearReportFilters}
                  onOpenSetup={openAgentSetup}
                  onTeamsChanged={loadTeams}
                  onSelectUser={selectUser}
                  getUserHref={getUserHref}
                />
              )}
              {tab === "spend" && (
                <SpendTokenBurn
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  team={teamParam}
                  availableTeams={teams}
                  canEdit={isAdmin}
                  hasActiveFilters={hasActiveReportFilters}
                  onClearFilters={clearReportFilters}
                  onOpenSetup={openAgentSetup}
                  onTeamsChanged={loadTeams}
                  agent={agentParam}
                  onSelectUser={selectUser}
                  getUserHref={getUserHref}
                  onSelectModel={selectModel}
                  getModelHref={getModelHref}
                />
              )}
              {tab === "cache" && (
                <CacheEfficiency
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  team={teamParam}
                  agent={agentParam}
                  canConfigure={isAdmin}
                  hasActiveFilters={hasActiveReportFilters}
                  onClearFilters={clearReportFilters}
                  onOpenSetup={openAgentSetup}
                  onSelectUser={selectUser}
                  getUserHref={getUserHref}
                  onSelectModel={selectModel}
                  getModelHref={getModelHref}
                />
              )}
              {tab === "adoption" && (
                <Adoption
                  {...analyticsFilters}
                  interval={route.adoptionInterval ?? "week"}
                  canConfigure={isAdmin}
                  hasActiveFilters={hasActiveReportFilters}
                  onClearFilters={clearReportFilters}
                  onOpenSetup={openAgentSetup}
                  onSelectTool={selectTool}
                  getToolHref={getToolHref}
                />
              )}
              {tab === "productivity" && (
                <div className="space-y-6">
                  <InsightHeading page="productivity" />
                  <InsightSection section="productivity" label="productivity metrics" {...analyticsFilters}>
                    {(data) => (
                      <Productivity
                        {...data}
                        canConfigure={isAdmin}
                        hasActiveFilters={hasActiveReportFilters}
                        onClearFilters={clearReportFilters}
                        onOpenSetup={openAgentSetup}
                      />
                    )}
                  </InsightSection>
                </div>
              )}
              {tab === "mcp" && (
                <div className="space-y-6">
                  <InsightHeading page="mcp" />
                  <InsightSection section="mcp" label="MCP and tool metrics" {...analyticsFilters}>
                    {(data) => (
                      <Mcp
                        {...data}
                        analyticsFilters={analyticsFilters}
                        canConfigure={isAdmin}
                        hasActiveFilters={hasActiveReportFilters}
                        onClearFilters={clearReportFilters}
                        onOpenSetup={openAgentSetup}
                        onSelectTool={selectTool}
                        getToolHref={getToolHref}
                      />
                    )}
                  </InsightSection>
                </div>
              )}
              {tab === "reliability" && (
                <div className="space-y-6">
                  <InsightHeading page="reliability" />
                  <InsightSection section="reliability_overview" label="reliability metrics" {...analyticsFilters}>
                    {(data) => (
                      <Reliability
                        {...data}
                        analyticsFilters={analyticsFilters}
                        canConfigure={isAdmin}
                        hasActiveFilters={hasActiveReportFilters}
                        onClearFilters={clearReportFilters}
                        onOpenSetup={openAgentSetup}
                        onSelectModel={selectModel}
                        getModelHref={getModelHref}
                        onSelectClient={selectClient}
                        getClientHref={getClientHref}
                      />
                    )}
                  </InsightSection>
                </div>
              )}
              {tab === "captures" && (
                <ContentCapturesPage
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  provider={agentParam}
                  team={teamParam}
                  onOpenWorkspaceSettings={() => navigate(settingsTabRoute("workspace"))}
                  onSelectUser={selectUser}
                  getUserHref={getUserHref}
                />
              )}
              {tab === "system" && (
                <SystemHealth
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                />
              )}
              {tab === "keys" && (
                <ApiKeysSettings
                  selectedKeyId={selectedKeyId}
                  onSelectKey={(keyId) => navigate({ selectedKeyId: keyId })}
                  onSelectedKeyNameChange={handleSelectedKeyNameChange}
                  getHistoryHref={(keyPrefix) =>
                    viewUrl({
                      ...route,
                      ...routeForTab("changes"),
                      changesEntityType: "ingest_key",
                      changesEntityId: keyPrefix,
                    })
                  }
                  onViewHistory={(keyPrefix) =>
                    navigate({
                      ...routeForTab("changes"),
                      changesEntityType: "ingest_key",
                      changesEntityId: keyPrefix,
                    })
                  }
                  onKeysChanged={() => loadSetup(workspace === "demo" || !isAdmin)}
                />
              )}
              {tab === "setup" && (
                <SetupPage
                  onSetupChanged={setSetupData}
                  onRedoOnboarding={() => setShowOnboarding(true)}
                  onOpenApiKeys={() => navigateTab("keys")}
                  onInspectProvider={(providerId) => navigate({ tab: "telemetry", selectedProvider: providerId })}
                  telemetryHref={viewUrl({ ...route, tab: "telemetry" })}
                  onTelemetry={() => navigateTab("telemetry")}
                />
              )}
              {tab === "telemetry" && (
                <ProviderOverview
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  canManageCollectors={isAdmin}
                  setupHref={isAdmin ? viewUrl({ ...route, tab: "setup" }) : undefined}
                  onSetup={() => navigateTab("setup")}
                  providerHref={(id) => viewUrl({ ...route, tab: "telemetry", selectedProvider: id })}
                  onProvider={(id) => navigate({ tab: "telemetry", selectedProvider: id })}
                  onOpenView={(nextTab, id) => navigate({ tab: nextTab, agents: [id], teams: [] })}
                />
              )}
              {tab === "profile" && (
                <ProfilePage
                  onLogout={handleLogout}
                  onProfileUpdated={(updated) => setAuthUser(updated)}
                  demoPreference={demoAvailable ? <DemoWorkspacePreference visible={demoMode} onChange={changeDemoVisibility} /> : undefined}
                />
              )}
              {(tab === "settings" || tab === "exports") && (
                <SettingsLayout
                  current={settingsTab}
                  demo={workspace === "demo"}
                  links={SETTINGS_TABS.filter(({ id }) => isAdmin || id === "exports" || (workspace === "demo" && id === "workspace"))
                    .map(({ id, label }) => ({ id, label, href: viewUrl(settingsTabRoute(id)) }))}
                  onNavigate={(section) => navigate(settingsTabRoute(section))}
                >
                  <ReportErrorBoundary key={settingsTab}>
                  <Suspense fallback={<p role="status" className="text-sm text-slate-500">Loading settings…</p>}>
                  {demoSettings && (
                    <DemoWorkspacePreference visible={demoMode} onChange={changeDemoVisibility} />
                  )}
                  {tab === "settings" && !demoSettings && settingsData && (
                    <AppSettingsPage
                      section={settingsTab}
                      initial={settingsData}
                      authUser={authUser}
                      billingEnabled={billingEnabled}
                      isDemo={workspace === "demo"}
                      activeWorkspace={activeWorkspace}
                      billingBanner={billingBanner}
                      billingWorkspaceId={billingReturn?.workspaceId}
                      onDismissBillingBanner={() => setBillingReturn(null)}
                      onWorkspacesChanged={handleWorkspacesChanged}
                      onWorkspaceDeleted={handleWorkspaceDeleted}
                      onCurrentUserAccessChanged={refreshCurrentUserAccess}
                      onPrivacyChanged={() => loadSetup(workspace === "demo" || !isAdmin)}
                      onUsageTelemetryChanged={setUsageTelemetryStatus}
                      onSettingsSaved={(result) => {
                        if (workspace !== getApiWorkspace() || activeWorkspaceSlug !== getApiWorkspaceSlug()) return;
                        ++settingsRequest.current;
                        applySettings(result);
                        if (activeWorkspace && activeWorkspace.name !== result.org_name) {
                          setWorkspaces((previous) => previous.map((item) => item.id === activeWorkspace.id
                            ? { ...item, name: result.org_name }
                            : item));
                        }
                      }}
                    />
                  )}
                  {tab === "exports" && (
                    <ReportExportPage
                      key={`${route.exportReport ?? ""}:${route.exportDeveloper ?? ""}:${route.adoptionInterval ?? ""}`}
                      route={route}
                    />
                  )}
                  {tab === "settings" && !demoSettings && !settingsData && (settingsFailed ? (
                    <AnalyticsError retry={loadSettings}>Could not load application settings.</AnalyticsError>
                  ) : (
                    <p role="status" className="text-sm text-slate-500">Loading application settings…</p>
                  ))}
                  </Suspense>
                  </ReportErrorBoundary>
                </SettingsLayout>
              )}
            </>
          )}
          </ReportRefreshContext.Provider>
          </Suspense>
          </ReportErrorBoundary>
        </main>
      </div>

      {isAdmin && showOnboarding && setupData && (
        <OnboardingModal
          key={`${workspace}:${activeWorkspaceSlug ?? ""}`}
          setup={setupData}
          onComplete={(updatedAgents) => {
            setSetupData((prev) =>
              prev
                ? { ...prev, enabled_agents: updatedAgents, onboarding_completed: true }
                : prev
            );
            setShowOnboarding(false);
            loadSetup(false);
          }}
          onClose={() => setShowOnboarding(false)}
        />
      )}
    </div>
  );
}
