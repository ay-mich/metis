import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  History,
  Home,
  KeyRound,
  LogOut,
  Menu,
  Server,
  Settings,
  Shield,
  SlidersHorizontal,
  Users,
  X,
} from "lucide-react";
import { AnalyticsError } from "./components/AnalyticsError";
import { ReportExportContext } from "./components/ReportExportLink";
import { SettingsLayout } from "./components/SettingsLayout";
import { ApiKeysSettings } from "./components/ApiKeysSettings";
import { DateRangePicker } from "./components/DateRangePicker";
import { InfoTooltip } from "./components/InfoTooltip";
import { InsightHeading } from "./components/InsightHeading";
import { InsightSection } from "./components/InsightSection";
import { OnboardingModal } from "./components/OnboardingModal";
import { ProviderFilterBar, type ProviderOption } from "./components/ProviderFilterBar";
import { TeamMultiSelect } from "./components/TeamMultiSelect";
import { ThemeToggle } from "./components/ThemeToggle";
import { AGENT_BY_ID, AGENT_CATALOG, isAgentId } from "./lib/agents";
import { api, ApiError, getApiWorkspace, getApiWorkspaceSlug, onSessionExpired, setApiWorkspace, setApiWorkspaceSlug, type AdoptionInterval, type AppSettingsResponse, type AuthUser, type DashboardRole, type ReportSection, type SetupResponse, type WorkspaceMode, type WorkspaceSummary } from "./lib/api";
import { DEFAULT_APP_SETTINGS, formatDate, setAppSettings, useAppSettings } from "./lib/localization";
import { getMoneyDisplay } from "./lib/money";
import { INSIGHT_PAGES } from "./lib/insightPages";
import {
  buildUrlFromRoute,
  isPlainLeftClick,
  parseRouteFromLocation,
  type RouteState,
  type Tab,
} from "./lib/router";
import { HomePage } from "./pages/HomePage";
import { ChangesPage } from "./pages/ChangesPage";
import { SeatUtilization } from "./pages/SeatUtilization";
import { SpendTokenBurn } from "./pages/SpendTokenBurn";
import { CacheEfficiency } from "./pages/CacheEfficiency";
import { Adoption } from "./pages/Adoption";
import { Productivity } from "./pages/Productivity";
import { Mcp } from "./pages/Mcp";
import { Reliability } from "./pages/Reliability";
import { SystemHealth } from "./pages/SystemHealth";
import { SetupPage } from "./pages/SetupPage";
import { AppSettingsPage } from "./pages/AppSettingsPage";
import { ReportExportPage } from "./pages/ReportExportPage";
import { ProviderDetail } from "./pages/ProviderDetail";
import { UserDetail } from "./pages/UserDetail";

interface NavItem {
  id: Tab;
  label: string;
  icon: typeof Users;
}

const OVERVIEW_NAV_ITEMS: NavItem[] = [
  { id: "home", label: "Home", icon: Home },
  { id: "changes", label: "Changes", icon: History },
];

const ADMIN_NAV_ITEMS: NavItem[] = [
  { id: "system", label: "Instance Health", icon: Server },
  { id: "keys", label: "API Keys", icon: KeyRound },
  { id: "setup", label: "Agent Setup", icon: Settings },
  { id: "settings", label: "Application Settings", icon: SlidersHorizontal },
];

const NAV_ITEMS: NavItem[] = [
  ...OVERVIEW_NAV_ITEMS,
  ...INSIGHT_PAGES,
  ...ADMIN_NAV_ITEMS,
];

function getInitialRoute(): RouteState {
  const savedWs = window.localStorage.getItem("metis_workspace");
  const fallbackWs: WorkspaceMode = savedWs === "demo" ? "demo" : "live";
  const initial = parseRouteFromLocation(
    window.location.pathname,
    window.location.search,
    fallbackWs
  );
  setApiWorkspace(initial.workspace);
  window.localStorage.setItem("metis_workspace", initial.workspace);
  return initial;
}

