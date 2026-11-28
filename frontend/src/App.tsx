import { useEffect, useMemo, useState } from "react";
import {
  Activity,
  DollarSign,
  Gauge,
  Home,
  KeyRound,
  LogOut,
  Settings,
  Shield,
  Users,
} from "lucide-react";
import { ApiKeysSettings } from "./components/ApiKeysSettings";
import { InfoTooltip } from "./components/InfoTooltip";
import { OnboardingModal } from "./components/OnboardingModal";
import { AGENT_BY_ID, AGENT_CATALOG, isAgentId } from "./lib/agents";
import { api, setApiWorkspace, type SetupResponse, type WorkspaceMode } from "./lib/api";
import { HomePage } from "./pages/HomePage";
import { SeatUtilization } from "./pages/SeatUtilization";
import { SpendTokenBurn } from "./pages/SpendTokenBurn";
import { CacheEfficiency } from "./pages/CacheEfficiency";
import { WeeklyAdoption } from "./pages/WeeklyAdoption";
import { SetupPage } from "./pages/SetupPage";
import { UserDetail } from "./pages/UserDetail";

type Tab = "home" | "seats" | "spend" | "cache" | "adoption" | "keys" | "setup";

const NAV_ITEMS: Array<{ id: Tab; label: string; icon: typeof Users }> = [
  { id: "home", label: "Home", icon: Home },
  { id: "seats", label: "Seat Utilization", icon: Users },
  { id: "spend", label: "Spend & Tokens", icon: DollarSign },
  { id: "cache", label: "Cache Efficiency", icon: Gauge },
  { id: "adoption", label: "Weekly Adoption", icon: Activity },
  { id: "keys", label: "API Keys", icon: KeyRound },
  { id: "setup", label: "Settings & Setup", icon: Settings },
];

