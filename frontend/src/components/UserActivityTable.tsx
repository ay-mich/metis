import { useEffect, useMemo, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import { api, formatMoney, formatNumber, type UserEventsResponse } from "../lib/api";
import { formatDate, formatDateTime } from "../lib/localization";
import { useReportRefresh } from "../lib/useAnalyticsData";
import { useServerPagination } from "../lib/useServerPagination";
import { DataTable, type Column } from "./ui";

type UserEventRow = UserEventsResponse["events"][number];

type EventKind = "all" | "api" | "tool";
type SortCol = "occurred_at" | "name" | "tokens" | "cache_hit_ratio_pct" | "cost_usd" | "duration_ms";
type SortDir = "asc" | "desc";

interface Props {
  userIdentifier: string;
  days: number;
  startDate?: string;
  endDate?: string;
  agent: string;
}

const KIND_TABS: Array<{ id: EventKind; label: string }> = [
  { id: "all", label: "All Activity" },
  { id: "api", label: "API Requests" },
  { id: "tool", label: "Tool Calls" },
];

const API_ONLY_SORTS = new Set<SortCol>(["tokens", "cache_hit_ratio_pct", "cost_usd"]);

function formatTimestamp(iso: string): string {
  return formatDateTime(iso, undefined, true);
}

function formatDuration(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`;
  return `${ms} ms`;
}

function formatAgent(agentType: string): string {
  return isAgentId(agentType) ? AGENT_BY_ID[agentType].name : agentType;
}

export function UserActivityTable({ userIdentifier, days, startDate, endDate, agent }: Props) {
  const reportRefresh = useReportRefresh();
  const [kind, setKind] = useState<EventKind>("all");
  const [sortBy, setSortBy] = useState<SortCol>("occurred_at");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [data, setData] = useState<UserEventsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  const filterKey = `${days}|${startDate ?? ""}|${endDate ?? ""}|${agent}`;
  const [prevUser, setPrevUser] = useState(userIdentifier);
  const [prevFilterKey, setPrevFilterKey] = useState(filterKey);

  if (userIdentifier !== prevUser) {
    setPrevUser(userIdentifier);
    setPrevFilterKey(filterKey);
    setData(null);
    setKind("all");
    setSortBy("occurred_at");
    setSortDir("desc");
  } else if (filterKey !== prevFilterKey) {
    setPrevFilterKey(filterKey);
    setData(null);
  }

  const {
    pageSize,
    offset,
    searchInput,
    debouncedSearch,
    setOffset,
    setSearchInput,
    onPageSizeChange,
  } = useServerPagination({
    scopeKey: `${userIdentifier}|${filterKey}|${kind}|${sortBy}|${sortDir}`,
    resetKey: userIdentifier,
    total: data?.total,
  });

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api
      .userEvents(userIdentifier, {
        days,
        agent: agent || undefined,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        kind,
        search: debouncedSearch || undefined,
        sort_by: sortBy,
        sort_dir: sortDir,
        limit: pageSize,
        offset,
      }, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) {
          setData(res);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError((err as Error).message || "Failed to load activity log.");
          setLoading(false);
        }
      });
    return () => {
      controller.abort();
    };
  }, [userIdentifier, days, startDate, endDate, agent, kind, debouncedSearch, sortBy, sortDir, pageSize, offset, retryTick, reportRefresh]);

  const handleKindChange = (nextKind: EventKind) => {
    setKind(nextKind);
    setOffset(0);
    if (nextKind === "tool" && API_ONLY_SORTS.has(sortBy)) {
      setSortBy("occurred_at");
      setSortDir("desc");
    }
  };

  const columns = useMemo<Column<UserEventRow>[]>(() => {
    const base: Column<UserEventRow>[] = [
      {
        key: "occurred_at",
        label: "Timestamp",
        tooltipKey: "activity_timestamp",
        defaultSortDir: "desc",
        sortValue: (ev) => ev.occurred_at,
        cellClassName: "whitespace-nowrap tabular-nums text-slate-600",
        render: (ev) => <time dateTime={ev.occurred_at}>{formatTimestamp(ev.occurred_at)}</time>,
      },
      {
        key: "name",
        label: kind === "api" ? "Model" : kind === "tool" ? "Tool" : "Model / Tool",
        tooltipKey: "activity_target",
        defaultSortDir: "asc",
        sortValue: (ev) => ev.name,
        render: (ev) => (
          <div>
            <div className="flex items-center gap-2">
              <span
                className={`inline-flex shrink-0 items-center rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                  ev.kind === "api" ? "bg-indigo-50 text-indigo-700" : "bg-slate-100 text-slate-700"
                }`}
              >
                {ev.kind === "api" ? "API" : "Tool"}
              </span>
              <span className="font-mono font-medium text-slate-900">{ev.name}</span>
            </div>
            <div className="mt-0.5 text-[11px] text-slate-500">
              {formatAgent(ev.agent_type)}
              {ev.client_surface ? ` · ${ev.client_surface.toUpperCase()}` : ""}
            </div>
          </div>
        ),
      },
      {
        key: "outcome",
        label: "Outcome",
        tooltipKey: "activity_outcome",
        cellClassName: "whitespace-nowrap",
        render: (ev) =>
          ev.kind === "api" ? (
            ev.event_type === "api_error" ? (
              <span className="inline-flex items-center rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700">
                {ev.error_type || "error"}
                {ev.status_code ? ` (${ev.status_code})` : ""}
              </span>
            ) : (
              <span className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                OK
              </span>
            )
          ) : (
            <div className="flex items-center gap-1.5">
              {ev.decision && (
                <span
                  className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${
                    ev.decision === "accept"
                      ? "bg-emerald-50 text-emerald-700"
                      : "bg-amber-50 text-amber-700"
                  }`}
                >
                  {ev.decision}
                </span>
              )}
              {ev.success === false && (
                <span className="inline-flex items-center rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700">
                  failed
                </span>
              )}
              {!ev.decision && ev.success === true && (
                <span className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                  ok
                </span>
              )}
              {!ev.decision && ev.success === null && <span className="text-slate-400">—</span>}
            </div>
          ),
      },
    ];

    if (kind !== "tool") {
      base.push(
        {
          key: "tokens",
          label: "Tokens",
          tooltipKey: "activity_tokens",
          align: "right",
          defaultSortDir: "desc",
          sortValue: (ev) => ev.total_tokens,
          cellClassName: "whitespace-nowrap tabular-nums text-slate-700",
          render: (ev) =>
            ev.kind === "api" && ev.event_type === "api_request" ? (
              <div>
                <div className="font-medium text-slate-900">{formatNumber(ev.total_tokens)}</div>
                <div className="text-[10px] text-slate-500">
                  {formatNumber(ev.input_tokens)} in · {formatNumber(ev.output_tokens)} out
                </div>
              </div>
            ) : (
              <span className="text-slate-400">—</span>
            ),
        },
        {
          key: "cache_hit_ratio_pct",
          label: "Cache Hit",
          tooltipKey: "activity_cache_hit",
          align: "right",
          defaultSortDir: "desc",
          sortValue: (ev) => ev.cache_hit_ratio_pct,
          cellClassName: "whitespace-nowrap tabular-nums",
          render: (ev) =>
            ev.cache_hit_ratio_pct !== null ? (
              <span
                className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ${
                  ev.cache_hit_ratio_pct < 50
                    ? "bg-amber-50 text-amber-700"
                    : "bg-emerald-50 text-emerald-700"
                }`}
              >
                {ev.cache_hit_ratio_pct}%
              </span>
            ) : (
              <span className="text-slate-400">—</span>
            ),
        },
        {
          key: "cost_usd",
          label: "Est. Cost",
          tooltipKey: "activity_cost",
          align: "right",
          defaultSortDir: "desc",
          sortValue: (ev) => ev.cost_usd,
          cellClassName: "whitespace-nowrap font-medium tabular-nums text-slate-900",
          render: (ev) =>
            ev.kind === "api" && ev.event_type === "api_request" ? (
              <span title={ev.cost_source ?? undefined}>
                {ev.cost_source === "subscription"
                  ? "Subscription included"
                  : ev.cost_source === "unavailable"
                    ? "Unavailable"
                    : formatMoney(ev.cost_usd)}
              </span>
            ) : (
              <span className="font-normal text-slate-400">—</span>
            ),
        }
      );
    }

    base.push(
      {
        key: "duration_ms",
        label: "Duration",
        tooltipKey: "activity_duration",
        align: "right",
        defaultSortDir: "desc",
        sortValue: (ev) => ev.duration_ms,
        cellClassName: "whitespace-nowrap tabular-nums text-slate-600",
        render: (ev) => formatDuration(ev.duration_ms),
      },
      {
        key: "session",
        label: "Session",
        tooltipKey: "activity_session",
        align: "right",
        cellClassName: "whitespace-nowrap",
        render: (ev) =>
          ev.session_id && ev.session_id !== "unknown" ? (
            <button
              type="button"
              onClick={() => setSearchInput(ev.session_id)}
              className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600 hover:bg-indigo-50 hover:text-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              title={`Filter by session ${ev.session_id}`}
            >
              {ev.session_id.slice(0, 8)}
            </button>
          ) : (
            <span className="text-slate-400">—</span>
          ),
      }
    );

    return base;
  }, [kind]);

  const rows = data?.events ?? [];
  const rowKeys = useMemo(() => {
    const counts = new Map<string, number>();
    return rows.map((ev) => {
      const baseKey = `${ev.kind}-${ev.occurred_at}-${ev.session_id}-${ev.name}`;
      const seen = counts.get(baseKey) ?? 0;
      counts.set(baseKey, seen + 1);
      return `${baseKey}-${seen}`;
    });
  }, [rows]);

  const rowKeyMap = useMemo(() => {
    const map = new Map<UserEventRow, string>();
    rows.forEach((ev, idx) => map.set(ev, rowKeys[idx]));
    return map;
  }, [rows, rowKeys]);

  const emptyMessage =
    startDate && endDate
      ? `No matching events recorded between ${formatDate(startDate)} and ${formatDate(endDate)}.`
      : `No matching events recorded in the last ${days} days.`;

  return (
    <DataTable
      title="Recent Activity Log"
      titleTooltipKey="user_recent_activity"
      headerBadge={
        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
          <ShieldCheck className="h-3 w-3" aria-hidden="true" />
          Metadata only · no prompts
        </span>
      }
      toolbarRight={
        <div
          className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-xs"
          role="group"
          aria-label="Filter activity type"
        >
          {KIND_TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              aria-pressed={kind === t.id}
              onClick={() => handleKindChange(t.id)}
              className={`rounded-md px-2.5 py-1 font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
                kind === t.id ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      }
      rows={rows}
      columns={columns}
      rowKey={(ev) => rowKeyMap.get(ev) ?? `${ev.kind}-${ev.occurred_at}-${ev.session_id}`}
      searchValue={searchInput}
      onSearchChange={setSearchInput}
      searchPlaceholder="Search model, tool, session…"
      sortState={{ key: sortBy, dir: sortDir }}
      onSortChange={(key, dir) => {
        setSortBy(key as SortCol);
        setSortDir(dir);
      }}
      serverPagination={{
        total: data?.total ?? 0,
        offset: data?.offset ?? offset,
        pageSize,
        onOffsetChange: setOffset,
        onPageSizeChange,
        loading,
      }}
      itemLabel="events"
      loading={loading}
      loadingMessage="Loading activity log…"
      error={error}
      onRetry={() => setRetryTick((t) => t + 1)}
      emptyMessage={emptyMessage}
      tableClassName="min-w-[780px]"
      caption={`Individual API requests and tool calls for ${userIdentifier}`}
    />
  );
}
