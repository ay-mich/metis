import { useEffect, useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ChevronRight, Cpu, DollarSign, Download, Layers, Zap } from "lucide-react";
import { DataTable, type Column } from "../components/DataTable";
import { InfoTooltip } from "../components/InfoTooltip";
import { KpiCard } from "../components/KpiCard";
import { api, formatNumber, formatUsd, type SpendResponse } from "../lib/api";
import { downloadCsv } from "../lib/csv";

interface Props {
  days: number;
  team: string;
  agent: string;
  onSelectUser: (userIdentifier: string) => void;
}

type TopUserRow = SpendResponse["top_users"][number];

export function SpendTokenBurn({ days, team, agent, onSelectUser }: Props) {
  const [data, setData] = useState<SpendResponse | null>(null);

  useEffect(() => {
    api.spend(days, team, agent).then(setData).catch(console.error);
  }, [days, team, agent]);

  const columns = useMemo<Column<TopUserRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
        sortValue: (u) => u.display_name || u.user_identifier,
        searchValue: (u) => `${u.display_name} ${u.user_identifier}`,
        render: (u) => (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onSelectUser(u.user_identifier);
            }}
            className="flex items-center gap-1.5 rounded text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            <div>
              <div className="font-medium text-slate-900 group-hover:text-indigo-600">
                {u.display_name}
              </div>
              <div className="text-[11px] text-slate-500">{u.user_identifier}</div>
            </div>
            <ChevronRight
              className="h-3.5 w-3.5 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-indigo-500"
              aria-hidden="true"
            />
          </button>
        ),
      },
      {
        key: "team",
        label: "Team",
        sortValue: (u) => u.team_name,
        cellClassName: "text-slate-600",
        render: (u) => u.team_name,
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "api_requests",
        align: "right",
        sortValue: (u) => u.requests,
        cellClassName: "tabular-nums",
        render: (u) => u.requests.toLocaleString(),
      },
      {
        key: "io_tokens",
        label: "In / Out",
        tooltipKey: "io_tokens",
        align: "right",
        sortValue: (u) => u.input_tokens + u.output_tokens,
        searchValue: (u) => `${formatNumber(u.input_tokens)} ${formatNumber(u.output_tokens)}`,
        cellClassName: "tabular-nums text-slate-600",
        render: (u) => `${formatNumber(u.input_tokens)} / ${formatNumber(u.output_tokens)}`,
      },
      {
        key: "cache_read",
        label: "Cache Read",
        tooltipKey: "cache_read_tokens",
        align: "right",
        sortValue: (u) => u.cache_read_tokens,
        searchValue: (u) => formatNumber(u.cache_read_tokens),
        cellClassName: "tabular-nums text-emerald-700",
        render: (u) => formatNumber(u.cache_read_tokens),
      },
      {
        key: "cost_usd",
        label: "Est. Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        sortValue: (u) => u.cost_usd,
        searchValue: (u) => formatUsd(u.cost_usd),
        cellClassName: "font-semibold tabular-nums text-slate-900",
        render: (u) => formatUsd(u.cost_usd),
      },
    ],
    [onSelectUser]
  );

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading spend &amp; token burn…</div>;
  }

  const { summary } = data;
  const avgPerReq =
    summary.total_requests > 0 ? summary.total_cost_usd / summary.total_requests : 0;

  const exportSpendCsv = () => {
    const agentSuffix = agent ? `-${agent}` : "";
    downloadCsv(
      `metis-spend${agentSuffix}-${days}d.csv`,
      [
        "email",
        "display_name",
        "team",
        "requests",
        "input_tokens",
        "output_tokens",
        "cache_creation_tokens",
        "cache_read_tokens",
        "estimated_cost_usd",
      ],
      data.top_users.map((u) => [
        u.user_identifier,
        u.display_name,
        u.team_name,
        u.requests,
        u.input_tokens,
        u.output_tokens,
        u.cache_creation_tokens,
        u.cache_read_tokens,
        u.cost_usd,
      ])
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Spend &amp; Token Burn</h1>
          <p className="text-sm text-slate-500">
            Estimated API cost and token mix across models, teams, and developers.
          </p>
        </div>
        <button
          type="button"
          onClick={exportSpendCsv}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white hover:bg-indigo-700"
        >
          <Download className="h-3.5 w-3.5" />
          Export CSV
        </button>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Estimated Spend"
          tooltipKey="estimated_spend"
          value={formatUsd(summary.total_cost_usd)}
          subtext={`Last ${days} days`}
          accent="indigo"
          icon={<DollarSign className="h-4 w-4" />}
        />
        <KpiCard
          label="Total Tokens"
          tooltipKey="total_tokens"
          value={formatNumber(summary.total_tokens)}
          subtext={`In: ${formatNumber(summary.input_tokens)} · Out: ${formatNumber(summary.output_tokens)}`}
          icon={<Layers className="h-4 w-4" />}
        />
        <KpiCard
          label="API Requests"
          tooltipKey="api_requests"
          value={summary.total_requests.toLocaleString()}
          subtext={`Avg $${avgPerReq.toFixed(4)} / req`}
          icon={<Zap className="h-4 w-4" />}
        />
        <KpiCard
          label="Cache Read Volume"
          tooltipKey="cache_read_volume"
          value={formatNumber(summary.cache_read_tokens)}
          subtext={`Cache write: ${formatNumber(summary.cache_creation_tokens)}`}
          accent="emerald"
          icon={<Cpu className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-2">
          <h2 className="mb-4 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span>Daily Estimated Spend (USD)</span>
            <InfoTooltip tooltipKey="daily_spend_trend" />
          </h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="day" tick={{ fontSize: 11 }} tickFormatter={(v) => v.slice(5)} />
                <YAxis tick={{ fontSize: 11 }} tickFormatter={(v) => `$${v}`} />
                <Tooltip formatter={(val: number) => [formatUsd(val), "Spend"]} />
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

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="mb-4 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span>Spend by Model</span>
            <InfoTooltip tooltipKey="spend_by_model" />
          </h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.by_model} layout="vertical" margin={{ left: 12 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis type="number" tick={{ fontSize: 11 }} tickFormatter={(v) => `$${v}`} />
                <YAxis
                  type="category"
                  dataKey="model"
                  width={120}
                  tick={{ fontSize: 10 }}
                  tickFormatter={(v: string) => v.replace("claude-", "").slice(0, 18)}
                />
                <Tooltip formatter={(val: number) => [formatUsd(val), "Spend"]} />
                <Bar dataKey="cost_usd" fill="#6366f1" radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span>Spend by Team</span>
            <InfoTooltip tooltipKey="spend_by_team" />
          </h2>
          <div className="space-y-3">
            {data.by_team.map((t) => (
              <div key={t.team_name} className="flex items-center justify-between text-xs">
                <div>
                  <div className="font-medium text-slate-800">{t.team_name}</div>
                  <div className="text-[11px] text-slate-500">
                    {t.active_users} active · {formatNumber(t.total_tokens)} tokens
                  </div>
                </div>
                <div className="font-semibold tabular-nums text-slate-900">
                  {formatUsd(t.cost_usd)}
                </div>
              </div>
            ))}
            {data.by_team.length === 0 && (
              <p className="text-xs text-slate-400">No team spend yet.</p>
            )}
          </div>
        </div>

        <div className="lg:col-span-2">
          <DataTable
            title="Top Spenders"
            titleTooltipKey="top_spenders"
            rows={data.top_users}
            columns={columns}
            rowKey={(u) => u.user_identifier}
            defaultSortKey="cost_usd"
            defaultSortDir="desc"
            searchPlaceholder="Search spenders…"
            emptyMessage="No spend records yet."
            onRowClick={(u) => onSelectUser(u.user_identifier)}
          />
        </div>
      </div>
    </div>
  );
}
