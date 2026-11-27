import { useEffect, useState } from "react";
import {
  Activity,
  DollarSign,
  Gauge,
  LogOut,
  Settings,
  Shield,
  Users,
} from "lucide-react";
import { api } from "./lib/api";
import { SeatUtilization } from "./pages/SeatUtilization";
import { SpendTokenBurn } from "./pages/SpendTokenBurn";
import { CacheEfficiency } from "./pages/CacheEfficiency";
import { WeeklyAdoption } from "./pages/WeeklyAdoption";
import { SetupPage } from "./pages/SetupPage";

type Tab = "seats" | "spend" | "cache" | "adoption" | "setup";

const NAV_ITEMS: Array<{ id: Tab; label: string; icon: typeof Users }> = [
  { id: "seats", label: "Seat Utilization", icon: Users },
  { id: "spend", label: "Spend & Tokens", icon: DollarSign },
  { id: "cache", label: "Cache Efficiency", icon: Gauge },
  { id: "adoption", label: "Weekly Adoption", icon: Activity },
  { id: "setup", label: "Setup & Keys", icon: Settings },
];

export default function App() {
  const [tab, setTab] = useState<Tab>("seats");
  const [days, setDays] = useState(30);
  const [team, setTeam] = useState("");
  const [teams, setTeams] = useState<string[]>([]);

  const [authChecked, setAuthChecked] = useState(false);
  const [authMode, setAuthMode] = useState("none");
  const [authenticated, setAuthenticated] = useState(true);
  const [demoMode, setDemoMode] = useState(false);
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);

  const loadTeams = () => {
    api
      .teams()
      .then((res) => setTeams(res.teams))
      .catch(() => {});
  };

  useEffect(() => {
    api
      .authStatus()
      .then((res) => {
        setAuthMode(res.auth_mode);
        setAuthenticated(res.authenticated);
        setDemoMode(Boolean(res.demo_mode));
        setAuthChecked(true);
        if (res.authenticated) loadTeams();
      })
      .catch(() => {
        setAuthChecked(true);
      });
  }, []);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginError(null);
    try {
      await api.login(password);
      setAuthenticated(true);
      setPassword("");
      loadTeams();
    } catch {
      setLoginError("Invalid password");
    }
  };

  const handleLogout = async () => {
    await api.logout();
    setAuthenticated(false);
  };

  if (!authChecked) {
    return <div className="flex min-h-screen items-center justify-center text-sm text-slate-500">Loading Metis…</div>;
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
          <p className="mt-1 text-xs text-slate-400">Sign in to view AI coding agent analytics.</p>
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
            <div className="text-[11px] text-slate-400">Claude Code Analytics</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium transition ${
                  active
                    ? "bg-indigo-600 text-white"
                    : "text-slate-300 hover:bg-slate-800 hover:text-white"
                }`}
              >
                <Icon className="h-4 w-4" />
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
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-3">
          <div className="flex items-center gap-3">
            <span className="text-xs font-medium text-slate-500">
              Open-Source AI Coding Agent Analytics
            </span>
            {demoMode && (
              <span className="inline-flex items-center rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[11px] font-medium text-indigo-700">
                Demo Mode · Synthetic Data
              </span>
            )}
          </div>
          {tab !== "setup" && (
            <div className="flex items-center gap-3">
              <select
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
              {tab !== "adoption" && (
                <select
                  value={days}
                  onChange={(e) => setDays(Number(e.target.value))}
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value={7}>Last 7 days</option>
                  <option value={14}>Last 14 days</option>
                  <option value={30}>Last 30 days</option>
                  <option value={90}>Last 90 days</option>
                </select>
              )}
            </div>
          )}
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-6">
          {tab === "seats" && (
            <SeatUtilization days={days} team={team} onTeamsChanged={loadTeams} />
          )}
          {tab === "spend" && <SpendTokenBurn days={days} team={team} />}
          {tab === "cache" && <CacheEfficiency days={days} team={team} />}
          {tab === "adoption" && <WeeklyAdoption team={team} />}
          {tab === "setup" && <SetupPage />}
        </main>
      </div>
    </div>
  );
}
