import { useEffect, useMemo, useState } from "react";
import {
  Bot,
  Cpu,
  DollarSign,
  HardDrive,
  History,
  KeyRound,
  Layers,
  User,
  Users,
  X,
} from "lucide-react";
import { DataTable, InfoTooltip, type Column } from "../components/ui";
import { KpiCard } from "../components/KpiCard";
import {
  api,
  formatRelativeTime,
  type AuditChangeEntry,
  type ChangesResponse,
} from "../lib/api";
import { formatDateTime, useAppSettings } from "../lib/localization";
import { useReportRefresh } from "../lib/useAnalyticsData";
import { useServerPagination } from "../lib/useServerPagination";

type ChangesSortBy = "occurred_at" | "actor" | "category" | "action";

interface ChangesPageProps {
  days: number;
  startDate?: string;
  endDate?: string;
  entityType?: string;
  entityId?: string;
  onClearEntityFilter?: () => void;
  onSelectUser: (userIdentifier: string) => void;
}

const ENTITY_TYPE_LABELS: Record<string, string> = {
  seat: "Developer",
  ingest_key: "API Key",
  provider: "Provider",
  collector: "Collector",
  organization: "Workspace",
  workspace: "Workspace",
  membership: "Member",
  invitation: "Invitation",
  model_pricing: "Model Pricing",
  provider_subscription: "Subscription",
  report: "Report Import",
  roster: "Roster",
  seat_group: "Seats",
  dlq_event: "DLQ Event",
  content_captures: "Captures",
  instance_telemetry: "Usage Telemetry",
  user: "User",
};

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
  collector: {
    label: "Collector",
    badgeClass: "bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-200",
    icon: HardDrive,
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
  { id: "collector", label: "Collectors" },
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
  name: "Name",
  slug: "Workspace slug",
  key_prefix: "Key prefix",
  expires_at: "Key expiry",
  onboarding_completed: "Onboarding completed",
  privacy_mode: "Privacy mode",
  content_retention_days: "Content retention (days)",
  usage_telemetry_enabled: "Anonymous usage telemetry",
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
  default_seat_cost_usd: "Fallback seat cost",
  plan_name: "Subscription plan",
  seat_cost_usd: "Subscription seat cost",
  billing_cycle: "Billing cycle",
  monthly_seat_cost_usd: "Monthly seat equivalent",
  included_all_models: "Include all provider models",
  custom_seat_cost_override: "Custom seat cost override",
  agent_type: "Provider",
  model_pattern: "Model ID",
  billing_mode: "Billing mode",
  replacement_model: "Alternative model",
  input_per_1m: "Input rate",
  output_per_1m: "Output rate",
  cache_read_per_1m: "Cache read rate",
  cache_write_per_1m: "Cache write rate",
  events_updated: "Requests repriced",
  daily_rows_updated: "Daily totals rebuilt",
  plan: "Plan",
  seat_limit: "Seat limit",
  role: "Role",
  collector_id: "Collector ID",
  hostname: "Hostname",
  deployment_mode: "Deployment mode",
  deleted_records: "Report records deleted",
};

const NULL_VALUE_LABELS: Record<string, string> = {
  seat_limit: "Unlimited",
  default_team: "None",
};

