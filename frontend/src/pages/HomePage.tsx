import { useEffect, useState } from "react";
import {
  Activity,
  ArrowRight,
  DollarSign,
  Gauge,
  RotateCcw,
  Settings,
  ShieldCheck,
  Users,
} from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { InfoTooltip } from "../components/InfoTooltip";
import { KpiCard } from "../components/KpiCard";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import {
  api,
  formatNumber,
  formatUsd,
  type CacheResponse,
  type SeatsResponse,
  type SetupResponse,
  type SpendResponse,
} from "../lib/api";

type NavTarget = "seats" | "spend" | "cache" | "adoption" | "setup";

interface Props {
  days: number;
  team: string;
  agent: string;
  setup: SetupResponse | null;
  onSelectAgent: (agent: string) => void;
  onNavigate: (tab: NavTarget) => void;
  onRedoOnboarding: () => void;
}

export function HomePage({
  days,
  team,
  agent,
  setup,
  onSelectAgent,
  onNavigate,
  onRedoOnboarding,
}: Props) {
  const [seats, setSeats] = useState<SeatsResponse | null>(null);
  const [spend, setSpend] = useState<SpendResponse | null>(null);
  const [cache, setCache] = useState<CacheResponse | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    Promise.all([
      api.seats(days, 14, team, agent).catch(() => null),
      api.spend(days, team, agent).catch(() => null),
      api.cache(days, team, agent).catch(() => null),
    ])
      .then(([seatsRes, spendRes, cacheRes]) => {
        setSeats(seatsRes);
        setSpend(spendRes);
        setCache(cacheRes);
      })
      .finally(() => setLoading(false));
  }, [days, team, agent]);

  const enabledAgents = (setup?.enabled_agents ?? ["claude_code"]).filter(isAgentId);
  const observedSet = new Set(setup?.observed_agents ?? []);
  const hasTelemetry = (spend?.summary.total_requests ?? 0) > 0;
  const activeAgentLabel = agent
    ? isAgentId(agent)
      ? AGENT_BY_ID[agent].name
      : agent
    : null;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">
            {setup?.org_name ? `${setup.org_name} Overview` : "Metis Overview"}
          </h1>
          <p className="text-sm text-slate-500">
            Unified, privacy-first analytics across all connected AI coding agents.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRedoOnboarding}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Onboarding Wizard
          </button>
          <button
            type="button"
            onClick={() => onNavigate("setup")}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
          >
            <Settings className="h-3.5 w-3.5" />
            Configure Agents
          </button>
        </div>
      </div>

      {/* Connected Agents Bar */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-800">
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
            Selected Coding Agents &amp; Providers
            <InfoTooltip tooltipKey="connected_providers" />
          </div>
          <button
            type="button"
            onClick={() => onNavigate("setup")}
            className="text-xs font-medium text-indigo-600 hover:text-indigo-800"
          >
            Manage in Settings →
          </button>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {enabledAgents.map((id) => {
            const def = AGENT_BY_ID[id];
            const live = observedSet.has(id);
            const selected = agent === id;
            return (
              <button
                key={id}
                type="button"
                aria-pressed={selected}
                onClick={() => onSelectAgent(selected ? "" : id)}
                className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs transition ${
                  selected
                    ? "border-indigo-500 bg-indigo-50 ring-1 ring-indigo-500"
                    : "border-slate-200 bg-slate-50 hover:border-indigo-300 hover:bg-indigo-50/40"
                }`}
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    live ? "bg-emerald-500" : "bg-amber-400"
                  }`}
                />
                <span className="font-medium text-slate-900">{def.name}</span>
                <span className="text-[11px] text-slate-500">
                  {live ? "Receiving data" : "Awaiting telemetry"}
                </span>
              </button>
            );
          })}
          {agent && (
            <button
              type="button"
              onClick={() => onSelectAgent("")}
              className="inline-flex items-center rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
            >
              Show all providers
            </button>
          )}
        </div>
      </div>

      {/* KPI Strip */}
      {loading ? (
        <div className="p-8 text-center text-sm text-slate-500">Loading workspace metrics…</div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label={`Active Seats (${days}d)`}
              tooltipKey="active_seats_overview"
              value={seats ? `${seats.summary.active_30d} / ${seats.summary.licensed_seats}` : "—"}
              subtext={
                seats ? `${seats.summary.utilization_pct.toFixed(0)}% utilization` : undefined
              }
            />
            <KpiCard
              label={`Total Spend (${days}d)`}
              tooltipKey="estimated_spend"
              value={spend ? formatUsd(spend.summary.total_cost_usd) : "—"}
              subtext={
                spend ? `${formatNumber(spend.summary.total_tokens)} total tokens` : undefined
              }
              accent="indigo"
            />
            <KpiCard
              label="Prompt Cache Hit Ratio"
              tooltipKey="cache_hit_ratio"
              value={cache ? `${cache.summary.cache_hit_ratio_pct.toFixed(1)}%` : "—"}
              subtext={
                cache
                  ? `${formatUsd(cache.summary.estimated_savings_usd)} est. saved`
                  : undefined
              }
              accent="emerald"
            />
            <KpiCard
              label={`API Requests (${days}d)`}
              tooltipKey="api_requests"
              value={spend ? formatNumber(spend.summary.total_requests) : "—"}
              subtext={
                spend && spend.by_model.length > 0
                  ? `Top: ${spend.by_model[0].model}`
                  : "No requests yet"
              }
            />
          </div>

          {/* Trend or Empty State */}
          {hasTelemetry && spend && spend.daily.length > 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
              <div className="mb-4 flex items-center justify-between">
                <div>
                  <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                    <span>Daily Spend Trend ({activeAgentLabel ?? "All Connected Agents"})</span>
                    <InfoTooltip tooltipKey="daily_spend_trend" />
                  </h2>
                  <p className="text-xs text-slate-500">
                    {activeAgentLabel
                      ? `USD spend filtered to ${activeAgentLabel}.`
                      : "Unified USD spend across all connected coding agents and providers."}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => onNavigate("spend")}
                  className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-800"
                >
                  Full breakdown
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              </div>
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={spend.daily}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="day" tick={{ fontSize: 11 }} stroke="#64748b" />
                    <YAxis
                      tick={{ fontSize: 11 }}
                      stroke="#64748b"
                      tickFormatter={(v) => `$${v}`}
                    />
                    <Tooltip
                      formatter={(val: number) => [formatUsd(Number(val)), "Spend"]}
                    />
                    <Area
                      type="monotone"
                      dataKey="cost_usd"
                      stroke="#4f46e5"
                      fill="#e0e7ff"
                      strokeWidth={2}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
              <h2 className="text-sm font-semibold text-slate-900">
                Waiting for your first OpenTelemetry event
              </h2>
              <p className="mx-auto mt-1 max-w-md text-xs text-slate-500">
                Point Claude Code, OpenAI Codex, Gemini CLI, or OpenRouter Broadcast at{" "}
                <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">
                  {setup?.public_url || "http://localhost:8000"}
                </code>{" "}
                and charts will populate automatically.
              </p>
              <div className="mt-4 flex items-center justify-center gap-2">
                <button
                  type="button"
                  onClick={onRedoOnboarding}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700"
                >
                  Open Onboarding Wizard
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate("setup")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  View Setup &amp; Keys
                </button>
              </div>
            </div>
          )}

          {/* Quick Navigation Cards */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {(
              [
                {
                  id: "seats" as const,
                  title: "Seat Utilization",
                  desc: "Active vs. dormant seats and reclaimable license spend.",
                  icon: Users,
                },
                {
                  id: "spend" as const,
                  title: "Spend & Tokens",
                  desc: "Cost and token breakdown by model, team, and developer.",
                  icon: DollarSign,
                },
                {
                  id: "cache" as const,
                  title: "Cache Efficiency",
                  desc: "Prompt cache hit ratio and estimated USD savings.",
                  icon: Gauge,
                },
                {
                  id: "adoption" as const,
                  title: "Weekly Adoption",
                  desc: "WAU, sessions, CLI vs. Desktop split, and tool usage.",
                  icon: Activity,
                },
              ] as const
            ).map(({ id, title, desc, icon: Icon }) => (
              <button
                key={id}
                type="button"
                onClick={() => onNavigate(id)}
                className="group flex flex-col rounded-xl border border-slate-200 bg-white p-4 text-left shadow-xs transition hover:border-indigo-300 hover:shadow-sm"
              >
                <div className="flex items-center justify-between">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
                    <Icon className="h-4 w-4" />
                  </div>
                  <ArrowRight className="h-4 w-4 text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-indigo-600" />
                </div>
                <div className="mt-3 text-sm font-semibold text-slate-900">{title}</div>
                <p className="mt-1 text-xs text-slate-500">{desc}</p>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
