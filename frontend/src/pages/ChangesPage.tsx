import { ReportExportLink } from "../components/ReportExportLink";
import { useEffect, useMemo, useState } from "react";
import {
  Bot,
  ChevronLeft,
  ChevronRight,
  Cpu,
  DollarSign,
  History,
  KeyRound,
  Layers,
  RefreshCw,
  User,
  Users,
} from "lucide-react";
import { DataTable, type Column } from "../components/DataTable";
import { KpiCard } from "../components/KpiCard";
import {
  api,
  formatRelativeTime,
  type AuditChangeEntry,
  type ChangesResponse,
} from "../lib/api";
import { formatDateTime, useAppSettings } from "../lib/localization";

interface ChangesPageProps {
  days: number;
  startDate?: string;
  endDate?: string;
  onSelectUser: (userIdentifier: string) => void;
}

const CATEGORY_META: Record<
  string,
  { label: string; badgeClass: string; icon: typeof Users }
> = {
  account: {
    label: "Account",
    badgeClass: "bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-200",
    icon: Users,
  },
  budget: {
    label: "Budget & Cost",
    badgeClass: "bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200",
    icon: DollarSign,
  },
  provider: {
    label: "Provider",
    badgeClass: "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200",
    icon: Layers,
  },
  api_key: {
    label: "API Key",
    badgeClass: "bg-sky-50 text-sky-700 ring-1 ring-inset ring-sky-200",
    icon: KeyRound,
  },
  system: {
    label: "System",
    badgeClass: "bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200",
    icon: Cpu,
  },
};

const CATEGORY_TABS: Array<{ id: string; label: string }> = [
  { id: "", label: "All" },
  { id: "account", label: "Accounts" },
  { id: "budget", label: "Budget & Cost" },
  { id: "provider", label: "Providers" },
  { id: "api_key", label: "API Keys" },
  { id: "system", label: "System" },
];

const FIELD_LABELS: Record<string, string> = {
  team_name: "Team",
  default_team: "Team label",
  display_name: "Display name",
  affected_developers: "Affected developers",
  monthly_seat_cost: "Monthly seat cost",
  is_licensed: "Licensed",
  provider: "Provider",
  name: "Key name",
  expires_at: "Key expiry",
  onboarding_completed: "Onboarding completed",
  privacy_mode: "Privacy mode",
  content_retention_days: "Content retention (days)",
  deleted_count: "Captured records purged",
  status: "Status",
  org_name: "Organization name",
  timezone: "Timezone",
  locale: "Language & spelling",
  display_currency: "Display currency",
  date_format: "Date format",
  time_format: "Time format",
  week_starts_on: "Week starts on",
  default_date_range_days: "Default date range",
  default_dormant_days: "Dormancy threshold",
  cache_hit_target_pct: "Cache hit target",
  default_seat_cost_usd: "Default seat cost",
  model_pattern: "Model ID",
  billing_mode: "Billing mode",
  replacement_model: "Alternative model",
  input_per_1m: "Input rate",
  output_per_1m: "Output rate",
  cache_read_per_1m: "Cache read rate",
  cache_write_per_1m: "Cache write rate",
  events_updated: "Requests repriced",
  daily_rows_updated: "Daily totals rebuilt",
};