export default function App() {
  const { t } = useTranslation();
  const [route, setRoute] = useState<RouteState>(getInitialRoute);
  const appSettings = useAppSettings();
  const { quote, usingFallback } = getMoneyDisplay();
  const {
    tab,
    selectedUser,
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
  const agentParam = selectedAgents.join(",");
  const analyticsFilters = { days, startDate, endDate, team: teamParam, agent: agentParam };

  const [teams, setTeams] = useState<string[]>([]);
  const [settingsData, setSettingsData] = useState<AppSettingsResponse | null>(null);
  const [settingsFailed, setSettingsFailed] = useState(false);
  const [setupData, setSetupData] = useState<SetupResponse | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [authChecked, setAuthChecked] = useState(false);
  const [authError, setAuthError] = useState(false);
  const [authMode, setAuthMode] = useState("none");
  const [oidcEnabled, setOidcEnabled] = useState(false);
  const [oidcProviderName, setOidcProviderName] = useState("Google");
  const [passwordEnabled, setPasswordEnabled] = useState(true);
  const [billingEnabled, setBillingEnabled] = useState(false);
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [activeWorkspaceSlug, setActiveWorkspaceSlug] = useState<string | null>(null);
  const [authenticated, setAuthenticated] = useState(false);
  const [role, setRole] = useState<DashboardRole | null>(null);
  const isAdmin = role === "admin";
  const [demoMode, setDemoMode] = useState(false);
  const [appVersion, setAppVersion] = useState("0.5.0");
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [logoutFailed, setLogoutFailed] = useState(false);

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

  const loadSetup = useCallback((isDemo: boolean) => {
    const request = ++setupRequest.current;
    api
      .setup()
      .then((res) => {
        if (request !== setupRequest.current) return;
        setSetupData(res);
        if (!res.onboarding_completed && !isDemo && res.observed_agents.length === 0) {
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

  const selectNamedWorkspace = useCallback((workspace: WorkspaceSummary) => {
    setApiWorkspaceSlug(workspace.slug);
    setActiveWorkspaceSlug(workspace.slug);
    window.localStorage.setItem("metis_workspace_slug", workspace.slug);
    setRole(workspace.role === "viewer" ? "viewer" : "admin");
    setTeams([]);
    setSetupData(null);
    setSettingsData(null);
    setShowOnboarding(false);
    setAppSettings(DEFAULT_APP_SETTINGS);
    setRoute((previous) => ({
      ...previous,
      teams: [],
      agents: [],
      selectedUser: null,
      selectedProvider: null,
      selectedKeyId: null,
      exportDeveloper: undefined,
    }));
    loadTeams();
    loadSetup(workspaceRef.current === "demo" || workspace.role === "viewer");
    loadSettings();
  }, [loadSettings, loadSetup, loadTeams]);

  // Normalize unknown/legacy URLs on initial load without adding a history entry
  useEffect(() => {
    const canonical = buildUrlFromRoute(route);
    const current = `${window.location.pathname}${window.location.search}`;
    if (canonical !== current && !new URLSearchParams(window.location.search).has("invite")) {
      window.history.replaceState(null, "", canonical);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Sync browser Back/Forward navigation via popstate
  useEffect(() => {
    const onPopState = () => {
      const savedWs = window.localStorage.getItem("metis_workspace");
      const fallbackWs: WorkspaceMode = savedWs === "demo" ? "demo" : "live";
      const next = parseRouteFromLocation(
        window.location.pathname,
        window.location.search,
        fallbackWs
      );
      const wsChanged = next.workspace !== workspaceRef.current;
      if (wsChanged) {
        setTeams([]);
        setSetupData(null);
        setAppSettings(DEFAULT_APP_SETTINGS);
        setSettingsData(null);
        setShowOnboarding(false);
        setApiWorkspace(next.workspace);
        window.localStorage.setItem("metis_workspace", next.workspace);
        if (authenticated) {
          loadTeams();
          loadSetup(next.workspace === "demo" || demoModeRef.current || !isAdmin);
          loadSettings();
        }
      }
      setRoute(next);
      setMobileNavOpen(false);
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [authenticated, isAdmin, loadSettings, loadSetup, loadTeams]);

  // Close mobile sidebar on Escape
  useEffect(() => {
    if (!mobileNavOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileNavOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileNavOpen]);

  const navigate = useCallback(
    (patch: Partial<RouteState>, options?: { replace?: boolean; scrollTop?: boolean }) => {
      const prev = routeRef.current;
      const next: RouteState = { ...prev, ...patch };
      routeRef.current = next;
      const nextUrl = buildUrlFromRoute(next);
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
        prev.selectedUser !== next.selectedUser ||
        prev.selectedProvider !== next.selectedProvider ||
        prev.selectedKeyId !== next.selectedKeyId;
      if (options?.scrollTop ?? viewChanged) {
        window.scrollTo({ top: 0, behavior: "instant" });
      }
      setRoute(next);
      setMobileNavOpen(false);
    },
    []
  );

  const navigateTab = useCallback(
    (nextTab: Tab) => {
      navigate({
        tab: nextTab,
        selectedUser: null,
        selectedProvider: null,
        selectedKeyId: null,
        exportReport: undefined,
        exportDeveloper: undefined,
      });
    },
    [navigate]
  );

  const getUserHref = useCallback(
    (userIdentifier: string) => buildUrlFromRoute({ ...route, selectedUser: userIdentifier }),
    [route]
  );
  const selectUser = useCallback(
    (userIdentifier: string) => navigate({ selectedUser: userIdentifier }),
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

  const handleWorkspaceChange = (next: WorkspaceMode) => {
    if (next === workspace) return;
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
        selectedProvider: null,
        selectedKeyId: null,
      },
      { replace: true }
    );
    loadTeams();
    loadSetup(next === "demo" || demoMode || !isAdmin);
    loadSettings();
  };

  const checkAuth = useCallback(() => {
    setAuthChecked(false);
    setAuthError(false);
    api
      .authStatus()
      .then((res) => {
        const isDemo = Boolean(res.demo_mode);
        setAuthMode(res.auth_mode);
        setOidcEnabled(Boolean(res.oidc_enabled));
        setOidcProviderName(res.oidc_provider_name || "Google");
        setPasswordEnabled(res.password_enabled ?? res.auth_mode === "password");
        setBillingEnabled(Boolean(res.billing_enabled));
        setAuthUser(res.user ?? null);
        setAuthenticated(res.authenticated);
        setRole(res.role);
        setDemoMode(isDemo);
        if (res.version) setAppVersion(res.version);
        if (res.authenticated && res.user) {
          const url = new URL(window.location.href);
          const invite = url.searchParams.get("invite") ?? sessionStorage.getItem("metis_pending_invite");
          const accepted = invite
            ? api.acceptWorkspaceInvitation(invite).catch(() => null)
            : Promise.resolve(null);
          return accepted.then(async (invitation) => {
            if (invite) {
              sessionStorage.removeItem("metis_pending_invite");
              url.searchParams.delete("invite");
              window.history.replaceState(null, "", url.pathname + url.search);
            }
            const result = await api.workspaces();
            setWorkspaces(result.workspaces);
            const saved = invitation?.workspace.slug ?? window.localStorage.getItem("metis_workspace_slug");
            const chosen = result.workspaces.find((workspace) => workspace.slug === saved) ?? result.workspaces[0];
            if (chosen) selectNamedWorkspace(chosen);
            else {
              setApiWorkspaceSlug(null);
              setRole("viewer");
            }
            setAuthChecked(true);
          });
        }
        if (res.authenticated) {
          loadTeams();
          loadSetup(workspaceRef.current === "demo" || isDemo || res.role !== "admin");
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
  }, [loadSettings, loadSetup, loadTeams, selectNamedWorkspace]);

  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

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
    setWorkspaces([]);
    setActiveWorkspaceSlug(null);
    setApiWorkspaceSlug(null);
    window.localStorage.removeItem("metis_workspace_slug");
    setRole(null);
    setAuthenticated(false);
    navigateTab("home");
  }, [navigateTab]);

  useEffect(() => onSessionExpired(clearSession), [clearSession]);

  // Keep document.title in sync with every route
  useEffect(() => {
    if (!authenticated) {
      document.title = "Metis";
      return;
    }
    if (selectedUser) return; // UserDetail updates title with the developer's display name
    if (selectedProvider) {
      const label = isAgentId(selectedProvider)
        ? AGENT_BY_ID[selectedProvider].name
        : selectedProvider;
      document.title = `${label} | Metis`;
      return;
    }
    const current = NAV_ITEMS.find((n) => n.id === tab);
    document.title = tab === "exports" ? "Data Exports | Metis" : current ? `${current.label} | Metis` : "Metis";
  }, [authenticated, tab, selectedUser, selectedProvider]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginError(null);
    try {
      const session = await api.login(password);
      setAuthenticated(session.authenticated);
      setRole(session.role);
      setLogoutFailed(false);
      if (session.authenticated) {
        loadTeams();
        loadSetup(workspace === "demo" || demoMode || session.role !== "admin");
        loadSettings();
      }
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
        Loading Metis…
      </div>
    );
  }

  if (authError) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 p-4">
        <div className="w-full max-w-sm rounded-2xl border border-slate-800 bg-slate-900 p-6 text-center shadow-xl">
          <div className="flex items-center justify-center gap-2 text-white">
            <Shield className="h-5 w-5 text-indigo-400" aria-hidden="true" />
            <h1 className="text-lg font-semibold">Unable to reach Metis</h1>
          </div>
          <p className="mt-2 text-xs text-slate-400" role="alert">
            Could not connect to the Metis backend. Check that the server is running and try again.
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
            <h1 className="text-lg font-semibold">Metis</h1>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Sign in to view AI coding agent analytics.
          </p>
          {oidcEnabled && (
            <a
              href={`/api/v1/auth/oidc/start?redirect_to=${encodeURIComponent(buildUrlFromRoute(route))}`}
              onClick={() => {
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
              Metis could not confirm sign-out.{" "}
              <button type="button" onClick={handleLogout} className="underline">Retry sign out</button>
            </p>
          )}
        </div>
      </main>
    );
  }

  const exportReport: ReportSection | undefined = selectedUser
    ? "developer"
    : tab === "changes" ? "changes" : INSIGHT_PAGES.find((item) => item.id === tab)?.id;
  const exportRoute: RouteState = {
    ...route,
    tab: "exports",
    selectedUser: null,
    selectedProvider: null,
    selectedKeyId: null,
    exportReport,
    exportDeveloper: selectedUser ?? undefined,
  };
  const exportLink = isAdmin && (exportReport || tab === "home") ? {
    href: buildUrlFromRoute(exportRoute),
    buildHref: (adoptionInterval?: AdoptionInterval) =>
      buildUrlFromRoute(adoptionInterval ? { ...exportRoute, adoptionInterval } : exportRoute),
    open: (adoptionInterval?: AdoptionInterval) =>
      navigate(adoptionInterval ? { ...exportRoute, adoptionInterval } : exportRoute),
  } : null;
  const adminRoute = tab === "exports" || tab === "changes" || ADMIN_NAV_ITEMS.some((item) => item.id === tab);

  const renderNavList = (items: readonly NavItem[], labelId: string) => (
    <ul aria-labelledby={labelId} className="space-y-1">
      {items.map(({ id, label, icon: Icon }) => {
        const isExactPage =
          tab === id && !selectedUser && !selectedProvider && !(id === "keys" && selectedKeyId);
        const isParentSection =
          (id === "setup" && Boolean(selectedProvider)) ||
          (id === "keys" && tab === "keys" && Boolean(selectedKeyId)) ||
          (id === tab && Boolean(selectedUser)) ||
          (id === "settings" && tab === "exports");
        const highlighted = isExactPage || isParentSection;
        const href = buildUrlFromRoute({
          ...route,
          tab: id,
          selectedUser: null,
          selectedProvider: null,
          selectedKeyId: null,
        });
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
          href={buildUrlFromRoute({
            ...route,
            tab: "home",
            selectedUser: null,
            selectedProvider: null,
            selectedKeyId: null,
          })}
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
            <div className="text-sm font-semibold text-white">Metis</div>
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
            {renderNavList(INSIGHT_PAGES, `nav-group-insights-${surface}`)}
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
      </nav>

      <div className="border-t border-slate-800 p-4 text-[11px] text-slate-400">
        {workspaces.length > 1 && workspace !== "demo" && (
          <div className="mb-3">
            <label
              htmlFor={`ws-select-${surface}`}
              className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400"
            >
              <span>Workspace</span>
              <InfoTooltip tooltipKey="workspace_switcher" />
            </label>
            <select
              id={`ws-select-${surface}`}
              value={activeWorkspaceSlug || workspaces[0]?.slug || ""}
              onChange={(e) => {
                const selected = workspaces.find((workspace) => workspace.slug === e.target.value);
                if (selected) selectNamedWorkspace(selected);
              }}
              className="w-full rounded-lg border border-slate-700 bg-slate-800 px-2 py-1.5 text-xs text-slate-100 focus-visible:outline-2 focus-visible:outline-indigo-400"
            >
              {workspaces.map((ws) => (
                <option key={ws.id} value={ws.slug}>
                  {ws.name} ({ws.role})
                </option>
              ))}
            </select>
          </div>
        )}
        {authUser && (
          <div className="mb-2 truncate text-xs font-medium text-slate-200" title={authUser.email}>
            {authUser.display_name}
          </div>
        )}
        <div className="flex items-center justify-between">
          <span>Zero-proxy OTLP/HTTP</span>
          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
            v{appVersion}
          </span>
        </div>
        <div className="text-emerald-400">Privacy allowlist active</div>
        {authMode !== "none" && (
          <button
            type="button"
            onClick={handleLogout}
            className="mt-3 inline-flex items-center gap-1.5 rounded text-slate-300 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
          >
            <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            Sign out
          </button>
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

      {/* Mobile Slide-Over Sidebar */}
      {mobileNavOpen && (
        <div className="fixed inset-0 z-40 flex md:hidden" role="dialog" aria-modal="true" aria-label="Navigation menu">
          <div
            className="fixed inset-0 bg-slate-950/50 backdrop-blur-[1px]"
            onClick={() => setMobileNavOpen(false)}
          />
          <aside
            id="primary-sidebar"
            className="metis-sidebar relative z-10 flex h-dvh w-64 max-w-[80vw] flex-col overflow-y-auto bg-slate-900 text-slate-200 shadow-2xl"
          >
            {renderSidebar("mobile")}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="metis-main-shell flex min-w-0 flex-1 flex-col overflow-x-hidden">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation menu"
              aria-expanded={mobileNavOpen}
              aria-controls="primary-sidebar"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 md:hidden"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>

            {/* Live / Demo Workspace Switcher */}
            <div
              className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-xs"
              role="group"
              aria-label="Switch workspace"
            >
              <button
                type="button"
                aria-pressed={workspace === "live"}
                onClick={() => handleWorkspaceChange("live")}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
                  workspace === "live"
                    ? "bg-white text-slate-900 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                <span className="h-2 w-2 rounded-full bg-emerald-500" aria-hidden="true" />
                Live Workspace
              </button>
              <button
                type="button"
                aria-pressed={workspace === "demo"}
                onClick={() => handleWorkspaceChange("demo")}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
                  workspace === "demo"
                    ? "bg-indigo-600 text-white shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Demo (120-Seat Sample)
              </button>
            </div>
            <InfoTooltip tooltipKey="workspace_switcher" />
            {workspace === "demo" && (
              <span className="hidden text-xs text-indigo-600 lg:inline">
                Viewing isolated Acme Corp sample data — your live telemetry is unaffected.
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {((tab !== "setup" && tab !== "keys" && tab !== "settings") || selectedUser) && !selectedProvider && (
              <>
                {!selectedUser && tab !== "changes" && tab !== "system" && (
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
              </>
            )}
            <div className="inline-flex items-center gap-1">
              <ThemeToggle />
              <InfoTooltip tooltipKey="theme_toggle" />
            </div>
          </div>
        </header>

        {/* Prominent Multi-Select Provider Filter Ribbon */}
        {((tab !== "setup" && tab !== "keys" && tab !== "settings" && tab !== "changes" && tab !== "system") || selectedUser) &&
          !selectedProvider && (
            <ProviderFilterBar
              options={availableAgents}
              selected={selectedAgents}
              onChange={(nextAgents) => navigate({ agents: nextAgents }, { replace: true })}
            />
          )}

        {(quote || usingFallback) && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200 px-4 py-2 text-[11px] text-slate-600 sm:px-6">
            {quote ? (
              <span>Approximate AUD · ECB rate from {formatDate(quote.as_of, appSettings)}</span>
            ) : (
              <span>AUD reference rate unavailable · showing USD</span>
            )}
            <InfoTooltip tooltipKey="display_currency" />
          </div>
        )}

        <main
          id="main-content"
          tabIndex={-1}
          className="mx-auto w-full max-w-7xl flex-1 p-4 focus:outline-none sm:p-6"
          key={`${workspace}:${activeWorkspaceSlug ?? ""}`}
        >
          <ReportExportContext.Provider value={exportLink}>
          {!isAdmin && adminRoute ? (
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
              backLabel={NAV_ITEMS.find((n) => n.id === tab)?.label ?? "Dashboard"}
              onBack={() => navigate({ selectedUser: null })}
              onTeamsChanged={loadTeams}
            />
          ) : selectedProvider ? (
            <ProviderDetail
              providerId={selectedProvider}
              setup={setupData}
              onBack={() => navigate({ selectedProvider: null })}
              onOpenView={(nextTab, nextAgent) =>
                navigate({
                  tab: nextTab,
                  agents: nextAgent ? [nextAgent] : [],
                  selectedProvider: null,
                  selectedUser: null,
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
                  onSelectAgents={(nextAgents) =>
                    navigate({ agents: nextAgents }, { replace: true })
                  }
                  onNavigate={(nextTab) => navigateTab(nextTab)}
                  onRedoOnboarding={() => setShowOnboarding(true)}
                />
              )}
              {tab === "changes" && (
                <ChangesPage
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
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
                  onTeamsChanged={loadTeams}
                  agent={agentParam}
                  onSelectUser={selectUser}
                  getUserHref={getUserHref}
                />
              )}
              {tab === "cache" && (
                <CacheEfficiency
                  days={days}
                  startDate={startDate}
                  endDate={endDate}
                  team={teamParam}
                  agent={agentParam}
                  onSelectUser={selectUser}
                  getUserHref={getUserHref}
                />
              )}
              {tab === "adoption" && (
                <Adoption
                  {...analyticsFilters}
                  interval={route.adoptionInterval ?? "week"}
                  onIntervalChange={(next) => navigate({ adoptionInterval: next }, { replace: true })}
                />
              )}
              {tab === "productivity" && (
                <div className="space-y-6">
                  <InsightHeading page="productivity" />
                  <InsightSection section="productivity" label="productivity metrics" {...analyticsFilters}>
                    {(data) => <Productivity {...data} />}
                  </InsightSection>
                </div>
              )}
              {tab === "mcp" && (
                <div className="space-y-6">
                  <InsightHeading page="mcp" />
                  <InsightSection section="mcp" label="MCP and tool metrics" {...analyticsFilters}>
                    {(data) => <Mcp {...data} />}
                  </InsightSection>
                </div>
              )}
              {tab === "reliability" && (
                <div className="space-y-6">
                  <InsightHeading page="reliability" />
                  <InsightSection section="reliability" label="reliability metrics" {...analyticsFilters}>
                    {(data) => <Reliability {...data} />}
                  </InsightSection>
                </div>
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
                  onKeysChanged={() => loadSetup(workspace === "demo" || demoMode)}
                />
              )}
              {tab === "setup" && (
                <SetupPage
                  onSetupChanged={setSetupData}
                  onRedoOnboarding={() => setShowOnboarding(true)}
                  onOpenApiKeys={() => navigateTab("keys")}
                  onInspectProvider={(providerId) => navigate({ selectedProvider: providerId })}
                />
              )}
              {(tab === "settings" || tab === "exports") && (
                <SettingsLayout
                  current={tab}
                  links={[
                    { id: "settings", label: "Preferences", href: buildUrlFromRoute({ ...route, tab: "settings" }) },
                    { id: "exports", label: "Data Exports", href: buildUrlFromRoute({ ...route, tab: "exports", exportReport: undefined, exportDeveloper: undefined }) },
                  ]}
                  onNavigate={navigateTab}
                >
                  {tab === "exports" ? (
                    <ReportExportPage
                      key={`${route.exportReport ?? ""}:${route.exportDeveloper ?? ""}:${route.adoptionInterval ?? ""}`}
                      route={route}
                    />
                  ) : settingsData ? (
                    <AppSettingsPage
                      initial={settingsData}
                      authUser={authUser}
                      billingEnabled={billingEnabled}
                      isDemo={workspace === "demo"}
                      onWorkspacesChanged={(nextList, selectSlug) => {
                        setWorkspaces(nextList);
                        const selected = nextList.find((workspace) => workspace.slug === selectSlug);
                        if (selected) selectNamedWorkspace(selected);
                      }}
                      onSettingsSaved={(result) => {
                        if (workspace !== getApiWorkspace() || activeWorkspaceSlug !== getApiWorkspaceSlug()) return;
                        ++settingsRequest.current;
                        applySettings(result);
                      }}
                    />
                  ) : settingsFailed ? (
                    <AnalyticsError retry={loadSettings}>Could not load application settings.</AnalyticsError>
                  ) : (
                    <p role="status" className="text-sm text-slate-500">Loading application settings…</p>
                  )}
                </SettingsLayout>
              )}
            </>
          )}
          </ReportExportContext.Provider>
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
            loadSetup(workspace === "demo" || demoMode);
          }}
          onClose={() => setShowOnboarding(false)}
        />
      )}
    </div>
  );
}
