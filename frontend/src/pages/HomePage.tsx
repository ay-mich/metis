import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  Eye,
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
import { InfoTooltip, InsightsPanel, KpiCard, PageHeading } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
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
  type ContentCapturesResponse,
  type InsightCard,
  type SetupResponse,
} from "../lib/api";

type NavTarget = InsightTab | "setup" | "captures";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  selectedAgents: string[];
  setup: SetupResponse | null;
  canConfigure: boolean;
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
  onNavigate,
  onRedoOnboarding,
}: Props) {
  const chartTheme = useChartTheme();
  const { settings: { default_dormant_days: dormantDays }, formatChartDate } = useLocalization();
  const agentParam = selectedAgents.join(",");
  const seatsRequest = useAnalyticsData(useCallback(
    (signal: AbortSignal) => api.seats(days, dormantDays, team, agentParam, startDate, endDate, signal),
    [days, dormantDays, team, agentParam, startDate, endDate]
  ));
  const spendRequest = useAnalyticsData(useCallback(
    (signal: AbortSignal) => api.spend(days, team, agentParam, startDate, endDate, signal),
    [days, team, agentParam, startDate, endDate]
  ));
  const cacheRequest = useAnalyticsData(useCallback(
    (signal: AbortSignal) => api.cache(days, team, agentParam, startDate, endDate, signal),
    [days, team, agentParam, startDate, endDate]
  ));
  const { data: seats } = seatsRequest;
  const { data: spend } = spendRequest;
  const { data: cache } = cacheRequest;
  const [capturesData, setCapturesData] = useState<ContentCapturesResponse | null>(null);
  const fullCaptureActive = setup?.privacy_mode === "full_capture" && canConfigure;

  useEffect(() => {
    if (!fullCaptureActive) {
      setCapturesData(null);
      return;
    }
    const controller = new AbortController();
    api
      .contentCaptures({
        days,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        provider: agentParam || undefined,
        team: team || undefined,
        limit: 1,
      }, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setCapturesData(res);
      })
      .catch(() => {
        if (!controller.signal.aborted) setCapturesData(null);
      });
    return () => {
      controller.abort();
    };
  }, [fullCaptureActive, days, startDate, endDate, agentParam, team]);
  const failedRequests = [
    { ...seatsRequest, label: "seat utilization" },
    { ...spendRequest, label: "spend" },
    { ...cacheRequest, label: "cache efficiency" },
  ].filter((request) => request.failed);
  const loading = [seatsRequest, spendRequest, cacheRequest].some(({ data, failed }) => !data && !failed);

  const observedSet = new Set(setup?.observed_agents ?? []);
  const hasConfiguredProviders = Boolean(
    observedSet.size || (setup?.onboarding_completed && setup.enabled_agents.length)
  );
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
  if (capturesData?.insights?.highlights && capturesData.total_count > 0) {
    const hygieneCard = capturesData.insights.highlights.find(
      (h) => h.id === "capture_sensitive_hygiene"
    );
    const retryCard = capturesData.insights.highlights.find(
      (h) => h.id === "capture_retry_friction"
    );
    const intentCard = capturesData.insights.highlights.find(
      (h) => h.id === "capture_dominant_intent"
    );
    if (hygieneCard) {
      executiveHighlights.push({
        ...hygieneCard,
        action: "Inspect Prompt Captures",
        action_target: "captures",
      });
    } else if (retryCard) {
      executiveHighlights.push({
        ...retryCard,
        action: "Inspect Prompt Captures",
        action_target: "captures",
      });
    }
    if (intentCard) {
      executiveHighlights.push({
        ...intentCard,
        action: "Inspect Prompt Captures",
        action_target: "captures",
      });
    }
  }
  const executiveHeadline =
    spend?.insights?.headline ||
    seats?.insights?.headline ||
    cache?.insights?.headline ||
    "Connect an agent or switch to Demo mode to see automated insights.";

  return (
    <div className="space-y-6">
      <PageHeading
        title={setup?.org_name ? `${setup.org_name} Overview` : "Metis Overview"}
        description={
          fullCaptureActive
            ? "Unified telemetry and opt-in prompt analytics across all connected AI coding agents."
            : "Unified, privacy-first analytics across all connected AI coding agents."
        }
        actions={<ReportExportLink />}
      />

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
              value={
                cache &&
                cache.summary.cache_read_tokens +
                  cache.summary.cache_creation_tokens +
                  cache.summary.uncached_input_tokens >
                  0
                  ? `${cache.summary.cache_hit_ratio_pct.toFixed(1)}%`
                  : "—"
              }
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
                if (
                  card.action_target &&
                  (canConfigure || (card.action_target !== "setup" && card.action_target !== "captures"))
                ) {
                  onNavigate(card.action_target);
                }
              }}
            />
          )}

          {fullCaptureActive && capturesData && capturesData.total_count > 0 && (
            <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-indigo-200 bg-indigo-50/40 px-5 py-4">
              <div className="min-w-0 space-y-1">
                <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                  <Eye className="h-4 w-4 text-indigo-600" aria-hidden="true" />
                  <span>Prompt Intelligence</span>
                  <InfoTooltip tooltipKey="home_prompt_intelligence" />
                </div>
                <p className="text-xs text-slate-600">
                  <span className="font-medium tabular-nums text-slate-900">
                    {formatNumber(capturesData.total_count)}
                  </span>{" "}
                  captured payload{capturesData.total_count === 1 ? "" : "s"} across{" "}
                  <span className="font-medium tabular-nums text-slate-900">
                    {capturesData.summary.unique_sessions.toLocaleString()}
                  </span>{" "}
                  session{capturesData.summary.unique_sessions === 1 ? "" : "s"}
                  {capturesData.insights.metrics.dominant_intent
                    ? ` · Top workflow: ${capturesData.insights.metrics.dominant_intent} (${capturesData.insights.metrics.dominant_intent_share_pct.toFixed(1)}%)`
                    : ""}
                  {capturesData.summary.avg_prompt_chars > 0
                    ? ` · Avg prompt: ${capturesData.summary.avg_prompt_chars.toLocaleString()} chars`
                    : ""}
                  {capturesData.summary.duplicate_prompt_count > 0
                    ? ` · Retry rate: ${capturesData.summary.duplicate_prompt_rate_pct.toFixed(1)}%`
                    : ""}
                </p>
              </div>
              <button
                type="button"
                onClick={() => onNavigate("captures")}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
              >
                Open Prompt Captures
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </section>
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
                      formatter={(val: unknown) =>
                        val === null || val === undefined || Array.isArray(val)
                          ? "Unavailable"
                          : formatMoney(Number(val))}
                    />
                    <Area
                      type="monotone"
                      dataKey="cost_usd"
                      name="Known spend"
                      stroke={chartTheme.series.indigo}
                      fill={chartTheme.areaFill.indigo}
                      strokeWidth={2}
                      dot={{ r: 3 }}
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
