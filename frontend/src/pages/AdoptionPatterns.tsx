import { useMemo } from "react";
import { Clock, Users } from "lucide-react";
import { ChartCard, InfoTooltip } from "../components/ui";
import { formatNumber, type DeepInsightSections } from "../lib/api";
import { formatLocalHour } from "../lib/displayTime";
import { useAppSettings } from "../lib/localization";

const DOW_LABELS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const HOURS = Array.from({ length: 24 }, (_, i) => i);

const COHORT_COLORS: Record<string, { bar: string; badge: string }> = {
  power: { bar: "bg-indigo-600", badge: "bg-indigo-50 text-indigo-700 border-indigo-200" },
  regular: { bar: "bg-emerald-500", badge: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  casual: { bar: "bg-amber-400", badge: "bg-amber-50 text-amber-800 border-amber-200" },
  dormant: { bar: "bg-slate-200", badge: "bg-slate-100 text-slate-600 border-slate-200" },
};

function heatCellClass(requests: number, peak: number): string {
  if (requests <= 0 || peak <= 0) return "metis-heat-0";
  const ratio = requests / peak;
  if (ratio >= 0.75) return "metis-heat-4";
  if (ratio >= 0.5) return "metis-heat-3";
  if (ratio >= 0.25) return "metis-heat-2";
  return "metis-heat-1";
}

export function AdoptionPatterns({ heatmap, cohorts }: DeepInsightSections["adoption"]) {
  const appSettings = useAppSettings();
  const heatmapMap = useMemo(() => {
    const map = new Map<string, { requests: number; active_users: number }>();
    for (const c of heatmap.cells) {
      map.set(`${c.dow}-${c.hour}`, { requests: c.requests, active_users: c.active_users });
    }
    return map;
  }, [heatmap.cells]);

  return (
    <div className="space-y-6">
      <ChartCard
        title={`Activity Cadence Heatmap (${heatmap.timezone || appSettings.timezone || "UTC"})`}
        tooltipKey="cadence_heatmap"
        icon={<Clock className="h-4 w-4" />}
        isEmpty={heatmap.cells.length === 0}
        emptyMessage="No request activity in this date range."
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

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <Users className="h-4 w-4 text-indigo-600" />
            <h2 className="text-sm font-semibold text-slate-900">Adoption Maturity Cohorts</h2>
            <InfoTooltip tooltipKey="adoption_cohorts" />
          </div>
          <span className="text-xs tabular-nums text-slate-500">
            {cohorts.total_seats.toLocaleString()} total seats in scope
          </span>
        </div>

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
          <p className="text-xs text-slate-500">No seats match the current team filters.</p>
        )}

        {cohorts.by_team.length > 0 && (
          <div className="space-y-2 pt-1">
            <div className="text-[11px] font-medium text-slate-500">Team Cohort Distribution</div>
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
                      <div
                        className="bg-indigo-600"
                        style={{ width: `${(t.power / total) * 100}%` }}
                        title={`Power: ${t.power}`}
                      />
                      <div
                        className="bg-emerald-500"
                        style={{ width: `${(t.regular / total) * 100}%` }}
                        title={`Regular: ${t.regular}`}
                      />
                      <div
                        className="bg-amber-400"
                        style={{ width: `${(t.casual / total) * 100}%` }}
                        title={`Casual: ${t.casual}`}
                      />
                      <div
                        className="bg-slate-300"
                        style={{ width: `${(t.dormant / total) * 100}%` }}
                        title={`Dormant: ${t.dormant}`}
                      />
                    </div>
                    <div className="col-span-2 whitespace-nowrap text-right text-[11px] tabular-nums text-slate-500">
                      {t.total.toLocaleString()} seats
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