function formatDiffValue(field: string, value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return NULL_VALUE_LABELS[field] ?? "None";
  }
  if (Array.isArray(value)) {
    if (field === "affected_developers") {
      return `${value.length} ${value.length === 1 ? "developer" : "developers"}`;
    }
    if (value.length === 0) return "None";
    return value.map((item) => formatDiffValue(field, item)).join(", ");
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (field === "expires_at" && typeof value === "string") return formatDateTime(value);
  if (
    (field === "monthly_seat_cost" ||
      field === "default_seat_cost_usd" ||
      field === "monthly_seat_cost_usd") &&
    typeof value === "number"
  ) {
    return `USD ${value.toFixed(2)}/mo`;
  }
  if (field === "seat_cost_usd" && typeof value === "number") {
    return `USD ${value.toFixed(2)}`;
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
        const nullLabel = NULL_VALUE_LABELS[item.field];
        const fromNull = item.from === null || item.from === undefined;
        const toNull = item.to === null || item.to === undefined;
        const fromStr = formatDiffValue(item.field, item.from);
        const toStr = formatDiffValue(item.field, item.to);
        const showSingleNullLabel = Boolean(nullLabel) && fromNull && toNull;
        const showFrom = !showSingleNullLabel && (!fromNull || Boolean(nullLabel));
        const showTo = !toNull || Boolean(nullLabel);
        return (
          <span
            key={item.field}
            className="inline-flex items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600"
          >
            <span className="font-medium text-slate-700">{label}:</span>
            {showFrom && (
              <span className="line-through opacity-70">{fromStr}</span>
            )}
            {showFrom && showTo && (
              <span aria-hidden="true">→</span>
            )}
            {showTo ? (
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

export function ChangesPage({
  days,
  startDate,
  endDate,
  entityType,
  entityId,
  onClearEntityFilter,
  onSelectUser,
}: ChangesPageProps) {
  useAppSettings();
  const [data, setData] = useState<ChangesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [category, setCategory] = useState("");
  const [actor, setActor] = useState("");
  const [sortBy, setSortBy] = useState<ChangesSortBy>("occurred_at");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const reportRefresh = useReportRefresh();
  const [refreshTick, setRefreshTick] = useState(0);

  const {
    pageSize,
    offset,
    searchInput,
    debouncedSearch,
    setOffset,
    setSearchInput,
    onPageSizeChange,
  } = useServerPagination({
    scopeKey: `${days}|${startDate ?? ""}|${endDate ?? ""}|${category}|${actor}|${entityType ?? ""}|${entityId ?? ""}|${sortBy}|${sortDir}`,
    total: data?.total,
  });

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api
      .changes(
        days,
        category || undefined,
        actor || undefined,
        debouncedSearch || undefined,
        startDate || undefined,
        endDate || undefined,
        pageSize,
        offset,
        sortBy,
        sortDir,
        controller.signal,
        entityType || undefined,
        entityId || undefined
      )
      .then((res) => {
        if (!controller.signal.aborted) setData(res);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) {
          setData(null);
          setError(err instanceof Error ? err.message : "Failed to load changes");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [days, startDate, endDate, category, actor, entityType, entityId, debouncedSearch, pageSize, offset, sortBy, sortDir, refreshTick, reportRefresh]);

  const columns = useMemo<Column<AuditChangeEntry>[]>(
    () => [
      {
        key: "occurred_at",
        label: "Timestamp",
        tooltipKey: "changes_when",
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
        tooltipKey: "changes_actor",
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
        tooltipKey: "changes_category",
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
        tooltipKey: "changes_summary",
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
        tooltipKey: "changes_target",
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
                    className={`rounded-full px-1.5 py-0.5 text-[10px] tabular-nums ${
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

      {(entityType || entityId) && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-indigo-200 bg-indigo-50/70 px-3.5 py-2 text-xs text-indigo-900"
        >
          <div className="flex flex-wrap items-center gap-1.5">
            <History className="h-3.5 w-3.5 text-indigo-600" aria-hidden="true" />
            <span>
              Filtered by{" "}
              {entityType && (
                <strong className="font-semibold">
                  {ENTITY_TYPE_LABELS[entityType] ?? entityType}
                </strong>
              )}
              {entityType && entityId ? ": " : ""}
              {entityId && (
                <span className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] text-indigo-800 ring-1 ring-inset ring-indigo-200">
                  {entityId}
                </span>
              )}
            </span>
            <InfoTooltip tooltipKey="changes_entity_filter" />
          </div>
          {onClearEntityFilter && (
            <button
              type="button"
              onClick={onClearEntityFilter}
              className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-white px-2 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <X className="h-3 w-3" aria-hidden="true" />
              Clear filter
            </button>
          )}
        </div>
      )}

      {/* Changes Table */}
      <DataTable
        title="Workspace Change Log"
        titleTooltipKey="changes_table"
        rows={data?.changes ?? []}
        columns={columns}
        rowKey={(row) => row.id}
        sortState={{ key: sortBy, dir: sortDir }}
        onSortChange={(key, dir) => {
          if (
            key === "occurred_at" ||
            key === "actor" ||
            key === "category" ||
            key === "action"
          ) {
            setSortBy(key);
            setSortDir(dir);
          }
        }}
        searchValue={searchInput}
        onSearchChange={setSearchInput}
        searchPlaceholder="Search changes, users, targets…"
        itemLabel="changes"
        loading={loading}
        loadingMessage="Loading change history…"
        error={error}
        onRetry={() => setRefreshTick((t) => t + 1)}
        serverPagination={{
          total: data?.total ?? data?.changes.length ?? 0,
          offset: data?.offset ?? offset,
          pageSize,
          onOffsetChange: setOffset,
          onPageSizeChange,
          loading,
        }}
        emptyMessage={
          entityType || entityId
            ? "No changes recorded for this target in this date window."
            : "No changes recorded in this date window yet."
        }
      />
    </div>
  );
}