function formatDiffValue(field: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "None";
  if (Array.isArray(value)) {
    if (field === "affected_developers") {
      return `${value.length} ${value.length === 1 ? "developer" : "developers"}`;
    }
    if (value.length === 0) return "None";
    return value.map((item) => formatDiffValue(field, item)).join(", ");
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (field === "expires_at" && typeof value === "string") return formatDateTime(value);
  if ((field === "monthly_seat_cost" || field === "default_seat_cost_usd") && typeof value === "number") {
    return `USD ${value.toFixed(2)}/mo`;
  }
  return String(value);
}

function renderDiffBadges(changes: Record<string, unknown>) {
  const diffItems: Array<{ field: string; from: unknown; to: unknown }> = [];
  for (const [key, val] of Object.entries(changes)) {
    if (
      val &&
      typeof val === "object" &&
      !Array.isArray(val) &&
      ("from" in val || "to" in val)
    ) {
      const obj = val as { from?: unknown; to?: unknown };
      diffItems.push({ field: key, from: obj.from, to: obj.to });
    }
  }
  if (diffItems.length === 0) return null;

  return (
    <div className="mt-1 flex flex-wrap gap-1.5">
      {diffItems.map((item) => {
        const label = FIELD_LABELS[item.field] ?? item.field;
        const fromStr = formatDiffValue(item.field, item.from);
        const toStr = formatDiffValue(item.field, item.to);
        return (
          <span
            key={item.field}
            className="inline-flex items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600"
          >
            <span className="font-medium text-slate-700">{label}:</span>
            {item.from !== null && item.from !== undefined && (
              <span className="line-through opacity-70">{fromStr}</span>
            )}
            {item.from !== null && item.from !== undefined && item.to !== null && item.to !== undefined && (
              <span aria-hidden="true">→</span>
            )}
            {item.to !== null && item.to !== undefined ? (
              <span className="font-medium text-slate-900">{toStr}</span>
            ) : (
              <span className="font-medium text-rose-700">Removed</span>
            )}
          </span>
        );
      })}
    </div>
  );
}

const CHANGES_PAGE_SIZE = 100;

export function ChangesPage({ days, startDate, endDate, onSelectUser }: ChangesPageProps) {
  useAppSettings();
  const [data, setData] = useState<ChangesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [category, setCategory] = useState("");
  const [actor, setActor] = useState("");
  const [offset, setOffset] = useState(0);
  const [refreshTick, setRefreshTick] = useState(0);

  const filterKey = `${days}|${startDate ?? ""}|${endDate ?? ""}|${category}|${actor}`;
  const [prevFilterKey, setPrevFilterKey] = useState(filterKey);
  if (filterKey !== prevFilterKey) {
    setPrevFilterKey(filterKey);
    setOffset(0);
  }

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setData(null);
    api
      .changes(
        days,
        category || undefined,
        actor || undefined,
        undefined,
        startDate || undefined,
        endDate || undefined,
        CHANGES_PAGE_SIZE,
        offset
      )
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err: unknown) => {
        if (active) {
          setData(null);
          setError(err instanceof Error ? err.message : "Failed to load changes");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [days, startDate, endDate, category, actor, offset, refreshTick]);

  const columns = useMemo<Column<AuditChangeEntry>[]>(
    () => [
      {
        key: "occurred_at",
        label: "Timestamp",
        sortValue: (row) => new Date(row.occurred_at).getTime(),
        searchValue: (row) => formatDateTime(row.occurred_at),
        render: (row) => (
          <div className="whitespace-nowrap">
            <time dateTime={row.occurred_at} className="block font-medium text-slate-900">
              {formatDateTime(row.occurred_at)}
            </time>
            <span className="text-[11px] text-slate-400">
              {formatRelativeTime(row.occurred_at)}
            </span>
          </div>
        ),
      },
      {
        key: "actor",
        label: "Changed By",
        sortValue: (row) => row.actor,
        render: (row) => {
          const isSystem = row.actor.toLowerCase().startsWith("system");
          return (
            <span
              className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ${
                isSystem
                  ? "bg-slate-100 text-slate-700"
                  : "bg-indigo-50 text-indigo-700"
              }`}
            >
              {isSystem ? (
                <Bot className="h-3 w-3 shrink-0" aria-hidden="true" />
              ) : (
                <User className="h-3 w-3 shrink-0" aria-hidden="true" />
              )}
              {row.actor}
            </span>
          );
        },
      },
      {
        key: "category",
        label: "Category",
        sortValue: (row) => CATEGORY_META[row.category]?.label ?? row.category,
        render: (row) => {
          const meta = CATEGORY_META[row.category] ?? {
            label: row.category,
            badgeClass: "bg-slate-100 text-slate-700",
            icon: History,
          };
          const Icon = meta.icon;
          return (
            <span
              className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ${meta.badgeClass}`}
            >
              <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
              {meta.label}
            </span>
          );
        },
      },
      {
        key: "summary",
        label: "What Changed",
        sortValue: (row) => row.summary,
        searchValue: (row) => `${row.summary} ${row.action} ${JSON.stringify(row.changes)}`,
        render: (row) => (
          <div className="min-w-[260px]">
            <div className="font-medium text-slate-900">{row.summary}</div>
            {renderDiffBadges(row.changes)}
          </div>
        ),
      },
      {
        key: "entity_id",
        label: "Target",
        sortValue: (row) => row.entity_id,
        render: (row) => {
          if (row.entity_type === "seat") {
            return (
              <button
                type="button"
                onClick={() => onSelectUser(row.entity_id)}
                className="font-mono text-[11px] text-indigo-600 hover:text-indigo-800 hover:underline"
              >
                {row.entity_id}
              </button>
            );
          }
          return (
            <span className="font-mono text-[11px] text-slate-600">{row.entity_id}</span>
          );
        },
      },
    ],
    [onSelectUser]
  );


  const actorOptions = useMemo(() => {
    const list = data?.actors ?? [];
    return actor && !list.includes(actor) ? [actor, ...list] : list;
  }, [data?.actors, actor]);

  const summary = data?.summary;
  const byCat = summary?.by_category ?? {};

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Changes</h1>
          <p className="mt-0.5 text-xs text-slate-500">
            Audit trail of accounts, team labels, providers, seat costs, and API keys changed in this workspace.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setRefreshTick((t) => t + 1)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
            Refresh
          </button>
          <ReportExportLink />
        </div>
      </div>

      {/* Summary KPI cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label={`Changes (${days}d)`}
          value={summary ? summary.total_changes.toLocaleString() : "—"}
          subtext={
            summary?.latest_change_at
              ? `Latest ${formatRelativeTime(summary.latest_change_at)}`
              : "No changes recorded"
          }
          tooltipKey="changes_total"
        />
        <KpiCard
          label="Accounts & Teams"
          value={summary ? (byCat.account ?? 0).toLocaleString() : "—"}
          subtext="Roster imports, discoveries & profile edits"
          tooltipKey="changes_accounts"
        />
        <KpiCard
          label="Providers & Costs"
          value={summary ? ((byCat.provider ?? 0) + (byCat.budget ?? 0)).toLocaleString() : "—"}
          subtext={`${byCat.provider ?? 0} provider · ${byCat.budget ?? 0} cost/budget`}
          tooltipKey="changes_providers"
        />
        <KpiCard
          label="API Keys"
          value={summary ? (byCat.api_key ?? 0).toLocaleString() : "—"}
          subtext={`${summary?.unique_actors ?? 0} unique actor${summary?.unique_actors === 1 ? "" : "s"}`}
          tooltipKey="changes_api_keys"
        />
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700"
        >
          {error}
        </div>
      )}

      {/* Filter bar */}
      <search className="flex flex-wrap items-center justify-between gap-3">
        <div
          className="inline-flex flex-wrap gap-1 rounded-lg border border-slate-200 bg-white p-1"
          role="group"
          aria-label="Filter changes by category"
        >
          {CATEGORY_TABS.map((tab) => {
            const active = category === tab.id;
            const count =
              tab.id === "" ? summary?.total_changes : (byCat[tab.id] ?? 0);
            return (
              <button
                key={tab.id || "all"}
                type="button"
                aria-pressed={active}
                onClick={() => setCategory(tab.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                  active
                    ? "bg-indigo-600 text-white shadow-xs"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                <span>{tab.label}</span>
                {summary && (
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[10px] tabular-nums ${
                      active ? "bg-indigo-500 text-white" : "bg-slate-100 text-slate-500"
                    }`}
                  >
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor="changes-actor-filter" className="text-xs text-slate-500">
            Changed by:
          </label>
          <select
            id="changes-actor-filter"
            value={actor}
            onChange={(e) => setActor(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
          >
            <option value="">All Users</option>
            {actorOptions.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </div>
      </search>

      {/* Changes Table */}
      <DataTable
        title="Workspace Change Log"
        titleTooltipKey="changes_table"
        rows={data?.changes ?? []}
        columns={columns}
        rowKey={(row) => row.id}
        defaultSortKey="occurred_at"
        defaultSortDir="desc"
        searchPlaceholder="Search loaded changes, users, targets…"
        emptyMessage={
          error
            ? "Could not load change history."
            : loading
              ? "Loading change history…"
              : "No changes recorded in this date window yet."
        }
      />

      {data && (() => {
        const matchedTotal = data.total ?? data.changes.length;
        const displayedOffset = data.offset ?? offset;
        const startRow = matchedTotal === 0 || data.changes.length === 0 ? 0 : displayedOffset + 1;
        const endRow = Math.min(displayedOffset + data.changes.length, matchedTotal);
        const canPrev = !loading && displayedOffset > 0;
        const canNext = !loading && displayedOffset + CHANGES_PAGE_SIZE < matchedTotal;
        if (matchedTotal <= CHANGES_PAGE_SIZE && displayedOffset === 0) return null;
        return (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-600 shadow-xs">
            <span className="tabular-nums">
              Showing {startRow.toLocaleString()}–{endRow.toLocaleString()} of{" "}
              {matchedTotal.toLocaleString()} matching changes
            </span>
            <div className="inline-flex items-center gap-2">
              <button
                type="button"
                disabled={!canPrev}
                onClick={() => setOffset((prev) => Math.max(0, prev - CHANGES_PAGE_SIZE))}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                Previous
              </button>
              <button
                type="button"
                disabled={!canNext}
                onClick={() => setOffset((prev) => prev + CHANGES_PAGE_SIZE)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Next
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>
        );
      })()}
    </div>
  );
}
