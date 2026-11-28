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
import { ChartCard, InfoTooltip, InsightsPanel, KpiCard } from "../components/ui";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import { useChartTheme } from "../lib/chartTheme";
import {
  api,
  formatNumber,
  formatUsd,
  type CacheResponse,
  type InsightCard,
  type SeatsResponse,
  type SetupResponse,
  type SpendResponse,
} from "../lib/api";

type NavTarget = "seats" | "spend" | "cache" | "adoption" | "setup";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  selectedAgents: string[];
  setup: SetupResponse | null;
  onSelectAgents: (agents: string[]) => void;
  onNavigate: (tab: NavTarget) => void;
  onRedoOnboarding: () => void;
}

export function HomePage({
  days,
  startDate,
  endDate,
  team,
  selectedAgents,
  setup,
  onSelectAgents,
  onNavigate,
  onRedoOnboarding,
}: Props) {
  const chartTheme = useChartTheme();
  const [seats, setSeats] = useState<SeatsResponse | null>(null);
  const [spend, setSpend] = useState<SpendResponse | null>(null);
  const [cache, setCache] = useState<CacheResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const agentParam = selectedAgents.join(",");

  useEffect(() => {
    setLoading(true);
    Promise.all([
      api.seats(days, 14, team, agentParam, startDate, endDate).catch(() => null),
      api.spend(days, team, agentParam, startDate, endDate).catch(() => null),
      api.cache(days, team, agentParam, startDate, endDate).catch(() => null),
    ])
      .then(([seatsRes, spendRes, cacheRes]) => {
        setSeats(seatsRes);
        setSpend(spendRes);
        setCache(cacheRes);
      })
      .finally(() => setLoading(false));
  }, [days, startDate, endDate, team, agentParam]);

  const enabledAgents = (setup?.enabled_agents ?? ["claude_code"]).filter(isAgentId);
  const observedSet = new Set(setup?.observed_agents ?? []);
  const selectedSet = new Set(selectedAgents);
  const hasTelemetry = (spend?.summary.total_requests ?? 0) > 0;
  const activeAgentLabel =
    selectedAgents.length === 0
      ? null
      : selectedAgents
          .map((id) => (isAgentId(id) ? AGENT_BY_ID[id].name : id))
          .join(", ");

  // Synthesize top cross-workspace insights from already-loaded Seats, Spend, and Cache data
  const executiveHighlights: InsightCard[] = [];
  if (spend?.insights?.highlights) {
    const forecastCard = spend.insights.highlights.find((h) => h.id === "spend_forecast");
    const anomalyCard = spend.insights.highlights.find((h) => h.id === "spend_anomaly");
    if (anomalyCard) {
      executiveHighlights.push({ ...anomalyCard, action: "Inspect Spend & Tokens", action_target: "spend" });
    }
    if (forecastCard) {
      executiveHighlights.push({ ...forecastCard, action: "View Spend Forecast", action_target: "spend" });
    }
  }
  if (seats?.insights?.highlights) {
    const reclaimCard = seats.insights.highlights.find((h) => h.id === "seat_reclamation");
    const stickyCard = seats.insights.highlights.find((h) => h.id === "seat_stickiness");
    if (reclaimCard) {
      executiveHighlights.push({ ...reclaimCard, action: "Review Dormant Seats", action_target: "seats" });
    } else if (stickyCard) {
      executiveHighlights.push({ ...stickyCard, action: "Open Seat Utilization", action_target: "seats" });
    }
  }
  if (cache?.insights?.highlights) {
    const upsideCard = cache.insights.highlights.find((h) => h.id === "cache_upside");
    const healthCard = cache.insights.highlights.find((h) => h.id === "cache_health");
    if (upsideCard) {
      executiveHighlights.push({ ...upsideCard, action: "Inspect Cache Efficiency", action_target: "cache" });
    } else if (healthCard) {
      executiveHighlights.push({ ...healthCard, action: "Inspect Cache Efficiency", action_target: "cache" });
    }
  }
  const executiveHeadline =
    spend?.insights?.headline ||
    seats?.insights?.headline ||
    cache?.insights?.headline ||
    "Connect an agent or switch to Demo mode to see automated insights.";

  const toggleHomeAgent = (id: string) => {
    if (selectedSet.has(id)) {
      onSelectAgents(selectedAgents.filter((a) => a !== id));
    } else {
      onSelectAgents([...selectedAgents, id]);
    }
  };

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
            const selected = selectedSet.has(id);
            return (
              <button
                key={id}
                type="button"
                aria-pressed={selected}
                onClick={() => toggleHomeAgent(id)}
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
          {selectedAgents.length > 0 && (
            <button
              type="button"
              onClick={() => onSelectAgents([])}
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
          {executiveHighlights.length > 0 && (
            <InsightsPanel
              storageKey="home"
              title="At a Glance — Executive Insights"
              headline={executiveHeadline}
              highlights={executiveHighlights}
              onActionClick={(card) => {
                if (card.action_target) onNavigate(card.action_target);
              }}
            />
          )}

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
            <ChartCard
              title={`Daily Spend Trend (${activeAgentLabel ?? "All Connected Agents"})`}
              tooltipKey="daily_spend_trend"
              subtitle={
                activeAgentLabel
                  ? `USD spend filtered to ${activeAgentLabel}.`
                  : "Unified USD spend across all connected coding agents and providers."
              }
              headerRight={
                <button
                  type="button"
                  onClick={() => onNavigate("spend")}
                  className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-800"
                >
                  Full breakdown
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              }
            >
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={spend.daily}>
                    <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                    <XAxis
                      dataKey="day"
                      tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                      stroke={chartTheme.axisStroke}
                    />
                    <YAxis
                      tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                      stroke={chartTheme.axisStroke}
                      tickFormatter={(v) => `$${v}`}
                    />
                    <Tooltip
                      contentStyle={chartTheme.tooltipContentStyle}
                      labelStyle={chartTheme.tooltipLabelStyle}
                      itemStyle={chartTheme.tooltipItemStyle}
                      formatter={(val: number) => [formatUsd(Number(val)), "Spend"]}
                    />
                    <Area
                      type="monotone"
                      dataKey="cost_usd"
                      stroke={chartTheme.series.indigo}
                      fill={chartTheme.areaFill.indigo}
                      strokeWidth={2}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </ChartCard>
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
