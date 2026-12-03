import { useEffect, useId, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Search,
  ShieldCheck,
  X,
} from "lucide-react";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import { api, formatNumber, formatMoney, type UserEventsResponse } from "../lib/api";
import { formatDate, formatDateTime } from "../lib/localization";
import type { TooltipKey } from "../lib/tooltips";
import { InfoTooltip } from "./InfoTooltip";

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
  const [kind, setKind] = useState<EventKind>("all");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [sortBy, setSortBy] = useState<SortCol>("occurred_at");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [pageSize, setPageSize] = useState(50);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<UserEventsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sortAnnouncement, setSortAnnouncement] = useState("");
  const [retryTick, setRetryTick] = useState(0);

  const filterKey = `${days}|${startDate ?? ""}|${endDate ?? ""}|${agent}`;
  const [prevUser, setPrevUser] = useState(userIdentifier);
  const [prevFilterKey, setPrevFilterKey] = useState(filterKey);

  if (userIdentifier !== prevUser) {
    setPrevUser(userIdentifier);
    setPrevFilterKey(filterKey);
    setData(null);
    setSearchInput("");
    setDebouncedSearch("");
    setKind("all");
    setSortBy("occurred_at");
    setSortDir("desc");
    setOffset(0);
  } else if (filterKey !== prevFilterKey) {
    setPrevFilterKey(filterKey);
    setData(null);
    setOffset(0);
  }

  const headingId = useId();
  const searchId = useId();

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === debouncedSearch) return;
    const timer = window.setTimeout(() => {
      setDebouncedSearch(trimmed);
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchInput, debouncedSearch]);

  useEffect(() => {
    let cancelled = false;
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
      })
      .then((res) => {
        if (!cancelled) {
          setData(res);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError((err as Error).message || "Failed to load activity log.");
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [userIdentifier, days, startDate, endDate, agent, kind, debouncedSearch, sortBy, sortDir, pageSize, offset, retryTick]);

  const handleKindChange = (nextKind: EventKind) => {
    setKind(nextKind);
    setOffset(0);
    if (nextKind === "tool" && API_ONLY_SORTS.has(sortBy)) {
      setSortBy("occurred_at");
      setSortDir("desc");
    }
  };

  const handleSort = (col: SortCol, label: string) => {
    const nextDir: SortDir =
      sortBy === col ? (sortDir === "asc" ? "desc" : "asc") : col === "name" ? "asc" : "desc";
    setSortBy(col);
    setSortDir(nextDir);
    setOffset(0);
    const dirWord = nextDir === "asc" ? "ascending" : "descending";
    setSortAnnouncement(`Sorted by ${label}, ${dirWord}`);
  };

  const renderSortHeader = (
    col: SortCol,
    label: string,
    tooltipKey: TooltipKey,
    align: "left" | "right" = "left"
  ) => {
    const active = sortBy === col;
    const ariaSort = active ? (sortDir === "asc" ? "ascending" : "descending") : undefined;
    return (
      <th
        scope="col"
        aria-sort={ariaSort}
        className={`font-medium ${align === "right" ? "text-right" : "text-left"}`}
      >
        <div
          className={`inline-flex items-center gap-1 px-4 py-2.5 ${
            align === "right" ? "justify-end" : ""
          }`}
        >
          <button
            type="button"
            onClick={() => handleSort(col, label)}
            className="inline-flex min-h-6 items-center gap-1 rounded text-slate-600 hover:text-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            <span>{label}</span>
            {active ? (
              sortDir === "asc" ? (
                <ArrowUp className="h-3 w-3 text-indigo-600" aria-hidden="true" />
              ) : (
                <ArrowDown className="h-3 w-3 text-indigo-600" aria-hidden="true" />
              )
            ) : (
              <ArrowUpDown className="h-3 w-3 text-slate-300" aria-hidden="true" />
            )}
          </button>
          <InfoTooltip tooltipKey={tooltipKey} />
        </div>
      </th>
    );
  };

  const total = data?.total ?? 0;
  const events = data?.events ?? [];
  const displayedOffset = data?.offset ?? offset;
  const startRow = total === 0 || events.length === 0 ? 0 : displayedOffset + 1;
  const endRow = Math.min(displayedOffset + events.length, total);
  const canPrev = !loading && displayedOffset > 0;
  const canNext = !loading && displayedOffset + pageSize < total;

  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id={headingId} className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span>Recent Activity Log</span>
            <InfoTooltip tooltipKey="user_recent_activity" />
          </h2>
          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
            <ShieldCheck className="h-3 w-3" aria-hidden="true" />
            Metadata only · no prompts
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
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
                  kind === t.id
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          <search>
            <div className="relative">
              <label htmlFor={searchId} className="sr-only">
                Search activity by model, tool, error, or session ID
              </label>
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
                aria-hidden="true"
              />
              <input
                id={searchId}
                name="activity_search"
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search model, tool, session…"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                className="w-56 rounded-lg border border-slate-300 bg-white py-1.5 pl-8 pr-7 text-xs text-slate-800 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-indigo-600"
              />
              {searchInput && (
                <button
                  type="button"
                  onClick={() => setSearchInput("")}
                  aria-label="Clear search"
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-700"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              )}
            </div>
          </search>
        </div>
      </div>

      <div role="status" className="sr-only">
        {sortAnnouncement}
      </div>

      {error ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 px-5 py-6 text-xs text-rose-700">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setRetryTick((t) => t + 1)}
            className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 font-medium text-rose-700 hover:bg-rose-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-600"
          >
            Retry
          </button>
        </div>
      ) : (
        <div
          className="overflow-x-auto"
          role="region"
          aria-labelledby={headingId}
          tabIndex={0}
        >
          <table className="w-full min-w-[780px] text-left text-xs">
            <caption className="sr-only">
              Individual API requests and tool calls for {userIdentifier}
            </caption>
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                {renderSortHeader("occurred_at", "Timestamp", "activity_timestamp", "left")}
                {renderSortHeader(
                  "name",
                  kind === "api" ? "Model" : kind === "tool" ? "Tool" : "Model / Tool",
                  "activity_target",
                  "left"
                )}
                <th scope="col" className="px-4 py-2.5 font-medium">
                  <span className="inline-flex items-center gap-1">
                    Outcome <InfoTooltip tooltipKey="activity_outcome" />
                  </span>
                </th>
                {kind !== "tool" && (
                  <>
                    {renderSortHeader("tokens", "Tokens", "activity_tokens", "right")}
                    {renderSortHeader("cache_hit_ratio_pct", "Cache Hit", "activity_cache_hit", "right")}
                    {renderSortHeader("cost_usd", "Est. Cost", "activity_cost", "right")}
                  </>
                )}
                {renderSortHeader("duration_ms", "Duration", "activity_duration", "right")}
                <th scope="col" className="px-4 py-2.5 text-right font-medium">
                  <span className="inline-flex items-center gap-1">
                    Session <InfoTooltip tooltipKey="activity_session" />
                  </span>
                </th>
              </tr>
            </thead>
            <tbody className={`divide-y divide-slate-100 transition-opacity ${loading && events.length > 0 ? "opacity-55" : ""}`}>
              {loading && events.length === 0 ? (
                <tr>
                  <td colSpan={kind === "tool" ? 5 : 8} className="px-5 py-8 text-center text-slate-400">
                    Loading activity log…
                  </td>
                </tr>
              ) : events.length === 0 ? (
                <tr>
                  <td colSpan={kind === "tool" ? 5 : 8} className="px-5 py-8 text-center text-slate-400">
                    {startDate && endDate
                      ? `No matching events recorded between ${formatDate(startDate)} and ${formatDate(endDate)}.`
                      : `No matching events recorded in the last ${days} days.`}
                  </td>
                </tr>
              ) : (
                events.map((ev, idx) => (
                  <tr
                    key={`${ev.kind}-${ev.occurred_at}-${ev.session_id}-${idx}`}
                    className="hover:bg-slate-50/70"
                  >
                    <td className="whitespace-nowrap px-4 py-2.5 tabular-nums text-slate-600">
                      <time dateTime={ev.occurred_at}>{formatTimestamp(ev.occurred_at)}</time>
                    </td>

                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2">
                        <span
                          className={`inline-flex shrink-0 items-center rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                            ev.kind === "api"
                              ? "bg-indigo-50 text-indigo-700"
                              : "bg-slate-100 text-slate-700"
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
                    </td>

                    <td className="whitespace-nowrap px-4 py-2.5">
                      {ev.kind === "api" ? (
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
                          {!ev.decision && ev.success === null && (
                            <span className="text-slate-400">—</span>
                          )}
                        </div>
                      )}
                    </td>

                    {kind !== "tool" && (
                      <>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums text-slate-700">
                          {ev.kind === "api" && ev.event_type === "api_request" ? (
                            <div>
                              <div className="font-medium text-slate-900">
                                {formatNumber(ev.total_tokens)}
                              </div>
                              <div className="text-[10px] text-slate-500">
                                {formatNumber(ev.input_tokens)} in · {formatNumber(ev.output_tokens)} out
                              </div>
                            </div>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>

                        <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums">
                          {ev.cache_hit_ratio_pct !== null ? (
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
                          )}
                        </td>

                        <td className="whitespace-nowrap px-4 py-2.5 text-right font-medium tabular-nums text-slate-900">
                          {ev.kind === "api" && ev.event_type === "api_request" ? (
                            <span title={ev.cost_source ?? undefined}>
                              {ev.cost_source === "subscription" ? "Subscription included"
                                : ev.cost_source === "unavailable" ? "Unavailable" : formatMoney(ev.cost_usd)}
                            </span>
                          ) : (
                            <span className="font-normal text-slate-400">—</span>
                          )}
                        </td>
                      </>
                    )}

                    <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums text-slate-600">
                      {formatDuration(ev.duration_ms)}
                    </td>

                    <td className="whitespace-nowrap px-4 py-2.5 text-right">
                      {ev.session_id && ev.session_id !== "unknown" ? (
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
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Pagination Footer */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-xs text-slate-600">
        <div className="flex items-center gap-2 tabular-nums">
          <span>
            {total === 0
              ? "0 events"
              : `Showing ${startRow.toLocaleString()}–${endRow.toLocaleString()} of ${total.toLocaleString()} events`}
          </span>
          {loading && events.length > 0 && (
            <span className="text-[11px] text-slate-400" role="status">
              Updating…
            </span>
          )}
        </div>
        <div className="flex items-center gap-3">
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-500">
            Rows
            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setOffset(0);
              }}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700"
            >
              <option value={25}>25</option>
              <option value={50}>50</option>
              <option value={100}>100</option>
            </select>
          </label>
          <div className="inline-flex items-center gap-1">
            <button
              type="button"
              onClick={() => setOffset(Math.max(0, offset - pageSize))}
              disabled={!canPrev || loading}
              aria-label="Previous page"
              className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Prev
            </button>
            <button
              type="button"
              onClick={() => setOffset(offset + pageSize)}
              disabled={!canNext || loading}
              aria-label="Next page"
              className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
