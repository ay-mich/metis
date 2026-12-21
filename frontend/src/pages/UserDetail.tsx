import { InsightBars } from "../components/InsightBars";
import { ToolEventCount, useToolEventDrilldown } from "../components/ToolEventDrilldown";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  ArrowLeft,
  Calendar,
  Check,
  Clock,
  DollarSign,
  Eye,
  Gauge,
  History,
  Pencil,
  X,
  Zap,
} from "lucide-react";
import {
  api,
  formatActiveTimeSource,
  formatCacheSavings,
  formatCostCoverage,
  formatKnownCost,
  formatNumber,
  formatMoney,
  knownCost,
  type ContentCapturesResponse,
  type PrivacyMode,
  type UserDetailResponse,
} from "../lib/api";
import { AnalyticsError } from "../components/AnalyticsError";
import { getAgentLabel } from "../lib/agents";
import { PRODUCT_NAME } from "../lib/brand";
import { formatDate, useAppSettings, useLocalization } from "../lib/localization";
import { useAnalyticsData, useReportRefresh } from "../lib/useAnalyticsData";
import { useServerPagination } from "../lib/useServerPagination";
import { formatMoneyAxis } from "../lib/money";
import { useChartTheme } from "../lib/chartTheme";
import { isPlainLeftClick } from "../lib/router";
import { getTooltip } from "../lib/tooltips";
import {
  CaptureFeedCard,
  DataTable,
  InfoTooltip,
  KpiCard,
  type Column,
} from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import type { CaptureTypeFilter } from "../components/CaptureFeedCard";
import { UserActivityTable } from "../components/UserActivityTable";

interface Props {
  userIdentifier: string;
  days: number;
  startDate?: string;
  endDate?: string;
  agent: string;
  teams: string[];
  canEdit: boolean;
  privacyMode?: PrivacyMode;
  canViewCaptures?: boolean;
  backLabel: string;
  historyHref?: string;
  onViewHistory?: () => void;
  onBack: () => void;
  onTeamsChanged?: () => void;
  onUserNameLoaded?: (displayName: string) => void;
}

function formatPctDelta(pct: number | null, days: number): string {
  if (pct === null) return `No activity in prior ${days}d`;
  const sign = pct > 0 ? "+" : "";
  return `${sign}${pct}% vs prior ${days}d`;
}

