import { useEffect, useMemo, useState } from "react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, Clock, Monitor, Terminal, TrendingUp } from "lucide-react";
import { DataTable, type Column } from "../components/DataTable";
import { InfoTooltip } from "../components/InfoTooltip";
import { KpiCard } from "../components/KpiCard";
import { api, type AdoptionResponse } from "../lib/api";

interface Props {
  team: string;
  agent: string;
}

type ToolRow = AdoptionResponse["top_tools"][number];

export function WeeklyAdoption({ team, agent }: Props) {
  const [data, setData] = useState<AdoptionResponse | null>(null);

  useEffect(() => {
    api.adoption(8, team, agent).then(setData).catch(console.error);
  }, [team, agent]);

  const toolColumns = useMemo<Column<ToolRow>[]>(
    () => [
      {
        key: "tool_name",
        label: "Tool",
        sortValue: (t) => t.tool_name,
        cellClassName: "font-mono font-medium text-slate-900",
        render: (t) => t.tool_name,
      },
      {
        key: "calls",
        label: "Calls",
        tooltipKey: "tool_calls_count",
        align: "right",
        sortValue: (t) => t.calls,
        cellClassName: "tabular-nums",
        render: (t) => t.calls.toLocaleString(),
      },
      {
        key: "accepted",
        label: "Accepted",
        tooltipKey: "tool_accepted",
        align: "right",
        sortValue: (t) => t.accepted,
        cellClassName: "tabular-nums text-emerald-700",
        render: (t) => t.accepted.toLocaleString(),
      },
      {
        key: "rejected",
        label: "Rejected",
        tooltipKey: "tool_rejected",
        align: "right",
        sortValue: (t) => t.rejected,
        cellClassName: "tabular-nums text-amber-700",
        render: (t) => t.rejected.toLocaleString(),
      },
      {
        key: "accept_rate",
        label: "Accept Rate",
        tooltipKey: "tool_accept_rate",
        align: "right",
        sortValue: (t) => t.accept_rate_pct,
        searchValue: (t) => (t.accept_rate_pct !== null ? `${t.accept_rate_pct}%` : "—"),
        cellClassName: "tabular-nums",
        render: (t) => (t.accept_rate_pct !== null ? `${t.accept_rate_pct}%` : "—"),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Duration",
        tooltipKey: "tool_avg_duration",
        align: "right",
        sortValue: (t) => t.avg_duration_ms,
        searchValue: (t) => `${t.avg_duration_ms} ms`,
        cellClassName: "tabular-nums text-slate-600",
        render: (t) => `${t.avg_duration_ms} ms`,
      },
    ],
    []
  );

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading weekly adoption trends…</div>;
  }

  const latest = data.weekly[data.weekly.length - 1];
  const prev = data.weekly[data.weekly.length - 2];
  const wauDelta = latest && prev ? latest.wau - prev.wau : null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Weekly Adoption Trends</h1>
        <p className="text-sm text-slate-500">
          Week-over-week WAU, session depth, CLI vs. Desktop mix, tool usage, and API reliability.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Latest WAU"
          tooltipKey="latest_wau"
          value={latest ? latest.wau.toLocaleString() : "0"}
          subtext={
            wauDelta !== null
              ? `${wauDelta >= 0 ? "+" : ""}${wauDelta} vs prior week`
              : "Active engineers this week"
          }
          accent="indigo"
          icon={<TrendingUp className="h-4 w-4" />}
        />
        <KpiCard
          label="Sessions / Active User"
          tooltipKey="sessions_per_user"
          value={latest ? String(latest.sessions_per_user) : "0"}
          subtext={latest ? `${latest.sessions.toLocaleString()} distinct sessions` : undefined}
          icon={<Terminal className="h-4 w-4" />}
        />
        <KpiCard
          label="Active Coding Hours"
          tooltipKey="active_coding_hours"
          value={latest ? `${latest.active_hours}h` : "0h"}
          subtext="Latest week total"
          accent="emerald"
          icon={<Clock className="h-4 w-4" />}
        />
        <KpiCard
          label="API Error Rate"
          tooltipKey="api_error_rate"
          value={latest ? `${latest.error_rate_pct}%` : "0%"}
          subtext={latest ? `${latest.errors} errors` : undefined}
          accent={latest && latest.error_rate_pct > 5 ? "amber" : "default"}
          icon={<AlertTriangle className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-2">
          <h2 className="mb-4 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span>Weekly Active Users &amp; Sessions</span>
            <InfoTooltip tooltipKey="wau_and_sessions_chart" />
          </h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.weekly}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="week_start" tick={{ fontSize: 11 }} tickFormatter={(v) => v.slice(5)} />
                <YAxis yAxisId="left" tick={{ fontSize: 11 }} />
                <YAxis yAxisId="right" orientation="right" tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar yAxisId="left" dataKey="wau" name="WAU" fill="#4f46e5" radius={[4, 4, 0, 0]} />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="sessions"
                  name="Sessions"
                  stroke="#10b981"
                  strokeWidth={2}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="space-y-6">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Monitor className="h-4 w-4 text-slate-400" />
              <span>Client Surfaces</span>
              <InfoTooltip tooltipKey="client_surfaces" />
            </h2>
            <div className="space-y-3">
              {data.surfaces.map((s) => (
                <div key={s.surface} className="flex items-center justify-between text-xs">
                  <span className="font-medium uppercase text-slate-700">{s.surface}</span>
                  <span className="tabular-nums text-slate-600">
                    {s.users} users · {s.requests.toLocaleString()} reqs
                  </span>
                </div>
              ))}
              {data.surfaces.length === 0 && (
                <p className="text-xs text-slate-400">No surface data yet.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>API Errors by Category</span>
              <InfoTooltip tooltipKey="api_errors_by_category" />
            </h2>
            <div className="space-y-2">
              {data.errors.map((e) => (
                <div key={e.error_type} className="flex items-center justify-between text-xs">
                  <span className="font-mono text-slate-700">{e.error_type}</span>
                  <span className="rounded-full bg-rose-50 px-2 py-0.5 font-medium tabular-nums text-rose-700">
                    {e.count}
                  </span>
                </div>
              ))}
              {data.errors.length === 0 && (
                <p className="text-xs text-slate-400">No API errors recorded.</p>
              )}
            </div>
          </div>
        </div>
      </div>

      <DataTable
        title="Top Tool Calls & Accept Rates"
        titleTooltipKey="top_tool_calls"
        rows={data.top_tools}
        columns={toolColumns}
        rowKey={(t) => t.tool_name}
        defaultSortKey="calls"
        defaultSortDir="desc"
        searchPlaceholder="Search tools…"
        emptyMessage="No tool calls recorded yet."
      />
    </div>
  );
}
