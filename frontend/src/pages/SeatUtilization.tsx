import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Upload, UserCheck, UserMinus, Users, Wallet } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button, DataTable, EmptyState, InfoTooltip, InsightsPanel, KpiCard, ReportSkeleton, type Column } from "../components/ui";
import { api, formatKnownCost, formatMoney, knownCost, type SeatRow } from "../lib/api";
import { formatDate, useAppSettings } from "../lib/localization";
import { resolveReportEmptyState } from "../lib/reportStates";

import { DeveloperBulkEdit } from "../components/DeveloperBulkEdit";
import { useBulkDeveloperSelection } from "../lib/useBulkDeveloperSelection";
import { AnalyticsError } from "../components/AnalyticsError";
import { InsightHeading } from "../components/InsightHeading";
import { InsightBars } from "../components/InsightBars";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { getAgentLabel } from "../lib/agents";
import { DeveloperLink, type DeveloperNavigation } from "../components/DeveloperLink";

interface Props extends DeveloperNavigation {
  days: number;
  startDate?: string;
  endDate?: string;
  team: string;
  availableTeams: string[];
  canEdit: boolean;
  agent: string;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
  onTeamsChanged: () => void;
}

export function SeatUtilization({
  days,
  startDate,
  endDate,
  team,
  agent,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
  onTeamsChanged,
  availableTeams,
  canEdit,
  onSelectUser,
  getUserHref,
}: Props) {
  const { t } = useTranslation();
  const appSettings = useAppSettings();
  const [revision, setRevision] = useState(0);
  const [dormantDays, setDormantDays] = useState(() => appSettings.default_dormant_days || 14);
  const dormantOverriddenRef = useRef(false);
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "dormant">("all");
  const [importing, setImporting] = useState(false);
  const [importMsg, setImportMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!dormantOverriddenRef.current && appSettings.default_dormant_days) {
      setDormantDays(appSettings.default_dormant_days);
    }
  }, [appSettings.default_dormant_days]);

  const dormantDayOptions = useMemo(
    () => [...new Set([7, 14, 30, appSettings.default_dormant_days || 14, dormantDays])].sort((a, b) => a - b),
    [appSettings.default_dormant_days, dormantDays]
  );

  const load = useCallback(
    (signal: AbortSignal) => api.seats(days, dormantDays, team, agent, startDate, endDate, signal),
    [days, dormantDays, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load, revision);
  const bulk = useBulkDeveloperSelection(
    JSON.stringify([days, startDate, endDate, team, agent, statusFilter, dormantDays, revision]),
    retry,
    onTeamsChanged
  );

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setImporting(true);
    setImportMsg(null);
    try {
      const res = await api.importSeats(file);
      setImportMsg(`Imported ${res.imported} seats from CSV.`);
      setRevision((value) => value + 1);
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

  const medianActiveReqs = data?.insights?.metrics.median_active_requests ?? 0;

  const getEngagementTier = (s: SeatRow): "Power" | "Regular" | "Light" | "Dormant" => {
    if (s.status === "dormant") return "Dormant";
    if (medianActiveReqs > 0 && s.requests >= medianActiveReqs * 1.75) return "Power";
    if (medianActiveReqs > 0 && s.requests < Math.max(5, medianActiveReqs * 0.35)) return "Light";
    return "Regular";
  };

  const columns = useMemo<Column<SeatRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
        sortValue: (s) => s.display_name || s.user_identifier,
        searchValue: (s) => `${s.display_name} ${s.user_identifier}`,
        tooltipKey: "developer_profile_link",
        render: (s) => (
          <DeveloperLink developer={s} getUserHref={getUserHref} onSelectUser={onSelectUser} />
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
        key: "tier",
        label: "Engagement",
        tooltipKey: "seat_engagement_tier",
        sortValue: (s) => {
          const order = { Power: 3, Regular: 2, Light: 1, Dormant: 0 };
          return order[getEngagementTier(s)];
        },
        searchValue: (s) => `${s.status} ${getEngagementTier(s)}`,
        render: (s) => {
          const tier = getEngagementTier(s);
          const styles = {
            Power: "bg-indigo-50 text-indigo-700",
            Regular: "bg-emerald-50 text-emerald-700",
            Light: "bg-slate-100 text-slate-600",
            Dormant: "bg-amber-50 text-amber-700",
          }[tier];
          return (
            <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${styles}`}>
              {tier}
            </span>
          );
        },
      },
      {
        key: "last_seen",
        label: "Last Seen",
        tooltipKey: "seat_last_seen",
        sortValue: (s) => (s.last_seen_at ? new Date(s.last_seen_at).getTime() : 0),
        searchValue: (s) => formatDate(s.last_seen_at),
        cellClassName: "tabular-nums text-slate-600",
        render: (s) => formatDate(s.last_seen_at),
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
        label: "Known API Cost",
        tooltipKey: "estimated_spend",
        align: "right",
        sortValue: (s) => knownCost(s.cost_usd, s.cost_coverage),
        searchValue: (s) => formatKnownCost(s.cost_usd, s.cost_coverage),
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => formatKnownCost(s.cost_usd, s.cost_coverage),
      },
      {
        key: "monthly_seat_cost",
        label: "Monthly Seat Fee",
        tooltipKey: "monthly_seat_fee",
        align: "right",
        sortValue: (s) => s.is_licensed ? s.monthly_seat_cost : null,
        cellClassName: "tabular-nums text-slate-700",
        render: (s) => {
          if (!s.is_licensed) return "—";
          const subs = s.provider_subscriptions ?? [];
          return (
            <div className="flex flex-col items-end gap-0.5">
              <span className="font-medium text-slate-900">{formatMoney(s.monthly_seat_cost)}</span>
              {s.custom_seat_cost_override ? (
                <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700">
                  Custom override
                </span>
              ) : subs.length > 0 ? (
                <span className="text-[10px] text-slate-500">
                  {subs.map((p) => getAgentLabel(p.agent_type)).join(" + ")}
                </span>
              ) : null}
            </div>
          );
        },
      },
    ],
    [getUserHref, onSelectUser, medianActiveReqs]
  );


  if (!data) {
    return (
      <div className="space-y-6">
        <InsightHeading page="seats" />
        {failed ? (
          <AnalyticsError retry={retry}>Could not load seat utilization.</AnalyticsError>
        ) : (
          <ReportSkeleton label="Loading seat utilization…" kpiCount={4} charts={2} showTable />
        )}
      </div>
    );
  }

  const { summary } = data;
  const seatEmptyCopy = resolveReportEmptyState(
    "developer seats",
    hasActiveFilters,
    "Import a CSV roster or connect a coding agent in Agent Setup to track seat utilization."
  );

  return (
    <div className="space-y-6">
      <InsightHeading
        page="seats"
        actions={canEdit && (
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

          </div>
        )}
      />

      {importMsg && (
        <div
          role={importMsg.startsWith("Import failed") ? "alert" : "status"}
          className={`rounded-lg border px-4 py-2.5 text-xs ${
            importMsg.startsWith("Import failed")
              ? "border-rose-200 bg-rose-50 text-rose-800"
              : "border-indigo-200 bg-indigo-50 text-indigo-800"
          }`}
        >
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
          value={`${summary.active_7d.toLocaleString()} / ${summary.active_30d.toLocaleString()}`}
          subtext="Licensed developers seen in each lookback"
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
          value={`${formatMoney(summary.reclaimable_monthly_usd)}/mo`}
          subtext={
            summary.total_monthly_seat_spend_usd !== undefined
              ? `of ${formatMoney(summary.total_monthly_seat_spend_usd)}/mo licensed spend`
              : "Based on provider & seat fees"
          }
          accent="indigo"
          icon={<Wallet className="h-4 w-4" />}
        />
      </div>

      {data.insights && (
        <InsightsPanel
          storageKey="seats"
          title="Seat Insights"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

      {data.seats.length === 0 && (
        <EmptyState
          title={seatEmptyCopy.title}
          description={seatEmptyCopy.description}
          hasActiveFilters={hasActiveFilters}
          onClearFilters={onClearFilters}
          onOpenSetup={onOpenSetup}
          canConfigure={canEdit}
        />
      )}
      {data.seats.length > 0 && filteredSeats.length === 0 && statusFilter !== "all" && (
        <EmptyState
          title={`No ${statusFilter} seats found`}
          description="Show all seats to inspect the full developer roster."
          actions={
            <Button variant="secondary" onClick={() => setStatusFilter("all")}>
              Show all seats
            </Button>
          }
        />
      )}

      {data.insights && data.insights.metrics.by_team_utilization.length > 0 && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
          <InsightBars
            title={t("seats.teamUtilizationChart")}
            tooltipKey="seat_team_utilization_chart"
            className="lg:col-span-2"
            categoryWidth={128}
            minHeight={208}
            allowDecimals={false}
            rows={data.insights.metrics.by_team_utilization.map((r) => ({
              label: r.team_name,
              active: r.active,
              dormant: r.dormant,
            }))}
            series={[
              { key: "active", label: "Active Seats", color: "emerald", stack: "seats" },
              { key: "dormant", label: "Dormant Seats", color: "amber", stack: "seats" },
            ]}
          />

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>Engagement Distribution</span>
              <InfoTooltip tooltipKey="seat_engagement_tier" />
            </h2>
            <p className="mt-1 text-xs tabular-nums text-slate-500">
              Relative to median active volume ({data.insights.metrics.median_active_requests.toLocaleString()} reqs)
            </p>
            <div className="mt-4 space-y-3 text-xs">
              {(
                [
                  { key: "power", label: "Power Users", color: "bg-indigo-600" },
                  { key: "regular", label: "Regular Users", color: "bg-emerald-500" },
                  { key: "light", label: "Light Users", color: "bg-slate-400" },
                  { key: "dormant", label: "Dormant Seats", color: "bg-amber-400" },
                ] as const
              ).map(({ key, label, color }) => {
                const count = data.insights!.metrics.tiers[key];
                const total = Math.max(1, data.seats.length);
                const pct = Math.round((count / total) * 100);
                return (
                  <div key={key} className="space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-slate-700">{label}</span>
                      <span className="tabular-nums text-slate-600">
                        {count} ({pct}%)
                      </span>
                    </div>
                    <div className="h-2 overflow-hidden rounded-full bg-slate-100">
                      <div className={`h-full rounded-full ${color}`} style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      <section id="developer-roster" tabIndex={-1} aria-label="Developer roster">
        <p className="mb-2 text-xs text-slate-600">
          Open a developer profile to see their activity, usage, and costs.
        </p>
        {bulk.notice && <p role="status" className="mb-2 text-xs font-medium text-emerald-700">{bulk.notice}</p>}
        <DataTable
          title="Developer Roster"
          titleTooltipKey="developer_roster"
          selection={canEdit ? bulk.selection : undefined}
          rows={filteredSeats}
          columns={columns}
          rowKey={(s) => s.user_identifier}
          defaultSortKey="cost_usd"
          defaultSortDir="desc"
          searchPlaceholder="Search developers…"
          emptyMessage={canEdit ? "No seats match your filters. Import a CSV roster or connect an agent in Settings." : "No seats match your filters."}
          onRowClick={(s) => onSelectUser(s.user_identifier)}
          exportFilename="metis-seat-utilization.csv"
          exportRows={(rows) => ({
            headers: [
              "Developer",
              "User ID",
              "Team",
              "Status",
              "Engagement",
              "Last Seen",
              "Sessions",
              "Requests",
              "Known API Cost (USD)",
              "Licensed",
              "Monthly Seat Fee (USD)",
            ],
            rows: rows.map((s) => [
              s.display_name || s.user_identifier,
              s.user_identifier,
              s.team_name,
              s.status,
              getEngagementTier(s),
              s.last_seen_at ?? "",
              s.sessions,
              s.requests,
              knownCost(s.cost_usd, s.cost_coverage),
              s.is_licensed ? "Yes" : "No",
              s.is_licensed ? s.monthly_seat_cost : null,
            ]),
          })}
          toolbarLeft={
            <div className="flex items-center gap-1.5">
              {(["all", "active", "dormant"] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  aria-pressed={statusFilter === st}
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
              <InfoTooltip tooltipKey="seat_status" />
            </div>
          }
          toolbarRight={
            <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
              {canEdit && <DeveloperBulkEdit identifiers={bulk.selection.selected} teams={availableTeams}
                onClear={bulk.clear} onSaved={bulk.saved} />}
              <label className="flex items-center gap-1.5">
                Dormant after
                <select
                  value={dormantDays}
                  onChange={(e) => {
                    dormantOverriddenRef.current = true;
                    setDormantDays(Number(e.target.value));
                  }}
                  className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
                >
                  {dormantDayOptions.map((d) => (
                    <option key={d} value={d}>{d} days</option>
                  ))}
                </select>
              </label>
              <InfoTooltip tooltipKey="dormant_threshold" />
            </div>
          }
        />
      </section>
    </div>
  );
}
