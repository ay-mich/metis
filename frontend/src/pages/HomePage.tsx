import { useCallback } from "react";
import {
  ArrowRight,
  ShieldCheck,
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
import { AnalyticsError } from "../components/AnalyticsError";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { useLocalization } from "../lib/localization";
import { ReportExportLink } from "../components/ReportExportLink";
import { ChartCard, InfoTooltip, InsightsPanel, KpiCard, PageHeading } from "../components/ui";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import { INSIGHT_PAGES, type InsightTab } from "../lib/insightPages";
import { formatMoneyAxis } from "../lib/money";
import { useChartTheme } from "../lib/chartTheme";
import {
  api,
  formatNumber,
  formatMoney,
  formatCostCoverage,
  formatCacheSavings,
  formatKnownCost,
  knownCost,
  type InsightCard,
  type SetupResponse,
} from "../lib/api";

type NavTarget = InsightTab | "setup";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  selectedAgents: string[];
  setup: SetupResponse | null;
  canConfigure: boolean;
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
  canConfigure,
  onSelectAgents,
  onNavigate,
  onRedoOnboarding,
}: Props) {
  const chartTheme = useChartTheme();
  const { settings: { default_dormant_days: dormantDays }, formatChartDate } = useLocalization();
  const agentParam = selectedAgents.join(",");
  const seatsRequest = useAnalyticsData(useCallback(
    () => api.seats(days, dormantDays, team, agentParam, startDate, endDate),
    [days, dormantDays, team, agentParam, startDate, endDate]
  ));
  const spendRequest = useAnalyticsData(useCallback(
    () => api.spend(days, team, agentParam, startDate, endDate),
    [days, team, agentParam, startDate, endDate]
  ));
  const cacheRequest = useAnalyticsData(useCallback(
    () => api.cache(days, team, agentParam, startDate, endDate),
    [days, team, agentParam, startDate, endDate]
  ));
  const { data: seats } = seatsRequest;
  const { data: spend } = spendRequest;
  const { data: cache } = cacheRequest;
  const failedRequests = [
    { ...seatsRequest, label: "seat utilization" },
    { ...spendRequest, label: "spend" },
    { ...cacheRequest, label: "cache efficiency" },
  ].filter((request) => request.failed);
  const loading = [seatsRequest, spendRequest, cacheRequest].some(({ data, failed }) => !data && !failed);

  const enabledAgents = (setup?.enabled_agents ?? []).filter(isAgentId);
  const observedSet = new Set(setup?.observed_agents ?? []);
  const hasConfiguredProviders = Boolean(
    observedSet.size || (setup?.onboarding_completed && setup.enabled_agents.length)
  );
  const selectedSet = new Set(selectedAgents);
  const hasTelemetry = (spend?.summary.total_requests ?? 0) > 0;
  const topModel = spend?.by_model.reduce<NonNullable<typeof spend>["by_model"][number] | undefined>(
    (top, model) => !top || model.requests > top.requests ? model : top, undefined
  );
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
    const coverageCard = spend.insights.highlights.find((h) => h.id === "spend_cost_coverage");
    if (coverageCard) {
      executiveHighlights.push({ ...coverageCard, action: "Review pricing coverage", action_target: "spend" });
    }
    if (anomalyCard) {
      executiveHighlights.push({ ...anomalyCard, action: "Inspect Spend", action_target: "spend" });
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
      <PageHeading
        title={setup?.org_name ? `${setup.org_name} Overview` : "Metis Overview"}
        description="Unified, privacy-first analytics across all connected AI coding agents."
        actions={<ReportExportLink />}
      />

      {/* Connected Agents Bar */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-800">
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
            Selected Coding Agents &amp; Providers
            <InfoTooltip tooltipKey="connected_providers" />
          </div>
          {canConfigure && <button
            type="button"
            onClick={() => onNavigate("setup")}
            className="text-xs font-medium text-indigo-600 hover:text-indigo-800"
          >
            Manage in Settings →
          </button>}
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {setup === null ? (
            <span className="text-xs text-slate-400">Loading connected providers…</span>
          ) : enabledAgents.length === 0 ? (
            <span className="text-xs text-slate-500">
              {canConfigure ? "No coding agents selected yet. Choose your agents in Settings." : "No coding agents selected yet."}
            </span>
          ) : (
            enabledAgents.map((id) => {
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
            })
          )}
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

      {failedRequests.map(({ label, retry }) => (
        <AnalyticsError key={label} retry={retry}>{`Could not load ${label} metrics.`}</AnalyticsError>
      ))}

      {/* KPI Strip */}
      {loading ? (
        <div className="p-8 text-center text-sm text-slate-500">Loading workspace metrics…</div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label="Active Licensed Seats (30d)"
              tooltipKey="active_seats_overview"
              value={seats ? `${seats.summary.active_30d} / ${seats.summary.licensed_seats}` : "—"}
              subtext={
                seats ? `${seats.summary.utilization_pct.toFixed(0)}% utilization` : undefined
              }
            />
            <KpiCard
              label="Known API Spend"
              tooltipKey="estimated_spend"
              value={spend ? formatKnownCost(spend.summary.total_cost_usd, spend.summary.cost_coverage) : "—"}
              subtext={
                formatCostCoverage(spend?.summary.cost_coverage)
              }
              accent="indigo"
            />
            <KpiCard
              label="Prompt Cache Hit Ratio"
              tooltipKey="cache_hit_ratio"
              value={cache ? `${cache.summary.cache_hit_ratio_pct.toFixed(1)}%` : "—"}
              subtext={
                cache
                  ? `Estimated savings · ${formatCacheSavings(
                      cache.summary.estimated_savings_usd, cache.summary.cache_read_tokens, cache.summary.priced_cache_reads
                    )}`
                  : undefined
              }
              accent="emerald"
            />
            <KpiCard
              label="API Requests"
              tooltipKey="api_requests"
              value={spend ? formatNumber(spend.summary.total_requests) : "—"}
              subtext={
                topModel ? `Most requested: ${topModel.model}` : undefined
              }
            />
          </div>

          {executiveHighlights.length > 0 && (
            <InsightsPanel
              storageKey="home"
              title="At a Glance — Executive Insights"
              headline={executiveHeadline}
              highlights={executiveHighlights}
              onActionClick={(card) => {
                if (card.action_target && (canConfigure || card.action_target !== "setup")) {
                  onNavigate(card.action_target);
                }
              }}
            />
          )}

          {/* Trend or Empty State */}
          {hasTelemetry && spend && spend.daily.length > 0 ? (
            <ChartCard
              title={`Daily Known Spend (${activeAgentLabel ?? "All Connected Agents"})`}
              tooltipKey="daily_spend_trend"
              subtitle={
                activeAgentLabel
                  ? `Spend filtered to ${activeAgentLabel}.`
                  : "Recorded and estimated costs. Days with entirely unavailable costs appear as gaps."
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
                  <AreaChart data={spend.daily.map((day) => ({ ...day, cost_usd: knownCost(day.cost_usd, day.cost_coverage) }))}>
                    <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                    <XAxis
                      dataKey="day"
                      tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                      stroke={chartTheme.axisStroke}
                      tickFormatter={(v) => formatChartDate(v)}
                    />
                    <YAxis
                      tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                      stroke={chartTheme.axisStroke}
                      tickFormatter={formatMoneyAxis}
                    />
                    <Tooltip
                      contentStyle={chartTheme.tooltipContentStyle}
                      labelStyle={chartTheme.tooltipLabelStyle}
                      itemStyle={chartTheme.tooltipItemStyle}
                      labelFormatter={(label) => formatChartDate(label)}
                      formatter={(val: unknown) => [
                        val === null || val === undefined || Array.isArray(val)
                          ? "Unavailable"
                          : formatMoney(Number(val)),
                        "Spend",
                      ]}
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
          ) : spend ? (
            <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
              <h2 className="text-sm font-semibold text-slate-900">
                {hasConfiguredProviders ? "No API requests in this period" : "Waiting for your first OpenTelemetry event"}
              </h2>
              {hasConfiguredProviders ? (
                <p className="mt-1 text-xs text-slate-500">Change the date range or filters to find earlier activity.</p>
              ) : (
                <>
                  <p className="mx-auto mt-1 max-w-md text-xs text-slate-500">
                    Point Claude Code, OpenAI Codex, Gemini CLI, or OpenRouter Broadcast at{" "}
                    <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">
                      {setup?.public_url || "http://localhost:8000"}
                    </code>{" "}
                    and charts will populate automatically.
                  </p>
                  {canConfigure && <div className="mt-4 flex items-center justify-center gap-2">
                    {setup && (
                      <button
                        type="button"
                        onClick={onRedoOnboarding}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700"
                      >
                        Open Onboarding Wizard
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => onNavigate("setup")}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      View Setup &amp; Keys
                    </button>
                  </div>}
                </>
              )}
            </div>
          ) : null}

          {/* Quick Navigation Cards */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {INSIGHT_PAGES.map(({ id, label, description, icon: Icon }) => (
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
                <div className="mt-3 text-sm font-semibold text-slate-900">{label}</div>
                <p className="mt-1 text-xs text-slate-500">{description}</p>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