export function UserDetail({
  userIdentifier,
  days,
  startDate,
  endDate,
  agent,
  teams,
  canEdit,
  privacyMode,
  canViewCaptures = false,
  backLabel,
  historyHref,
  onViewHistory,
  onBack,
  onTeamsChanged,
  onUserNameLoaded,
}: Props) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    (signal: AbortSignal) => api.userDetail(userIdentifier, days, agent, startDate, endDate, appSettings.default_dormant_days, signal),
    [userIdentifier, days, agent, startDate, endDate, appSettings.default_dormant_days]
  );
  const { data, failed, retry } = useAnalyticsData(load);
  const { openToolEvents, toolEventsDialog } = useToolEventDrilldown({ days, startDate, endDate, agent });
  const reportRefresh = useReportRefresh();

  const [editing, setEditing] = useState(false);
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editTeamName, setEditTeamName] = useState("");
  const [editUseCustomCost, setEditUseCustomCost] = useState(false);
  const [editSeatCost, setEditSeatCost] = useState("0");
  const [editLicensed, setEditLicensed] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);
  const saveNoticeTimerRef = useRef<number | null>(null);
  const [userCaptures, setUserCaptures] = useState<ContentCapturesResponse | null>(null);
  const [capturesLoading, setCapturesLoading] = useState(false);
  const [hasAnyCaptures, setHasAnyCaptures] = useState(false);
  const [captureType, setCaptureType] = useState<CaptureTypeFilter>("");

  const captureScopeKey = `${userIdentifier}|${days}|${startDate ?? ""}|${endDate ?? ""}|${agent}`;
  const [prevCaptureScopeKey, setPrevCaptureScopeKey] = useState(captureScopeKey);
  if (captureScopeKey !== prevCaptureScopeKey) {
    setPrevCaptureScopeKey(captureScopeKey);
    setUserCaptures(null);
    setHasAnyCaptures(false);
    setCaptureType("");
  }

  const {
    pageSize: capturePageSize,
    offset: captureOffset,
    searchInput: captureSearchInput,
    debouncedSearch: debouncedCaptureSearch,
    setOffset: setCaptureOffset,
    setSearchInput: setCaptureSearchInput,
    onPageSizeChange: onCapturePageSizeChange,
  } = useServerPagination({
    scopeKey: `${captureScopeKey}|${captureType}`,
    resetKey: captureScopeKey,
    total: userCaptures?.total_count,
  });

  useEffect(() => {
    if (!canViewCaptures) {
      setUserCaptures(null);
      setHasAnyCaptures(false);
      setCapturesLoading(false);
      return;
    }
    const controller = new AbortController();
    setCapturesLoading(true);
    api
      .contentCaptures({
        days,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        provider: agent || undefined,
        user_identifier: userIdentifier,
        capture_type: captureType || undefined,
        search: debouncedCaptureSearch || undefined,
        limit: capturePageSize,
        offset: captureOffset,
      }, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) {
          setUserCaptures(res);
          if (res.total_count > 0) setHasAnyCaptures(true);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setUserCaptures(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setCapturesLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [
    canViewCaptures,
    days,
    startDate,
    endDate,
    agent,
    userIdentifier,
    captureType,
    debouncedCaptureSearch,
    capturePageSize,
    captureOffset,
    reportRefresh,
  ]);

  const formId = useId();
  const teamListId = `${formId}-teams`;
  const displayNameId = `${formId}-display-name`;
  const teamInputId = `${formId}-team`;
  const costModeId = `${formId}-cost-mode`;
  const costInputId = `${formId}-cost`;
  const licensedInputId = `${formId}-licensed`;
  const editHeadingId = `${formId}-heading`;

  useEffect(() => {
    setEditing(false);
    setSaveError(null);
  }, [userIdentifier]);

  useEffect(() => {
    return () => {
      if (saveNoticeTimerRef.current !== null) {
        window.clearTimeout(saveNoticeTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (data?.profile) {
      if (onUserNameLoaded) {
        onUserNameLoaded(data.profile.display_name);
      } else {
        document.title = `${data.profile.display_name} | ${PRODUCT_NAME}`;
      }
    }
  }, [data?.profile, onUserNameLoaded]);

  const toolColumns = useMemo<Column<UserDetailResponse["top_tools"][number]>[]>(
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
        render: (t) => (
          <ToolEventCount count={t.calls} label={`View ${t.calls} calls for ${t.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: t.tool_name, outcome: "all", user_identifier: userIdentifier })} />
        ),
      },
      {
        key: "accepted",
        label: "Accepted",
        tooltipKey: "tool_accepted",
        align: "right",
        sortValue: (t) => t.accepted,
        cellClassName: "tabular-nums text-emerald-700",
        render: (t) => (
          <ToolEventCount count={t.accepted} label={`View ${t.accepted} accepted calls for ${t.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: t.tool_name, outcome: "accepted", user_identifier: userIdentifier })} />
        ),
      },
      {
        key: "rejected",
        label: "Rejected",
        tooltipKey: "tool_rejected",
        align: "right",
        sortValue: (t) => t.rejected,
        cellClassName: "tabular-nums text-amber-700",
        render: (t) => (
          <ToolEventCount count={t.rejected} label={`View ${t.rejected} rejected calls for ${t.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: t.tool_name, outcome: "rejected", user_identifier: userIdentifier })} />
        ),
      },
      {
        key: "failed",
        label: "Failures",
        tooltipKey: "tool_detail_failures",
        align: "right",
        sortValue: (t) => t.failed,
        cellClassName: "tabular-nums text-rose-600",
        render: (t) => t.failed === undefined ? "—" : (
          <ToolEventCount count={t.failed} label={`View ${t.failed} failures for ${t.tool_name}`}
            onOpen={() => openToolEvents({ tool_name: t.tool_name, outcome: "failed", user_identifier: userIdentifier })} />
        ),
      },
      {
        key: "accept_rate_pct",
        label: "Accept Rate",
        tooltipKey: "tool_accept_rate",
        align: "right",
        sortValue: (t) => t.accept_rate_pct,
        cellClassName: "tabular-nums",
        render: (t) => (t.accept_rate_pct !== null ? `${t.accept_rate_pct}%` : "—"),
      },
      {
        key: "avg_duration_ms",
        label: "Avg Duration",
        tooltipKey: "tool_avg_duration",
        align: "right",
        sortValue: (t) => t.avg_duration_ms,
        cellClassName: "tabular-nums text-slate-600",
        render: (t) => `${t.avg_duration_ms.toLocaleString()} ms`,
      },
    ],
    [openToolEvents, userIdentifier]
  );

  const captureTypeCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const row of userCaptures?.by_type ?? []) {
      counts[row.capture_type] = row.captures;
    }
    return counts;
  }, [userCaptures]);

  if (!failed && !data) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to {backLabel}
        </button>
        <div role="status" className="p-8 text-sm text-slate-500">Loading developer analytics…</div>
      </div>
    );
  }

  if (failed || !data) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to {backLabel}
        </button>
        <AnalyticsError retry={retry}>Could not load developer analytics.</AnalyticsError>
      </div>
    );
  }

  const openEditor = () => {
    if (!data) return;
    const { profile: p } = data;
    setEditDisplayName(p.display_name === p.user_identifier ? "" : p.display_name);
    setEditTeamName(p.team_name);
    setEditUseCustomCost(Boolean(p.custom_seat_cost_override));
    setEditSeatCost(String(p.monthly_seat_cost));
    setEditLicensed(p.is_licensed);
    setSaveError(null);
    setSaveNotice(null);
    setEditing(true);
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaveError(null);
    setSaveNotice(null);

    let parsedCost: number | undefined;
    if (editUseCustomCost) {
      const trimmedCost = editSeatCost.trim();
      const candidate = Number(trimmedCost);
      if (trimmedCost === "" || !Number.isFinite(candidate) || candidate < 0) {
        setSaveError("Monthly seat cost must be a valid non-negative number.");
        return;
      }
      parsedCost = candidate;
    }

    setSaving(true);
    try {
      const payload: Parameters<typeof api.updateUserProfile>[1] = {
        display_name: editDisplayName.trim() || null,
        team_name: editTeamName.trim() || "Unassigned",
        is_licensed: editLicensed,
      };
      if (editUseCustomCost && parsedCost !== undefined) {
        payload.monthly_seat_cost = parsedCost;
      } else if (data.profile.custom_seat_cost_override) {
        payload.use_provider_pricing = true;
      }
      await api.updateUserProfile(userIdentifier, payload);
      retry();
      setEditing(false);
      setSaveNotice("Developer settings updated.");
      onTeamsChanged?.();
      if (saveNoticeTimerRef.current !== null) {
        window.clearTimeout(saveNoticeTimerRef.current);
      }
      saveNoticeTimerRef.current = window.setTimeout(() => {
        setSaveNotice(null);
        saveNoticeTimerRef.current = null;
      }, 3000);
    } catch (err) {
      setSaveError((err as Error).message || "Failed to update developer settings.");
    } finally {
      setSaving(false);
    }
  };

  const { profile, summary } = data;
  const windowDays = data.days ?? days;
  const windowPhrase = startDate || endDate ? "in the selected date range" : `in the last ${windowDays} days`;
  const cacheHitDelta =
    summary.prev_cache_hit_ratio_pct !== null
      ? Number((summary.cache_hit_ratio_pct - summary.prev_cache_hit_ratio_pct).toFixed(1))
      : null;
  const formattedCacheSavings = formatCacheSavings(
    summary.estimated_savings_usd,
    summary.cache_read_tokens,
    summary.priced_cache_reads
  );
  const cacheSavingsSubtext =
    formattedCacheSavings === "Unavailable"
      ? "Savings unavailable"
      : cacheHitDelta !== null
        ? `Saved ${formattedCacheSavings}`
        : `Est. saved ${formattedCacheSavings}`;
  const modelCostData = data.by_model
    .map((row) => ({ ...row, cost_usd: knownCost(row.cost_usd, row.cost_coverage) }))
    .filter((row): row is typeof row & { cost_usd: number } => row.cost_usd !== null);


  return (
    <div className="space-y-6">
      {/* Top navigation & profile header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Back to {backLabel}
          </button>

          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <h1 className="text-xl font-semibold text-slate-900">{profile.display_name}</h1>
            <span
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium capitalize ${
                profile.status === "active"
                  ? "bg-emerald-50 text-emerald-700"
                  : "bg-amber-50 text-amber-700"
              }`}
            >
              {profile.status}
            </span>
            <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
              {profile.team_name}
            </span>
            {profile.is_licensed && (
              <span className="inline-flex flex-wrap items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-700 tabular-nums">
                Licensed · {formatMoney(profile.monthly_seat_cost)}/mo
                {profile.custom_seat_cost_override ? (
                  <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                    Custom
                  </span>
                ) : (profile.provider_subscriptions?.length ?? 0) > 0 ? (
                  <span className="text-indigo-500">
                    ({profile.provider_subscriptions!
                      .map((sub) => `${getAgentLabel(sub.agent_type)} ${formatMoney(sub.monthly_seat_cost_usd)}`)
                      .join(" + ")})
                  </span>
                ) : null}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
            <span>{profile.user_identifier}</span>
            <span className="inline-flex items-center gap-1">
              <Calendar className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
              First seen:{" "}
              <span className="tabular-nums text-slate-700">
                {profile.first_seen_at
                  ? formatDate(profile.first_seen_at, appSettings)
                  : "Never"}
              </span>
            </span>
            <span>
              Last seen:{" "}
              <span className="tabular-nums text-slate-700">
                {profile.last_seen_at
                  ? formatDate(profile.last_seen_at, appSettings)
                  : "Never"}
              </span>
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {historyHref && onViewHistory && (
            <a
              href={historyHref}
              title={getTooltip("changes_view_history").text}
              onClick={(e) => {
                if (isPlainLeftClick(e)) {
                  e.preventDefault();
                  onViewHistory();
                }
              }}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <History className="h-3.5 w-3.5" aria-hidden="true" />
              View history
            </a>
          )}
          {canEdit && <button
            type="button"
            onClick={() => (editing ? setEditing(false) : openEditor())}
            aria-expanded={editing}
            aria-controls={`${formId}-panel`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            {editing ? (
              <>
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                Close
              </>
            ) : (
              <>
                <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                Edit User
              </>
            )}
          </button>}
        </div>
      </div>

      {saveNotice && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-800"
        >
          <Check className="h-4 w-4 text-emerald-600" aria-hidden="true" />
          {saveNotice}
        </div>
      )}

      {canEdit && editing && (
        <section
          id={`${formId}-panel`}
          className="rounded-xl border border-indigo-200 bg-white p-5 shadow-xs"
        >
          <form onSubmit={handleSaveProfile} aria-labelledby={editHeadingId} className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 id={editHeadingId} className="text-sm font-semibold text-slate-900">
                  Developer Settings
                </h2>
                <p className="text-xs text-slate-500">
                  Changes apply immediately across dashboards without re-running agent setup.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <div className="flex flex-col gap-1">
                <label htmlFor={teamInputId} className="text-xs font-medium text-slate-700">
                  Team
                </label>
                <input
                  id={teamInputId}
                  name="team_name"
                  type="text"
                  list={teamListId}
                  value={editTeamName}
                  onChange={(e) => setEditTeamName(e.target.value)}
                  placeholder="e.g. Platform"
                  enterKeyHint="next"
                  className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-indigo-600"
                />
                <datalist id={teamListId}>
                  {teams.map((t) => (
                    <option key={t} value={t} />
                  ))}
                </datalist>
              </div>

              <div className="flex flex-col gap-1">
                <label htmlFor={displayNameId} className="text-xs font-medium text-slate-700">
                  Display Name
                </label>
                <input
                  id={displayNameId}
                  name="display_name"
                  type="text"
                  autoComplete="name"
                  value={editDisplayName}
                  onChange={(e) => setEditDisplayName(e.target.value)}
                  placeholder={profile.user_identifier}
                  enterKeyHint="next"
                  className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-indigo-600"
                />
              </div>

              <div className="flex flex-col gap-1">
                <label htmlFor={costModeId} className="inline-flex items-center gap-1 text-xs font-medium text-slate-700">
                  Seat Fee Pricing
                  <InfoTooltip tooltipKey="seat_cost_mode" />
                </label>
                <select
                  id={costModeId}
                  value={editUseCustomCost ? "custom" : "automatic"}
                  onChange={(e) => {
                    setEditUseCustomCost(e.target.value === "custom");
                    if (saveError) setSaveError(null);
                  }}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-indigo-600"
                >
                  <option value="automatic">Automatic (from provider subscriptions)</option>
                  <option value="custom">Custom monthly override (USD)</option>
                </select>
                {editUseCustomCost ? (
                  <div className="mt-1 flex flex-col gap-1">
                    <label htmlFor={costInputId} className="text-[11px] font-medium text-slate-600">
                      Custom Monthly Seat Cost (USD)
                    </label>
                    <input
                      id={costInputId}
                      name="monthly_seat_cost"
                      type="text"
                      inputMode="decimal"
                      value={editSeatCost}
                      onChange={(e) => {
                        setEditSeatCost(e.target.value);
                        if (saveError) setSaveError(null);
                      }}
                      aria-invalid={saveError ? "true" : undefined}
                      enterKeyHint="done"
                      className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs tabular-nums text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-indigo-600"
                    />
                  </div>
                ) : (
                  <p className="mt-1 text-[11px] text-slate-500 tabular-nums">
                    {(profile.provider_subscriptions?.length ?? 0) > 0
                      ? `Calculated from ${profile.provider_subscriptions!
                          .map((sub) => `${getAgentLabel(sub.agent_type)} (${formatMoney(sub.monthly_seat_cost_usd)}/mo)`)
                          .join(" + ")}. Manage rates in Settings → Costs & Reporting.`
                      : profile.seat_cost_source === "provider_subscription"
                        ? "USD 0.00/mo (no subscribed provider telemetry matched for this developer)."
                        : "Calculated from workspace fallback seat rate. Configure provider plans in Settings → Costs & Reporting."}
                  </p>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-4 border-t border-slate-100 pt-3">
              <div className="flex items-center gap-2">
                <input
                  id={licensedInputId}
                  name="is_licensed"
                  type="checkbox"
                  checked={editLicensed}
                  onChange={(e) => setEditLicensed(e.target.checked)}
                  className="h-4 w-4 rounded border-slate-300 accent-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                />
                <label htmlFor={licensedInputId} className="text-xs text-slate-700">
                  Licensed seat (included in seat utilization &amp; reclaimable spend)
                </label>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setEditing(false)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                >
                  {saving ? "Saving…" : "Save changes"}
                </button>
              </div>
            </div>

            {saveError && (
              <div role="alert" className="text-xs font-medium text-rose-600">
                {saveError}
              </div>
            )}
          </form>
        </section>
      )}

      {/* Primary KPIs with period-over-period trends */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Known API Spend"
          tooltipKey="estimated_spend"
          value={formatKnownCost(summary.total_cost_usd, summary.cost_coverage)}
          subtext={formatCostCoverage(summary.cost_coverage) ?? formatPctDelta(summary.cost_change_pct, windowDays)}
          accent="indigo"
          icon={<DollarSign className="h-4 w-4" aria-hidden="true" />}
        />
        <KpiCard
          label="Sessions & Active Time"
          tooltipKey="user_sessions_active_time"
          value={`${summary.sessions.toLocaleString()} · ${summary.active_time_source === "unavailable" ? "—" : `${summary.active_hours}h`}`}
          subtext={formatActiveTimeSource(summary.active_time_source)}
          icon={<Clock className="h-4 w-4" aria-hidden="true" />}
        />
        <KpiCard
          label="API Requests"
          tooltipKey="api_requests"
          value={summary.total_requests.toLocaleString()}
          subtext={`${formatPctDelta(summary.requests_change_pct, windowDays)} · ${summary.avg_latency_ms > 0
            ? `${summary.avg_latency_ms.toLocaleString()} ms avg` : "No request timings"}`}
          icon={<Zap className="h-4 w-4" aria-hidden="true" />}
        />
        <KpiCard
          label="Cache Hit Ratio"
          tooltipKey="cache_hit_ratio"
          value={
            summary.input_tokens + summary.cache_read_tokens + summary.cache_creation_tokens > 0
              ? `${summary.cache_hit_ratio_pct}%`
              : "—"
          }
          subtext={
            cacheHitDelta !== null
              ? `${cacheHitDelta >= 0 ? "+" : ""}${cacheHitDelta}pp vs prior ${windowDays}d · ${cacheSavingsSubtext}`
              : cacheSavingsSubtext
          }
          accent={
            summary.input_tokens + summary.cache_read_tokens + summary.cache_creation_tokens > 0
              ? summary.cache_hit_ratio_pct >= appSettings.cache_hit_target_pct
                ? "emerald"
                : "amber"
              : "default"
          }
          icon={<Gauge className="h-4 w-4" aria-hidden="true" />}
        />
      </div>

      {/* Secondary quick stats strip */}
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
          <div className="inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">
            <span>Total Tokens</span>
            <InfoTooltip tooltipKey="total_tokens" />
          </div>
          <div className="mt-1 text-lg font-semibold tabular-nums text-slate-900">
            {formatNumber(summary.total_tokens)}
          </div>
          <div className="text-[11px] text-slate-500">
            In {formatNumber(summary.input_tokens)} · Out {formatNumber(summary.output_tokens)}
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
          <div className="inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">
            <span>Cache Read / Write</span>
            <InfoTooltip tooltipKey="cache_read_volume" />
          </div>
          <div className="mt-1 text-lg font-semibold tabular-nums text-emerald-700">
            {formatNumber(summary.cache_read_tokens)}
          </div>
          <div className="text-[11px] text-slate-500">
            Write: {formatNumber(summary.cache_creation_tokens)}
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
          <div className="inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">
            <span>Tool Calls</span>
            <InfoTooltip tooltipKey="tool_calls_count" />
          </div>
          <div className="mt-1 text-lg font-semibold tabular-nums text-slate-900">
            {summary.tool_calls.toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">
            {data.top_tools.length} distinct tools used
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-xs">
          <div className="inline-flex items-center gap-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">
            <span>API Error Rate</span>
            <InfoTooltip tooltipKey="api_error_rate" />
          </div>
          <div
            className={`mt-1 text-lg font-semibold tabular-nums ${
              summary.total_requests + summary.errors > 0 && summary.error_rate_pct > 5
                ? "text-amber-600"
                : "text-slate-900"
            }`}
          >
            {summary.total_requests + summary.errors > 0 ? `${summary.error_rate_pct}%` : "—"}
          </div>
          <div className="text-[11px] tabular-nums text-slate-500">{summary.errors.toLocaleString()} errors in window</div>
        </div>
      </div>

      {/* Daily Spend & Requests + Daily Cache Hit Ratio */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Daily Known Spend and Requests"
          tooltipKey="user_daily_spend_requests"
          isEmpty={data.daily.length === 0}
          emptyMessage={`No daily activity recorded ${windowPhrase}.`}
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.daily.map((row) => ({ ...row, cost_usd: knownCost(row.cost_usd, row.cost_coverage) }))}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatChartDate(v)}
                />
                <YAxis
                  yAxisId="left"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={formatMoneyAxis}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(label)}
                  formatter={(val, name) => {
                    if (typeof val !== "number") return val;
                    return [name === "Spend" ? formatMoney(val) : val.toLocaleString(), name];
                  }}
                />
                <Area
                  yAxisId="left"
                  type="monotone"
                  dataKey="cost_usd"
                  name="Spend"
                  stroke={chartTheme.series.indigo}
                  fill={chartTheme.areaFill.indigo}
                  strokeWidth={2}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="requests"
                  name="Requests"
                  stroke={chartTheme.series.sky}
                  strokeWidth={2}
                  dot={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Daily Cache Hit Ratio (%)"
          tooltipKey="daily_cache_hit_ratio"
          isEmpty={data.daily.length === 0}
          emptyMessage={`No prompt cache telemetry ${windowPhrase}.`}
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatChartDate(v)}
                />
                <YAxis
                  domain={[0, 100]}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => `${v}%`}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(label)}
                  formatter={(val) => typeof val === "number" ? [`${val}%`, "Cache Hit Ratio"] : val}
                />
                <Line
                  type="monotone"
                  dataKey="cache_hit_ratio_pct"
                  name="Cache hit ratio"
                  stroke={chartTheme.series.emerald}
                  strokeWidth={2}
                  dot={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      {/* Weekly Activity Trend + Daily Token Mix */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Weekly Activity Trend (Sessions & Active Hours)"
          tooltipKey="user_weekly_activity"
          isEmpty={data.weekly.length === 0}
          emptyMessage="No weekly activity recorded yet."
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.weekly}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="week_start"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatChartDate(v)}
                />
                <YAxis
                  yAxisId="left"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => `${v}h`}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(label)}
                  cursor={{ fill: chartTheme.cursorFill }}
                />
                <Bar
                  yAxisId="left"
                  dataKey="sessions"
                  name="Sessions"
                  fill={chartTheme.series.indigo}
                  radius={[4, 4, 0, 0]}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="active_hours"
                  name="Active Hours"
                  stroke={chartTheme.series.emerald}
                  strokeWidth={2}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Daily Token Volume"
          tooltipKey="user_daily_token_volume"
          isEmpty={data.daily.length === 0}
          emptyMessage={`No token telemetry ${windowPhrase}.`}
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatChartDate(v)}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatNumber(v)}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(label)}
                  formatter={(val, name) => typeof val === "number" ? [formatNumber(val), name] : val}
                />
                <Area
                  type="monotone"
                  dataKey="cache_read_tokens"
                  name="Cache Read"
                  stackId="1"
                  stroke={chartTheme.series.emerald}
                  fill={chartTheme.areaFill.emerald}
                />
                <Area
                  type="monotone"
                  dataKey="cache_creation_tokens"
                  name="Cache Write"
                  stackId="1"
                  stroke={chartTheme.series.indigoSoft}
                  fill={chartTheme.areaFill.indigo}
                />
                <Area
                  type="monotone"
                  dataKey="input_tokens"
                  name="Input"
                  stackId="1"
                  stroke={chartTheme.series.amber}
                  fill={chartTheme.areaFill.amber}
                />
                <Area
                  type="monotone"
                  dataKey="output_tokens"
                  name="Output"
                  stackId="1"
                  stroke={chartTheme.series.sky}
                  fill={chartTheme.areaFill.sky}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      {/* Model Breakdown + Surfaces & Errors */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <InsightBars
          title="Spend by Model"
          tooltipKey="spend_by_model"
          className="lg:col-span-2"
          categoryWidth={156}
          minHeight={208}
          emptyMessage={
            data.by_model.length === 0
              ? `No model usage ${windowPhrase}.`
              : `No priced model requests ${windowPhrase}.`
          }
          rows={modelCostData.map((r) => ({ label: r.model, cost_usd: r.cost_usd }))}
          series={[{ key: "cost_usd", label: "Known spend", color: "indigoSoft" }]}
          formatAxis={formatMoneyAxis}
          formatValue={formatMoney}
        />

        <div className="space-y-6">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>Client Surfaces</span>
              <InfoTooltip tooltipKey="client_surfaces" />
            </h2>
            <div className="space-y-2.5">
              {data.surfaces.map((s) => (
                <div key={s.surface} className="flex items-center justify-between text-xs">
                  <span className="font-medium uppercase text-slate-700">{s.surface}</span>
                  <span className="tabular-nums text-slate-600">
                    {s.requests.toLocaleString()} reqs · {formatKnownCost(s.cost_usd, s.cost_coverage)}
                  </span>
                </div>
              ))}
              {data.surfaces.length === 0 && (
                <p className="text-xs text-slate-400">No surface data in this window.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="mb-3 inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>API Errors</span>
              <InfoTooltip tooltipKey="api_errors_by_category" />
            </h2>
            <div className="space-y-2">
              {data.errors.map((e) => (
                <div key={e.error_type} className="flex items-center justify-between text-xs">
                  <span className="font-mono text-slate-700">{e.error_type}</span>
                  <span className="rounded-full bg-rose-50 px-2 py-0.5 font-medium tabular-nums text-rose-700">
                    {e.count.toLocaleString()}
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

      {/* Tool Usage Table */}
      <DataTable
        title="Tool Usage & Accept Rates"
        titleTooltipKey="top_tool_calls"
        rows={data.top_tools}
        columns={toolColumns}
        rowKey={(t) => t.tool_name}
        defaultSortKey="calls"
        defaultSortDir="desc"
        searchPlaceholder="Search tools…"
        itemLabel="tools"
        emptyMessage={`No tool calls recorded ${windowPhrase}.`}
        subHeader={
          data.top_tools.length > 0 ? (() => {
            const totalAccepted = data.top_tools.reduce((acc, t) => acc + t.accepted, 0);
            const totalRejected = data.top_tools.reduce((acc, t) => acc + t.rejected, 0);
            const totalDecisions = totalAccepted + totalRejected;
            const acceptRatePct =
              totalDecisions > 0 ? Number(((totalAccepted / totalDecisions) * 100).toFixed(1)) : null;
            return (
              <div className="flex flex-wrap items-center gap-4 border-b border-slate-100 px-5 py-2 text-xs tabular-nums text-slate-600">
                <span>
                  <strong className="text-slate-900">{data.top_tools.length.toLocaleString()}</strong> distinct tools
                </span>
                <span>
                  <strong className="text-slate-900">{summary.tool_calls.toLocaleString()}</strong> total calls
                </span>
                {acceptRatePct !== null && (
                  <span>
                    Accept rate:{" "}
                    <strong className="text-slate-900">{acceptRatePct}%</strong>
                  </span>
                )}
              </div>
            );
          })() : undefined
        }
      />

      {canViewCaptures &&
        userCaptures &&
        (userCaptures.total_count > 0 ||
          hasAnyCaptures ||
          captureType !== "" ||
          debouncedCaptureSearch !== "") && (
          <CaptureFeedCard
            key={`captures:${captureScopeKey}`}
            title="Prompt & Capture Profile"
            titleTooltipKey="user_prompt_profile"
            icon={<Eye className="h-4 w-4 text-indigo-600" aria-hidden="true" />}
            captures={userCaptures.captures}
            totalCount={userCaptures.total_count}
            offset={userCaptures.offset ?? captureOffset}
            pageSize={capturePageSize}
            onOffsetChange={setCaptureOffset}
            onPageSizeChange={onCapturePageSizeChange}
            loading={capturesLoading}
            search={captureSearchInput}
            onSearchChange={setCaptureSearchInput}
            captureType={captureType}
            onCaptureTypeChange={(nextType) => {
              setCaptureType(nextType);
              setCaptureOffset(0);
            }}
            typeCounts={captureTypeCounts}
            subHeader={
              userCaptures.by_intent.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  {userCaptures.by_intent.map((intentRow) => (
                    <span
                      key={intentRow.intent}
                      className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-700"
                    >
                      <span>{intentRow.label}</span>
                      <span className="tabular-nums text-slate-500">
                        {intentRow.share_pct.toFixed(0)}%
                      </span>
                    </span>
                  ))}
                </div>
              ) : undefined
            }
            headerStats={
              userCaptures.summary.avg_prompt_chars > 0 ||
              Boolean(userCaptures.insights.metrics.dominant_intent) ||
              userCaptures.summary.duplicate_prompt_count > 0 ||
              (userCaptures.privacy_mode ?? privacyMode) === "privacy_first" ? (
                <div className="flex flex-wrap items-center gap-3 text-xs tabular-nums text-slate-600">
                  {(userCaptures.privacy_mode ?? privacyMode) === "privacy_first" && (
                    <span className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                      Metadata only · Archived captures
                    </span>
                  )}
                  {userCaptures.summary.avg_prompt_chars > 0 && (
                    <span>
                      Avg{" "}
                      <strong className="text-slate-900">
                        {userCaptures.summary.avg_prompt_chars.toLocaleString()}
                      </strong>{" "}
                      chars
                    </span>
                  )}
                  {userCaptures.insights.metrics.dominant_intent && (
                    <span>
                      Top intent:{" "}
                      <strong className="text-slate-900">
                        {userCaptures.insights.metrics.dominant_intent}
                      </strong>
                    </span>
                  )}
                  {userCaptures.summary.duplicate_prompt_count > 0 && (
                    <span>
                      Retry rate:{" "}
                      <strong className="text-slate-900">
                        {userCaptures.summary.duplicate_prompt_rate_pct.toFixed(1)}%
                      </strong>
                    </span>
                  )}
                </div>
              ) : undefined
            }
          />
        )}

      {/* Recent Activity Log (API Requests & Tool Calls) */}
      <UserActivityTable
        key={`activity:${userIdentifier}`}
        userIdentifier={userIdentifier}
        days={days}
        startDate={startDate}
        endDate={endDate}
        agent={agent}
      />
      {toolEventsDialog}
    </div>
  );
}
