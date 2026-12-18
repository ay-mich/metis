import { useMemo } from "react";
import { ChartLegend, DataTable, KpiCard, type Column } from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import { ImportedProviderReport } from "../components/ImportedReports";
import { InsightBars } from "../components/InsightBars";
import { formatNumber, type AdoptionRetentionRow, type DeepInsightSections } from "../lib/api";
import { formatLocalHour } from "../lib/displayTime";
import { useAppSettings, useLocalization } from "../lib/localization";

const DOW_LABELS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const HOURS = Array.from({ length: 24 }, (_, i) => i);
const HEAT_LEVELS = ["No requests", "Under 25%", "25% to under 50%", "50% to under 75%", "75% to 100%"];
const COHORT_TIERS = [
  { key: "power", label: "Power" },
  { key: "regular", label: "Regular" },
  { key: "casual", label: "Casual" },
  { key: "dormant", label: "Dormant" },
] as const;

const COHORT_COLORS: Record<string, { bar: string; badge: string }> = {
  power: { bar: "bg-indigo-600", badge: "bg-indigo-50 text-indigo-700 border-indigo-200" },
  regular: { bar: "bg-emerald-500", badge: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  casual: { bar: "bg-amber-400", badge: "bg-amber-50 text-amber-800 border-amber-200" },
  dormant: { bar: "bg-slate-300", badge: "bg-slate-100 text-slate-600 border-slate-200" },
};

function heatCellClass(requests: number, peak: number): string {
  if (requests <= 0 || peak <= 0) return "metis-heat-0";
  const ratio = requests / peak;
  if (ratio >= 0.75) return "metis-heat-4";
  if (ratio >= 0.5) return "metis-heat-3";
  if (ratio >= 0.25) return "metis-heat-2";
  return "metis-heat-1";
}

function AdoptionMaturityCohorts({ cohorts }: Pick<DeepInsightSections["adoption"], "cohorts">) {
  return (
    <section id="adoption-cohorts" className="scroll-mt-6 space-y-6" tabIndex={-1} aria-label="Adoption maturity cohorts">
      <ChartCard title="Adoption Maturity Cohorts" tooltipKey="adoption_cohorts"
        headerRight={(
          <span className="text-xs tabular-nums text-slate-500">
            {cohorts.total_seats.toLocaleString()} total seats in scope
          </span>
        )}>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {cohorts.summary.map((c) => {
            const style = COHORT_COLORS[c.tier] ?? COHORT_COLORS.dormant;
            return (
              <div
                key={c.tier}
                className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 text-xs"
              >
                <div className="flex items-center justify-between">
                  <span
                    className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold ${style.badge}`}
                  >
                    {c.label}
                  </span>
                  <span className="font-semibold tabular-nums text-slate-900">{c.pct}%</span>
                </div>
                <div className="mt-2 text-lg font-semibold tabular-nums text-slate-900">
                  {c.users.toLocaleString()} seats
                </div>
                <div className="mt-0.5 text-[11px] tabular-nums text-slate-500">
                  {formatNumber(c.total_requests)} requests
                </div>
              </div>
            );
          })}
        </div>

        {cohorts.total_seats === 0 && (
          <p className="mt-4 text-xs text-slate-500">No seats match the current team filters.</p>
        )}
      </ChartCard>

      {cohorts.by_team.length > 0 && (
        <ChartCard title="Team Cohort Distribution" tooltipKey="team_cohort_distribution"
          footer={<ChartLegend items={COHORT_TIERS.map(({ key, label }) => ({
            label, marker: "bar", swatchClassName: COHORT_COLORS[key].bar,
          }))} />}>
          <div className="space-y-2">
            {cohorts.by_team.map((t) => {
              const total = Math.max(1, t.total);
              return (
                <div key={t.team_name} className="grid grid-cols-12 items-center gap-3 text-xs">
                  <div className="col-span-3 truncate font-medium text-slate-700">
                    {t.team_name}
                  </div>
                  <div
                    className="col-span-7 flex h-3 overflow-hidden rounded-full bg-slate-100"
                    role="img"
                    aria-label={`${t.team_name}: ${t.power} power, ${t.regular} regular, ${t.casual} casual, ${t.dormant} dormant`}
                  >
                    {COHORT_TIERS.map(({ key, label }) => <div key={key} className={COHORT_COLORS[key].bar}
                      style={{ width: `${(t[key] / total) * 100}%` }} title={`${label}: ${t[key]}`} />)}
                  </div>
                  <div className="col-span-2 whitespace-nowrap text-right text-[11px] tabular-nums text-slate-500">
                    {t.total.toLocaleString()} seats
                  </div>
                </div>
              );
            })}
          </div>
        </ChartCard>
      )}
    </section>
  );
}

export function AdoptionPatterns({ heatmap, cohorts, adoption_retention: retention = [], adoption_mix: mix, imported_adoption: imported = [] }:
  DeepInsightSections["adoption"]) {
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const retentionColumns: Column<AdoptionRetentionRow>[] = [
    { key: "week", label: "First-use week", tooltipKey: "retention_cohort", sortValue: (r) => r.cohort_week,
      render: (r) => formatChartDate(r.cohort_week) },
    { key: "new", label: "First observed", tooltipKey: "retention_cohort", align: "right",
      sortValue: (r) => r.new_developers, render: (r) => r.new_developers.toLocaleString() },
    ...([ ["two", "Week 2", "retention_week_two"], ["four", "Week 4", "retention_week_four"] ] as const).map(
      ([week, label, tooltipKey]): Column<AdoptionRetentionRow> => ({
        key: week, label, tooltipKey, align: "right", cellClassName: "tabular-nums whitespace-nowrap",
        sortValue: (r) => r[`eligible_week_${week}`] ? r[`retained_week_${week}`] / r[`eligible_week_${week}`] : null,
        render: (r) => {
          const eligible = r[`eligible_week_${week}`];
          const retained = r[`retained_week_${week}`];
          return eligible ? `${Math.round(100 * retained / eligible)}% (${retained.toLocaleString()} / ${eligible.toLocaleString()})` : "Window still open";
        },
      }),
    ),
  ];
  const heatmapMap = useMemo(() => {
    const map = new Map<string, { requests: number; active_users: number }>();
    for (const c of heatmap.cells) {
      map.set(`${c.dow}-${c.hour}`, { requests: c.requests, active_users: c.active_users });
    }
    return map;
  }, [heatmap.cells]);

  return (
    <div className="space-y-6">
      <section id="adoption-patterns" className="scroll-mt-6" tabIndex={-1} aria-label="Activity patterns">
        <ChartCard
          title={`Activity Cadence Heatmap (${heatmap.timezone || appSettings.timezone || "UTC"})`}
          tooltipKey="cadence_heatmap"
          isEmpty={heatmap.cells.length === 0}
          emptyMessage="No request activity in this date range."
          footer={heatmap.cells.length > 0 && <div className="space-y-1">
            <p className="text-[11px] font-semibold text-slate-700">Request volume compared with the busiest cell</p>
            <ChartLegend label="Request volume scale" items={HEAT_LEVELS.map((label, level) => ({
              label, marker: "bar", swatchClassName: `metis-heat-${level}`,
            }))} />
          </div>}
          headerRight={
            heatmap.peak_dow !== null && heatmap.peak_hour !== null ? (
              <span className="text-[11px] tabular-nums text-slate-500">
                Peak: {DOW_LABELS[heatmap.peak_dow]} {formatLocalHour(heatmap.peak_hour, appSettings.time_format)}{" "}
                ({heatmap.peak_requests.toLocaleString()} reqs)
              </span>
            ) : undefined
          }
        >
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Hourly activity by day">
            <div className="min-w-[460px] space-y-1">
              <div className="grid grid-cols-[36px_repeat(24,minmax(0,1fr))] gap-1 text-[9px] text-slate-400">
                <div />
                {HOURS.map((h) => (
                  <div key={h} className="whitespace-nowrap text-center tabular-nums">
                    {h % 3 === 0 ? formatLocalHour(h, appSettings.time_format) : ""}
                  </div>
                ))}
              </div>
              {(appSettings.week_starts_on === "monday"
                ? [1, 2, 3, 4, 5, 6, 0]
                : [0, 1, 2, 3, 4, 5, 6]
              ).map((dow) => {
                const dayLabel = DOW_LABELS[dow];
                const tzLabel = heatmap.timezone || appSettings.timezone || "UTC";
                return (
                  <div
                    key={dayLabel}
                    className="grid grid-cols-[36px_repeat(24,minmax(0,1fr))] items-center gap-1"
                  >
                    <div className="text-[10px] font-medium text-slate-500">{dayLabel}</div>
                    {HOURS.map((h) => {
                      const cell = heatmapMap.get(`${dow}-${h}`);
                      const reqs = cell?.requests ?? 0;
                      const users = cell?.active_users ?? 0;
                      return (
                        <div
                          key={h}
                          title={`${dayLabel} ${formatLocalHour(h, appSettings.time_format)} ${tzLabel} — ${reqs} requests, ${users} active users`}
                          className={`h-5 rounded-[3px] transition ${heatCellClass(reqs, heatmap.peak_requests)}`}
                        />
                      );
                    })}
                  </div>
                );
              })}
            </div>
          </div>
        </ChartCard>
      </section>

      <AdoptionMaturityCohorts cohorts={cohorts} />

      <section id="adoption-retention" className="scroll-mt-6 space-y-6" tabIndex={-1} aria-label="First-use retention">
        {mix && <div className="grid gap-4 sm:grid-cols-2">
          <KpiCard label="Multi-Provider Developers" tooltipKey="adoption_provider_overlap"
            value={mix.active_developers ? (mix.multi_provider_developers ?? 0).toLocaleString() : "—"}
            subtext={mix.active_developers ? `Of ${mix.active_developers.toLocaleString()} active developers` : "No developers in scope"} />
          <KpiCard label="Reactivated Developers" tooltipKey="adoption_reactivation"
            value={mix.active_developers ? (mix.returning_developers ?? 0).toLocaleString() : "—"}
            subtext="Returned after at least 28 days" />
        </div>}
        <InsightBars title="Retention by First-Use Week" tooltipKey="retention_chart" unit="%"
          exportFilename="metis-adoption-retention-chart"
          exportCsv={() => ({
            headers: ["First-Use Week", "Week 2 Retention (%)", "Week 4 Retention (%)"],
            rows: retention
              .filter((row) => row.eligible_week_two || row.eligible_week_four)
              .sort((a, b) => b.cohort_week.localeCompare(a.cohort_week))
              .slice(0, 8)
              .map((row) => [
                row.cohort_week,
                row.eligible_week_two ? Number(((100 * row.retained_week_two) / row.eligible_week_two).toFixed(1)) : null,
                row.eligible_week_four ? Number(((100 * row.retained_week_four) / row.eligible_week_four).toFixed(1)) : null,
              ]),
          })}
          emptyMessage={retention.length ? "The observed cohorts are still in their follow-up windows." : "No first-use cohorts in this date range."}
          rows={retention.filter((row) => row.eligible_week_two || row.eligible_week_four)
            .sort((a, b) => b.cohort_week.localeCompare(a.cohort_week)).slice(0, 8).map((row) => ({
              label: formatChartDate(row.cohort_week),
              weekTwo: row.eligible_week_two ? 100 * row.retained_week_two / row.eligible_week_two : null,
              weekFour: row.eligible_week_four ? 100 * row.retained_week_four / row.eligible_week_four : null,
            }))}
          series={[{ key: "weekTwo", label: "Week 2", color: "indigo" }, { key: "weekFour", label: "Week 4", color: "emerald" }]} />
        <DataTable title="First-Use Retention" titleTooltipKey="retention_table" rows={retention}
          columns={retentionColumns} rowKey={(r) => r.cohort_week} defaultSortKey="week" defaultSortDir="desc"
          exportFilename="metis-adoption-retention.csv"
          exportRows={(rows) => ({
            headers: [
              "First-Use Week",
              "First Observed",
              "Week 2 Eligible",
              "Week 2 Retained",
              "Week 2 Retention (%)",
              "Week 4 Eligible",
              "Week 4 Retained",
              "Week 4 Retention (%)",
            ],
            rows: rows.map((r) => [
              r.cohort_week,
              r.new_developers,
              r.eligible_week_two,
              r.retained_week_two,
              r.eligible_week_two ? Number(((100 * r.retained_week_two) / r.eligible_week_two).toFixed(1)) : null,
              r.eligible_week_four,
              r.retained_week_four,
              r.eligible_week_four ? Number(((100 * r.retained_week_four) / r.eligible_week_four).toFixed(1)) : null,
            ]),
          })}
          emptyMessage="No first-observed developers in this date range." />
      </section>

      <ImportedProviderReport rows={imported} kind="adoption" />
    </div>
  );
}
