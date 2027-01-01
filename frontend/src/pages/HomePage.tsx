import { useCallback } from "react";
import { ArrowRight, Eye } from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AnalyticsError } from "../components/AnalyticsError";
import { ChartCard } from "../components/ui/ChartCard";
import { Button, EmptyState, InfoTooltip, InsightsPanel, KpiCard, PageHeading, ReportSkeleton } from "../components/ui";
import { api, formatNumber, type SetupResponse } from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { useLocalization } from "../lib/localization";
import { buildPctDelta, windowDeltaContext } from "../lib/periodDelta";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface Props {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  selectedAgents: string[];
  setup: SetupResponse | null;
  canConfigure: boolean;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onNavigate: (tab: "adoption" | "seats" | "setup" | "captures") => void;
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
  hasActiveFilters = false,
  onClearFilters,
  onNavigate,
  onRedoOnboarding,
}: Props) {
  const chartTheme = useChartTheme();
  const { settings: { default_dormant_days: dormantDays }, formatChartDate } = useLocalization();
  const agent = selectedAgents.join(",");
  const { data: seats, failed: seatsFailed, retry: retrySeats } = useAnalyticsData(useCallback(
    (signal: AbortSignal) => api.seats(days, dormantDays, team, agent, startDate, endDate, signal),
    [days, dormantDays, team, agent, startDate, endDate]
  ));
  const { data: activity, failed: activityFailed, retry: retryActivity } = useAnalyticsData(useCallback(
    (signal: AbortSignal) => api.adoption(days, team, agent, startDate, endDate, "day", signal),
    [days, team, agent, startDate, endDate]
  ));
  const daily = activity?.periods ?? [];
  const requests = activity?.summary?.requests ?? daily.reduce((sum, day) => sum + day.requests, 0);
  const windowDays = activity?.days ?? days;
  const deltaContext = windowDeltaContext(windowDays);
  const hasActivity = requests > 0 || (activity?.total_tool_calls ?? 0) > 0 || daily.some((day) => day.active_users > 0);
  const hasConfiguredAgents = Boolean(setup?.observed_agents.length || setup?.onboarding_completed);
  const captureEnabled = canConfigure && setup?.privacy_mode === "full_capture";
  const seatHighlight = seats?.insights?.highlights.find((item) => item.id === "seat_reclamation" || item.id === "seat_stickiness");
  const activityHighlight = activity?.insights?.highlights[0];
  const groups = [
    ...(seatHighlight ? [{
      storageKey: "seats",
      highlights: [{ ...seatHighlight, action: "Review seat utilization", action_target: "seats" as const }],
    }] : []),
    ...(activityHighlight ? [{
      storageKey: "adoption",
      highlights: [{ ...activityHighlight, action: "Review adoption", action_target: "adoption" as const }],
    }] : []),
  ];

  return (
    <div className="space-y-6">
      <PageHeading title="Workspace Overview" description="Adoption and usage across connected AI coding agents." />

      {seatsFailed && <AnalyticsError retry={retrySeats}>Could not load seat utilization.</AnalyticsError>}
      {activityFailed && <AnalyticsError retry={retryActivity}>Could not load agent activity.</AnalyticsError>}

      {!seats && !seatsFailed && !activity && !activityFailed ? (
        <ReportSkeleton label="Loading workspace overview…" kpiCount={3} charts={2} showTable={false} />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <KpiCard
              label="Active Licensed Seats (30d)"
              tooltipKey="active_seats_overview"
              value={seats ? `${seats.summary.active_30d} / ${seats.summary.licensed_seats}` : "—"}
              delta={seats ? buildPctDelta(seats.summary.active_30d, seats.previous_summary?.active_30d, {
                context: "vs prior 30d",
                polarity: "up-good",
                metricLabel: "Active licensed seats",
              }) : undefined}
              subtext={seats ? `${seats.summary.utilization_pct.toFixed(0)}% utilization` : undefined}
            />
            <KpiCard
              label="API Requests"
              tooltipKey="api_requests"
              value={activity ? formatNumber(requests) : "—"}
              delta={activity ? buildPctDelta(requests, activity.previous_summary?.requests, {
                context: deltaContext,
                polarity: "neutral",
                metricLabel: "API requests",
              }) : undefined}
              accent="indigo"
            />
            <KpiCard
              label="Tool Calls"
              tooltipKey="tool_calls_count"
              value={activity ? formatNumber(activity.total_tool_calls) : "—"}
              delta={activity ? buildPctDelta(activity.total_tool_calls, activity.previous_summary?.total_tool_calls, {
                context: deltaContext,
                polarity: "neutral",
                metricLabel: "Tool calls",
              }) : undefined}
              accent="emerald"
            />
          </div>

          {groups.length > 0 && (
            <InsightsPanel
              title="Workspace Insights"
              headline={seats?.insights?.headline || activity?.insights?.headline || "Review activity and seat utilization."}
              groups={groups}
              onActionClick={(card) => {
                if (card.action_target === "seats" || card.action_target === "adoption") onNavigate(card.action_target);
              }}
            />
          )}

          {activity ? (
            hasActivity ? (
              <div className="grid min-w-0 gap-4 xl:grid-cols-2">
                {([
                  { field: "active_users", title: "Daily Active Developers", tooltip: "overview_active_developers", color: chartTheme.series.indigo },
                  { field: "requests", title: "Daily API Requests", tooltip: "overview_daily_requests", color: chartTheme.series.emerald },
                ] as const).map(({ field, title, tooltip, color }) => (
                  <ChartCard
                    key={field}
                    title={title}
                    tooltipKey={tooltip}
                    isEmpty={!daily.some((day) => day[field] > 0)}
                    exportFilename={`metis-home-${field}`}
                    exportCsv={() => ({
                      headers: ["Date", field === "requests" ? "API Requests" : "Active Developers"],
                      rows: daily.map((day) => [day.period_start, day[field]]),
                    })}
                  >
                    <div className="h-56">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={daily}>
                          <CartesianGrid stroke={chartTheme.gridStroke} strokeDasharray="3 3" />
                          <XAxis dataKey="period_start" tickFormatter={(value) => formatChartDate(value)} tick={{ fontSize: 11, fill: chartTheme.tickFill }} />
                          <YAxis allowDecimals={false} tickFormatter={formatNumber} tick={{ fontSize: 11, fill: chartTheme.tickFill }} />
                          <Tooltip
                            contentStyle={chartTheme.tooltipContentStyle}
                            labelFormatter={formatChartDate}
                            formatter={(value) => typeof value === "number" ? formatNumber(value) : value}
                          />
                          <Bar dataKey={field} name={field === "requests" ? "Requests" : "Active developers"} fill={color} radius={[3, 3, 0, 0]} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </ChartCard>
                ))}
              </div>
            ) : (
              <EmptyState
                title={
                  hasActiveFilters
                    ? "No agent activity matches the current filters"
                    : hasConfiguredAgents
                      ? "No agent activity in this period"
                      : "Waiting for your first OpenTelemetry event"
                }
                description={
                  hasActiveFilters
                    ? "Try clearing active filters or choosing a wider date range."
                    : hasConfiguredAgents
                      ? "Try a wider date range or send new telemetry from a connected agent."
                      : "Connect a coding agent to see activity here."
                }
                hasActiveFilters={hasActiveFilters}
                onClearFilters={onClearFilters}
                onOpenSetup={() => onNavigate("setup")}
                canConfigure={canConfigure}
                actions={
                  !hasActiveFilters && !hasConfiguredAgents && canConfigure && setup ? (
                    <Button variant="primary" onClick={onRedoOnboarding}>
                      Open Onboarding
                    </Button>
                  ) : undefined
                }
              />
            )
          ) : !activityFailed && (
            <ReportSkeleton label="Loading agent activity…" kpiCount={0} charts={2} showTable={false} />
          )}
        </>
      )}

      {captureEnabled && (
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-200 bg-indigo-50/40 px-4 py-3">
          <div className="min-w-0">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <Eye className="h-4 w-4 text-indigo-600" aria-hidden="true" />
              Prompt Intelligence
              <InfoTooltip tooltipKey="home_prompt_intelligence" />
            </h2>
            <p className="mt-0.5 text-xs text-slate-600">Content capture is enabled for this workspace.</p>
          </div>
          <button type="button" onClick={() => onNavigate("captures")} className="inline-flex items-center gap-1 text-xs font-medium text-indigo-700 hover:underline">
            Open Prompt Captures
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </section>
      )}
    </div>
  );
}
