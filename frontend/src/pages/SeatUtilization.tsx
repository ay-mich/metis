import { useEffect, useRef, useState } from "react";
import { Download, Upload, UserCheck, UserMinus, Users, Wallet } from "lucide-react";
import { api, formatUsd, type SeatsResponse } from "../lib/api";
import { KpiCard } from "../components/KpiCard";

interface Props {
  days: number;
  team: string;
  onTeamsChanged: () => void;
}

export function SeatUtilization({ days, team, onTeamsChanged }: Props) {
  const [data, setData] = useState<SeatsResponse | null>(null);
  const [dormantDays, setDormantDays] = useState(14);
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "dormant">("all");
  const [search, setSearch] = useState("");
  const [importing, setImporting] = useState(false);
  const [importMsg, setImportMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const load = () => {
    api.seats(days, dormantDays, team).then(setData).catch(console.error);
  };

  useEffect(() => {
    load();
  }, [days, dormantDays, team]);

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

  const exportCsv = () => {
    if (!data) return;
    const rows = filteredSeats;
    const header = "email,display_name,team,status,last_seen,sessions,requests,cost_usd,monthly_seat_cost\n";
    const body = rows
      .map(
        (r) =>
          `${r.user_identifier},"${r.display_name}",${r.team_name},${r.status},${r.last_seen_at ?? ""},${r.sessions},${r.requests},${r.cost_usd},${r.monthly_seat_cost}`
      )
      .join("\n");
    const blob = new Blob([header + body], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `metis-seats-${statusFilter}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const filteredSeats = (data?.seats ?? []).filter((s) => {
    if (statusFilter !== "all" && s.status !== statusFilter) return false;
    if (search.trim()) {
      const q = search.toLowerCase();
      return (
        s.user_identifier.toLowerCase().includes(q) ||
        s.display_name.toLowerCase().includes(q) ||
        s.team_name.toLowerCase().includes(q)
      );
    }
    return true;
  });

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
            Track active vs. dormant Claude Code Team seats and reclaim unused licenses.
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
          value={summary.licensed_seats.toLocaleString()}
          subtext={`${summary.utilization_pct}% active in last 30d`}
          icon={<Users className="h-4 w-4" />}
        />
        <KpiCard
          label="Active Seats (7d / 30d)"
          value={`${summary.active_7d} / ${summary.active_30d}`}
          subtext="Developers with ≥1 session"
          accent="emerald"
          icon={<UserCheck className="h-4 w-4" />}
        />
        <KpiCard
          label={`Dormant (>${dormantDays}d)`}
          value={summary.dormant_seats.toLocaleString()}
          subtext="Zero activity in threshold window"
          accent={summary.dormant_seats > 0 ? "amber" : "default"}
          icon={<UserMinus className="h-4 w-4" />}
        />
        <KpiCard
          label="Reclaimable Spend"
          value={`${formatUsd(summary.reclaimable_monthly_usd)}/mo`}
          subtext="Based on imported seat costs"
          accent="indigo"
          icon={<Wallet className="h-4 w-4" />}
        />
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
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
          <div className="flex items-center gap-3">
            <label className="flex items-center gap-1.5 text-xs text-slate-600">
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
            <input
              type="text"
              placeholder="Search user or team…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                <th className="px-5 py-3 font-medium">Developer</th>
                <th className="px-4 py-3 font-medium">Team</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium">Last Seen</th>
                <th className="px-4 py-3 text-right font-medium">Sessions</th>
                <th className="px-4 py-3 text-right font-medium">Requests</th>
                <th className="px-4 py-3 text-right font-medium">Est. API Cost</th>
                <th className="px-5 py-3 text-right font-medium">Seat Cost/mo</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredSeats.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-5 py-8 text-center text-slate-400">
                    No seats match your filters. Import a CSV roster or point Claude Code OTel here.
                  </td>
                </tr>
              ) : (
                filteredSeats.map((s) => (
                  <tr key={s.user_identifier} className="hover:bg-slate-50/70">
                    <td className="px-5 py-3">
                      <div className="font-medium text-slate-900">{s.display_name}</div>
                      <div className="text-[11px] text-slate-500">{s.user_identifier}</div>
                    </td>
                    <td className="px-4 py-3 text-slate-600">{s.team_name}</td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          s.status === "active"
                            ? "bg-emerald-50 text-emerald-700"
                            : "bg-amber-50 text-amber-700"
                        }`}
                      >
                        {s.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-slate-600 tabular-nums">
                      {s.last_seen_at ? new Date(s.last_seen_at).toLocaleDateString() : "Never"}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums text-slate-700">{s.sessions}</td>
                    <td className="px-4 py-3 text-right tabular-nums text-slate-700">
                      {s.requests.toLocaleString()}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums text-slate-900 font-medium">
                      {formatUsd(s.cost_usd)}
                    </td>
                    <td className="px-5 py-3 text-right tabular-nums text-slate-600">
                      {formatUsd(s.monthly_seat_cost)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