export default function App() {
  const [workspace, setWorkspace] = useState<WorkspaceMode>(() => {
    const saved = window.localStorage.getItem("metis_workspace");
    const initial: WorkspaceMode = saved === "demo" ? "demo" : "live";
    setApiWorkspace(initial);
    return initial;
  });
  const [tab, setTab] = useState<Tab>("home");
  const [selectedUser, setSelectedUser] = useState<string | null>(null);
  const [days, setDays] = useState(30);
  const [team, setTeam] = useState("");
  const [agent, setAgent] = useState("");
  const [teams, setTeams] = useState<string[]>([]);
  const [setupData, setSetupData] = useState<SetupResponse | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);

  const [authChecked, setAuthChecked] = useState(false);
  const [authMode, setAuthMode] = useState("none");
  const [authenticated, setAuthenticated] = useState(true);
  const [demoMode, setDemoMode] = useState(false);
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);

  const availableAgents = useMemo(() => {
    const knownSet = new Set<string>([
      ...(setupData?.enabled_agents ?? []),
      ...(setupData?.observed_agents ?? []),
    ]);
    const ordered: Array<{ id: string; label: string }> = [];
    for (const def of AGENT_CATALOG) {
      if (knownSet.has(def.id)) {
        ordered.push({ id: def.id, label: def.name });
        knownSet.delete(def.id);
      }
    }
    for (const extra of knownSet) {
      ordered.push({
        id: extra,
        label: isAgentId(extra) ? AGENT_BY_ID[extra].name : extra,
      });
    }
    return ordered;
  }, [setupData?.enabled_agents, setupData?.observed_agents]);

  const handleWorkspaceChange = (next: WorkspaceMode) => {
    setApiWorkspace(next);
    window.localStorage.setItem("metis_workspace", next);
    setWorkspace(next);
    setTeam("");
    setAgent("");
    setSelectedUser(null);
    loadTeams();
    loadSetup(next === "demo" || demoMode);
  };

  const loadTeams = () => {
    api
      .teams()
      .then((res) => setTeams(res.teams))
      .catch(() => {});
  };

  const loadSetup = (isDemo: boolean) => {
    api
      .setup()
      .then((res) => {
        setSetupData(res);
        if (!res.onboarding_completed && !isDemo) {
          setShowOnboarding(true);
        }
      })
      .catch(() => {});
  };

  useEffect(() => {
    api
      .authStatus()
      .then((res) => {
        const isDemo = Boolean(res.demo_mode);
        setAuthMode(res.auth_mode);
        setAuthenticated(res.authenticated);
        setDemoMode(isDemo);
        setAuthChecked(true);
        if (res.authenticated) {
          loadTeams();
          loadSetup(isDemo);
        }
      })
      .catch(() => {
        setAuthChecked(true);
      });
  }, []);

  useEffect(() => {
    if (!selectedUser) {
      const current = NAV_ITEMS.find((n) => n.id === tab);
      document.title = current ? `${current.label} | Metis` : "Metis";
    }
  }, [tab, selectedUser]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginError(null);
    try {
      await api.login(password);
      setAuthenticated(true);
      setPassword("");
      loadTeams();
      loadSetup(demoMode);
    } catch {
      setLoginError("Invalid password");
    }
  };

  const handleLogout = async () => {
    await api.logout();
    setAuthenticated(false);
  };

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-slate-500">
        Loading Metis…
      </div>
    );
  }

  if (!authenticated) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 p-4">
        <form
          onSubmit={handleLogin}
          className="w-full max-w-sm rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-xl"
        >
          <div className="flex items-center gap-2 text-white">
            <Shield className="h-5 w-5 text-indigo-400" />
            <span className="text-lg font-semibold">Metis</span>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Sign in to view AI coding agent analytics.
          </p>
          <input
            type="password"
            placeholder="Admin password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-4 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
          />
          {loginError && <p className="mt-2 text-xs text-rose-400">{loginError}</p>}
          <button
            type="submit"
            className="mt-4 w-full rounded-lg bg-indigo-600 py-2 text-sm font-medium text-white hover:bg-indigo-500"
          >
            Sign In
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen bg-slate-50">
      {/* Sidebar */}
      <aside className="flex w-60 shrink-0 flex-col bg-slate-900 text-slate-200">
        <div className="flex items-center gap-2.5 border-b border-slate-800 px-5 py-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
            <Shield className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-semibold text-white">Metis</div>
            <div className="text-[11px] text-slate-400">AI Coding Agent Analytics</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-3" aria-label="Primary">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = tab === id && !selectedUser;
            return (
              <button
                key={id}
                type="button"
                onClick={() => {
                  setTab(id);
                  setSelectedUser(null);
                }}
                className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium transition ${
                  active
                    ? "bg-indigo-600 text-white"
                    : "text-slate-300 hover:bg-slate-800 hover:text-white"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                {label}
              </button>
            );
          })}
        </nav>

        <div className="border-t border-slate-800 p-4 text-[11px] text-slate-400">
          <div>Zero-proxy OTLP/HTTP</div>
          <div className="text-emerald-400">Privacy allowlist active</div>
          {authMode === "password" && (
            <button
              type="button"
              onClick={handleLogout}
              className="mt-3 inline-flex items-center gap-1.5 text-slate-300 hover:text-white"
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign out
            </button>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex flex-1 flex-col overflow-x-hidden">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-3">
          <div className="flex items-center gap-3">
            {/* Live / Demo Workspace Switcher */}
            <div
              className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-xs"
              role="group"
              aria-label="Switch workspace"
            >
              <button
                type="button"
                onClick={() => handleWorkspaceChange("live")}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition ${
                  workspace === "live"
                    ? "bg-white text-slate-900 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                <span className="h-2 w-2 rounded-full bg-emerald-500" />
                Live Workspace
              </button>
              <button
                type="button"
                onClick={() => handleWorkspaceChange("demo")}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-medium transition ${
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
              <span className="hidden text-xs text-indigo-600 sm:inline">
                Viewing isolated Acme Corp sample data — your live telemetry is unaffected.
              </span>
            )}
          </div>
          {(tab !== "setup" && tab !== "keys" || selectedUser) && (
            <div className="flex flex-wrap items-center gap-3">
              <div className="inline-flex items-center gap-1">
                <select
                  aria-label="Filter by provider"
                  value={agent}
                  onChange={(e) => setAgent(e.target.value)}
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="">All Providers</option>
                  {availableAgents.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.label}
                    </option>
                  ))}
                </select>
                <InfoTooltip tooltipKey="provider_filter" />
              </div>
              {!selectedUser && (
                <div className="inline-flex items-center gap-1">
                  <select
                    aria-label="Filter by team"
                    value={team}
                    onChange={(e) => setTeam(e.target.value)}
                    className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                  >
                    <option value="">All Teams</option>
                    {teams.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                  <InfoTooltip tooltipKey="team_filter" />
                </div>
              )}
              {(tab !== "adoption" || selectedUser) && (
                <div className="inline-flex items-center gap-1">
                  <select
                    aria-label="Select date range"
                    value={days}
                    onChange={(e) => setDays(Number(e.target.value))}
                    className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                  >
                    <option value={7}>Last 7 days</option>
                    <option value={14}>Last 14 days</option>
                    <option value={30}>Last 30 days</option>
                    <option value={90}>Last 90 days</option>
                  </select>
                  <InfoTooltip tooltipKey="date_range_filter" />
                </div>
              )}
            </div>
          )}
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-6" key={workspace}>
          {selectedUser ? (
            <UserDetail
              userIdentifier={selectedUser}
              days={days}
              agent={agent}
              teams={teams}
              backLabel={NAV_ITEMS.find((n) => n.id === tab)?.label ?? "Dashboard"}
              onBack={() => setSelectedUser(null)}
              onTeamsChanged={loadTeams}
            />
          ) : (
            <>
              {tab === "home" && (
                <HomePage
                  days={days}
                  team={team}
                  agent={agent}
                  setup={setupData}
                  onSelectAgent={setAgent}
                  onNavigate={(nextTab) => setTab(nextTab)}
                  onRedoOnboarding={() => setShowOnboarding(true)}
                />
              )}
              {tab === "seats" && (
                <SeatUtilization
                  days={days}
                  team={team}
                  agent={agent}
                  onTeamsChanged={loadTeams}
                  onSelectUser={setSelectedUser}
                />
              )}
              {tab === "spend" && (
                <SpendTokenBurn
                  days={days}
                  team={team}
                  agent={agent}
                  onSelectUser={setSelectedUser}
                />
              )}
              {tab === "cache" && (
                <CacheEfficiency
                  days={days}
                  team={team}
                  agent={agent}
                  onSelectUser={setSelectedUser}
                />
              )}
              {tab === "adoption" && <WeeklyAdoption team={team} agent={agent} />}
              {tab === "keys" && (
                <ApiKeysSettings
                  onKeysChanged={() => loadSetup(workspace === "demo" || demoMode)}
                />
              )}
              {tab === "setup" && (
                <SetupPage
                  onSetupChanged={setSetupData}
                  onRedoOnboarding={() => setShowOnboarding(true)}
                  onOpenApiKeys={() => setTab("keys")}
                />
              )}
            </>
          )}
        </main>
      </div>

      {showOnboarding && setupData && (
        <OnboardingModal
          setup={setupData}
          onComplete={(updatedAgents) => {
            setSetupData((prev) =>
              prev
                ? { ...prev, enabled_agents: updatedAgents, onboarding_completed: true }
                : prev
            );
            setShowOnboarding(false);
            loadSetup(demoMode);
          }}
          onClose={() => setShowOnboarding(false)}
        />
      )}
    </div>
  );
}
