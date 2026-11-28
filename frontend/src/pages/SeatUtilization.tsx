import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, Download, Upload, UserCheck, UserMinus, Users, Wallet } from "lucide-react";
import { DataTable, type Column } from "../components/DataTable";
import { InfoTooltip } from "../components/InfoTooltip";
import { KpiCard } from "../components/KpiCard";
import { api, formatUsd, type SeatRow, type SeatsResponse } from "../lib/api";
import { downloadCsv } from "../lib/csv";

interface Props {
  days: number;
  team: string;
  agent: string;
  onTeamsChanged: () => void;
  onSelectUser: (userIdentifier: string) => void;
}

export function SeatUtilization({ days, team, agent, onTeamsChanged, onSelectUser }: Props) {
  const [data, setData] = useState<SeatsResponse | null>(null);
  const [dormantDays, setDormantDays] = useState(14);
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "dormant">("all");
  const [importing, setImporting] = useState(false);
  const [importMsg, setImportMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const load = () => {
    api.seats(days, dormantDays, team, agent).then(setData).catch(console.error);
  };

  useEffect(() => {
    load();
  }, [days, dormantDays, team, agent]);

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setImporting(true);
    setImportMsg(null);
    try {
      const res = await api.importSeats(file);
      setImportMsg(`Imported ${res.imported} seats from CSV.`);
      load();
      onTeamsChanged();
    } catch (err) {
      setImportMsg(`Import failed: ${(err as Error).message}`);
    } finally {
      setImporting(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const filteredSeats = useMemo(
    () =>
      (data?.seats ?? []).filter((s) => statusFilter === "all" || s.status === statusFilter),
    [data?.seats, statusFilter]
  );

  const columns = useMemo<Column<SeatRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
        sortValue: (s) => s.display_name || s.user_identifier,
        searchValue: (s) => `${s.display_name} ${s.user_identifier}`,
        render: (s) => (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onSelectUser(s.user_identifier);
            }}
            className="flex items-center gap-1.5 rounded text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            <div>
              <div className="font-medium text-slate-900 group-hover:text-indigo-600">
                {s.display_name}
              </div>
              <div className="text-[11px] text-slate-500">{s.user_identifier}</div>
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
        sortValue: (s) => s.team_name,
        cellClassName: "text-slate-600",
        render: (s) => s.team_name,
      },
      {
        key: "status",
        label: "Status",
        tooltipKey: "seat_status",
        sortValue: (s) => s.status,
        render: (s) => (
          <span
            className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${
              s.status === "active"
                ? "bg-emerald-50 text-emerald-700"
                : "bg-amber-50 text-amber-700"
            }`}
          >
            {s.status}
          </span>
        ),
      },
      {
        key: "last_seen",
        label: "Last Seen",
        tooltipKey: "seat_last_seen",
        sortValue: (s) => (s.last_seen_at ? new Date(s.last_seen_at).getTime() : 0),
        searchValue: (s) =>
          s.last_seen_at ? new Date(s.last_seen_at).toLocaleDateString() : "Never",
        cellClassName: "tabular-nums text-slate-600",
        render: (s) => (s.last_seen_at ? new Date(s.last_seen_at).toLocaleDateString() : "Never"),
      },
      {
        key: "sessions",
        label: "Sessions",
        tooltipKey: "seat_sessions",
        align: "right",
        sortValue: (s) => s.sessions,
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => s.sessions.toLocaleString(),
      },
      {
        key: "requests",
        label: "Requests",
        tooltipKey: "api_requests",
        align: "right",
        sortValue: (s) => s.requests,
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => s.requests.toLocaleString(),
      },
      {
        key: "cost_usd",
        label: "Est. API Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        sortValue: (s) => s.cost_usd,
        searchValue: (s) => formatUsd(s.cost_usd),
        cellClassName: "font-medium tabular-nums text-slate-900",
        render: (s) => formatUsd(s.cost_usd),
      },
      {
        key: "monthly_seat_cost",
        label: "Seat Cost/mo",
        tooltipKey: "seat_cost_monthly",
        align: "right",
        sortValue: (s) => s.monthly_seat_cost,
        searchValue: (s) => formatUsd(s.monthly_seat_cost),
        cellClassName: "tabular-nums text-slate-600",
        render: (s) => formatUsd(s.monthly_seat_cost),
      },
    ],
    [onSelectUser]
  );

  const exportCsv = () => {
    if (!data) return;
    const agentSuffix = agent ? `-${agent}` : "";
    downloadCsv(
      `metis-seats${agentSuffix}-${statusFilter}.csv`,
      [
        "email",
        "display_name",
        "team",
        "status",
        "last_seen",
        "sessions",
        "requests",
        "active_hours",
        "est_api_cost_usd",
        "monthly_seat_cost_usd",
      ],
      filteredSeats.map((r) => [
        r.user_identifier,
        r.display_name,
        r.team_name,
        r.status,
        r.last_seen_at ?? "",
        r.sessions,
        r.requests,
        r.active_hours,
        r.cost_usd,
        r.monthly_seat_cost,
      ])
    );
  };

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading seat utilization…</div>;
  }

  const { summary } = data;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Seat Utilization</h1>
          <p className="text-sm text-slate-500">
            Track active vs. dormant AI coding seats and reclaim unused licenses.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <input
            ref={fileRef}
            type="file"
            accept=".csv,text/csv"
            className="hidden"
            onChange={handleImport}
          />
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            disabled={importing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <Upload className="h-3.5 w-3.5" />
            {importing ? "Importing…" : "Import Roster CSV"}
          </button>
          <button
            type="button"
            onClick={exportCsv}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white hover:bg-indigo-700"
          >
            <Download className="h-3.5 w-3.5" />
            Export CSV
          </button>
        </div>
      </div>

      {importMsg && (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-xs text-indigo-800">
          {importMsg}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Licensed Seats"
          tooltipKey="licensed_seats"
          value={summary.licensed_seats.toLocaleString()}
          subtext={`${summary.utilization_pct}% active in last 30d`}
          icon={<Users className="h-4 w-4" />}
        />
        <KpiCard
          label="Active Seats (7d / 30d)"
          tooltipKey="active_seats_7d_30d"
          value={`${summary.active_7d} / ${summary.active_30d}`}
          subtext="Developers with ≥1 session"
          accent="emerald"
          icon={<UserCheck className="h-4 w-4" />}
        />
        <KpiCard
          label={`Dormant (>${dormantDays}d)`}
          tooltipKey="dormant_seats"
          value={summary.dormant_seats.toLocaleString()}
          subtext="Zero activity in threshold window"
          accent={summary.dormant_seats > 0 ? "amber" : "default"}
          icon={<UserMinus className="h-4 w-4" />}
        />
        <KpiCard
          label="Reclaimable Spend"
          tooltipKey="reclaimable_spend"
          value={`${formatUsd(summary.reclaimable_monthly_usd)}/mo`}
          subtext="Based on imported seat costs"
          accent="indigo"
          icon={<Wallet className="h-4 w-4" />}
        />
      </div>

      <DataTable
        rows={filteredSeats}
        columns={columns}
        rowKey={(s) => s.user_identifier}
        defaultSortKey="cost_usd"
        defaultSortDir="desc"
        searchPlaceholder="Search any seat value…"
        emptyMessage="No seats match your filters. Import a CSV roster or connect an agent in Settings."
        onRowClick={(s) => onSelectUser(s.user_identifier)}
        toolbarLeft={
          <div className="flex items-center gap-1.5">
            {(["all", "active", "dormant"] as const).map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => setStatusFilter(st)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium capitalize ${
                  statusFilter === st
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                {st}
              </button>
            ))}
          </div>
        }
        toolbarRight={
          <div className="flex items-center gap-1.5 text-xs text-slate-600">
            <label className="flex items-center gap-1.5">
              Dormant after
              <select
                value={dormantDays}
                onChange={(e) => setDormantDays(Number(e.target.value))}
                className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
              >
                <option value={7}>7 days</option>
                <option value={14}>14 days</option>
                <option value={30}>30 days</option>
              </select>
            </label>
            <InfoTooltip tooltipKey="dormant_threshold" />
          </div>
        }
      />
    </div>
  );
}
