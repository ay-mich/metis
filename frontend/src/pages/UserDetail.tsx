import { ReportExportLink } from "../components/ReportExportLink";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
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
  ChevronDown,
  ChevronRight,
  Clock,
  DollarSign,
  Eye,
  Gauge,
  Pencil,
  X,
  Zap,
} from "lucide-react";
import {
  api,
  formatActiveTimeSource,
  formatBytes,
  formatCacheSavings,
  formatCostCoverage,
  formatKnownCost,
  formatNumber,
  formatMoney,
  formatRelativeTime,
  knownCost,
  type ContentCapturesResponse,
  type PrivacyMode,
} from "../lib/api";
import { AnalyticsError } from "../components/AnalyticsError";
import { getAgentLabel } from "../lib/agents";
import { formatDate, formatDateTime, useAppSettings, useLocalization } from "../lib/localization";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { formatMoneyAxis } from "../lib/money";
import { useChartTheme } from "../lib/chartTheme";
import { ChartCard, InfoTooltip, KpiCard } from "../components/ui";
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
  onBack: () => void;
  onTeamsChanged?: () => void;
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
  onBack,
  onTeamsChanged,
}: Props) {
  const chartTheme = useChartTheme();
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const load = useCallback(
    () => api.userDetail(userIdentifier, days, agent, startDate, endDate, appSettings.default_dormant_days),
    [userIdentifier, days, agent, startDate, endDate, appSettings.default_dormant_days]
  );
  const { data, failed, retry } = useAnalyticsData(load);

  const [editing, setEditing] = useState(false);
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editTeamName, setEditTeamName] = useState("");
  const [editSeatCost, setEditSeatCost] = useState("0");
  const [editLicensed, setEditLicensed] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);
  const saveNoticeTimerRef = useRef<number | null>(null);
  const [userCaptures, setUserCaptures] = useState<ContentCapturesResponse | null>(null);
  const [expandedCaptureIds, setExpandedCaptureIds] = useState<Set<number>>(() => new Set());

  const showPromptProfile = privacyMode === "full_capture" && canViewCaptures;
  useEffect(() => {
    if (!showPromptProfile) {
      setUserCaptures(null);
      return;
    }
    let cancelled = false;
    api
      .contentCaptures({
        days,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        provider: agent || undefined,
        user_identifier: userIdentifier,
        limit: 15,
      })
      .then((res) => {
        if (!cancelled) setUserCaptures(res);
      })
      .catch(() => {
        if (!cancelled) setUserCaptures(null);
      });
    return () => {
      cancelled = true;
    };
  }, [showPromptProfile, days, startDate, endDate, agent, userIdentifier]);

  const formId = useId();
  const teamListId = `${formId}-teams`;
  const displayNameId = `${formId}-display-name`;
  const teamInputId = `${formId}-team`;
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
      document.title = `${data.profile.display_name} | Metis`;
    }
  }, [data?.profile]);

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

    const trimmedCost = editSeatCost.trim();
    const parsedCost = Number(trimmedCost);
    if (trimmedCost === "" || !Number.isFinite(parsedCost) || parsedCost < 0) {
      setSaveError("Monthly seat cost must be a valid non-negative number.");
      return;
    }

    setSaving(true);
    try {
      await api.updateUserProfile(userIdentifier, {
        display_name: editDisplayName.trim() || null,
        team_name: editTeamName.trim() || "Unassigned",
        monthly_seat_cost: parsedCost,
        is_licensed: editLicensed,
      });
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
              <span className="inline-flex items-center rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-700">
                Licensed · {formatMoney(profile.monthly_seat_cost)}/mo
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
          <ReportExportLink />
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
                <label htmlFor={costInputId} className="text-xs font-medium text-slate-700">
                  Monthly Seat Cost (USD)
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
          value={`${summary.cache_hit_ratio_pct}%`}
          subtext={
            cacheHitDelta !== null
              ? `${cacheHitDelta >= 0 ? "+" : ""}${cacheHitDelta}pp vs prior ${windowDays}d · ${cacheSavingsSubtext}`
              : cacheSavingsSubtext
          }
          accent={summary.cache_hit_ratio_pct >= appSettings.cache_hit_target_pct ? "emerald" : "amber"}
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
              summary.error_rate_pct > 5 ? "text-amber-600" : "text-slate-900"
            }`}
          >
            {summary.error_rate_pct}%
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
                  formatter={(val: number, name: string) =>
                    name === "Spend" ? [formatMoney(val), name] : [val.toLocaleString(), name]
                  }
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
                  formatter={(val: number) => [`${val}%`, "Cache Hit Ratio"]}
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
                  formatter={(val: number, name: string) => [formatNumber(val), name]}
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
        <ChartCard
          title="Spend by Model"
          tooltipKey="spend_by_model"
          className="lg:col-span-2"
          isEmpty={modelCostData.length === 0}
          emptyMessage={
            data.by_model.length === 0
              ? `No model usage ${windowPhrase}.`
              : `No priced model requests ${windowPhrase}.`
          }
        >
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={modelCostData} layout="vertical" margin={{ left: 12 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  type="number"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={formatMoneyAxis}
                />
                <YAxis
                  type="category"
                  dataKey="model"
                  width={130}
                  tick={{ fontSize: 10, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v: string) => v.replace("claude-", "").slice(0, 20)}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  cursor={{ fill: chartTheme.cursorFill }}
                  formatter={(val: number) => [formatMoney(val), "Spend"]}
                />
                <Bar dataKey="cost_usd" name="Known spend" fill={chartTheme.series.indigoSoft} radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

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
      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex items-center border-b border-slate-200 px-5 py-3.5">
          <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span>Tool Usage &amp; Accept Rates</span>
            <InfoTooltip tooltipKey="top_tool_calls" />
          </h2>
        </div>
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Tool usage breakdown">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                <th scope="col" className="px-5 py-2.5 font-medium">
                  Tool
                </th>
                <th scope="col" className="px-4 py-2.5 text-right font-medium">
                  <span className="inline-flex items-center gap-1">
                    Calls <InfoTooltip tooltipKey="tool_calls_count" />
                  </span>
                </th>
                <th scope="col" className="px-4 py-2.5 text-right font-medium">
                  <span className="inline-flex items-center gap-1">
                    Accepted <InfoTooltip tooltipKey="tool_accepted" />
                  </span>
                </th>
                <th scope="col" className="px-4 py-2.5 text-right font-medium">
                  <span className="inline-flex items-center gap-1">
                    Rejected <InfoTooltip tooltipKey="tool_rejected" />
                  </span>
                </th>
                <th scope="col" className="px-4 py-2.5 text-right font-medium">
                  <span className="inline-flex items-center gap-1">
                    Accept Rate <InfoTooltip tooltipKey="tool_accept_rate" />
                  </span>
                </th>
                <th scope="col" className="px-5 py-2.5 text-right font-medium">
                  <span className="inline-flex items-center gap-1">
                    Avg Duration <InfoTooltip tooltipKey="tool_avg_duration" />
                  </span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.top_tools.map((t) => (
                <tr key={t.tool_name} className="hover:bg-slate-50/70">
                  <td className="px-5 py-2.5 font-mono font-medium text-slate-900">
                    {t.tool_name}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums">
                    {t.calls.toLocaleString()}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-emerald-700">
                    {t.accepted.toLocaleString()}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-amber-700">
                    {t.rejected.toLocaleString()}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums">
                    {t.accept_rate_pct !== null ? `${t.accept_rate_pct}%` : "—"}
                  </td>
                  <td className="px-5 py-2.5 text-right tabular-nums text-slate-600">
                    {t.avg_duration_ms.toLocaleString()} ms
                  </td>
                </tr>
              ))}
              {data.top_tools.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-5 py-6 text-center text-slate-400">
                    No tool calls recorded {windowPhrase}.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {showPromptProfile && userCaptures && userCaptures.total_count > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
            <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <Eye className="h-4 w-4 text-indigo-600" aria-hidden="true" />
              <span>Prompt &amp; Capture Profile</span>
              <InfoTooltip tooltipKey="user_prompt_profile" />
            </h2>
            <div className="flex flex-wrap items-center gap-3 text-xs tabular-nums text-slate-600">
              <span>
                <strong className="text-slate-900">{userCaptures.total_count.toLocaleString()}</strong> payloads
              </span>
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
          </div>

          {userCaptures.by_intent.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-100 px-5 py-2.5">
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
          )}

          <ul className="divide-y divide-slate-100">
            {userCaptures.captures.map((cap) => {
              const expanded = expandedCaptureIds.has(cap.id);
              const preview = cap.prompt_text ?? cap.response_text ?? cap.tool_arguments ?? "";
              return (
                <li key={cap.id} className="px-5 py-3">
                  <div className="flex items-start justify-between gap-3">
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedCaptureIds((prev) => {
                          const next = new Set(prev);
                          if (next.has(cap.id)) next.delete(cap.id);
                          else next.add(cap.id);
                          return next;
                        })
                      }
                      aria-expanded={expanded}
                      className="flex min-w-0 flex-1 items-start gap-2 text-left"
                    >
                      {expanded ? (
                        <ChevronDown className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
                      )}
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
                            {cap.capture_type.replace("_", " ")}
                          </span>
                          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                            {cap.intent_label}
                          </span>
                          <span className="font-medium text-slate-900">
                            {getAgentLabel(cap.agent_type)}
                          </span>
                          <span className="font-mono text-[11px] text-slate-500">{cap.model}</span>
                        </div>
                        {!expanded && preview && (
                          <p className="truncate text-xs text-slate-600">{preview}</p>
                        )}
                      </div>
                    </button>
                    <div className="flex shrink-0 items-center gap-2.5 text-xs tabular-nums text-slate-500">
                      <span>{formatBytes(cap.content_bytes)}</span>
                      <span title={formatDateTime(cap.occurred_at, appSettings)}>
                        {formatRelativeTime(cap.occurred_at)}
                      </span>
                    </div>
                  </div>
                  {expanded && (
                    <div className="mt-2.5 space-y-2 pl-6">
                      {[
                        { label: "Prompt", key: "prompt", text: cap.prompt_text },
                        { label: "Assistant Response", key: "response", text: cap.response_text },
                        { label: "Tool Arguments", key: "tool", text: cap.tool_arguments },
                      ]
                        .filter((block) => Boolean(block.text))
                        .map((block) => (
                          <div key={block.key} className="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
                            <div className="mb-1 text-[11px] font-semibold text-slate-700">{block.label}</div>
                            <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words rounded bg-slate-900 p-2.5 font-mono text-[11px] text-slate-100">
                              {block.text}
                            </pre>
                          </div>
                        ))}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {/* Recent Activity Log (API Requests & Tool Calls) */}
      <UserActivityTable
        key={userIdentifier}
        userIdentifier={userIdentifier}
        days={days}
        startDate={startDate}
        endDate={endDate}
        agent={agent}
      />
    </div>
  );
}
