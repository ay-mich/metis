import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Code2,
  DollarSign,
  Eye,
  FileText,
  RefreshCw,
  Repeat,
  ShieldCheck,
  SlidersHorizontal,
} from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { DeveloperLink } from "../components/DeveloperLink";
import { InsightBars } from "../components/InsightBars";
import {
  Button,
  CaptureFeedCard,
  ChartLegend,
  DataTable,
  InsightsPanel,
  KpiCard,
  PageHeading,
  type Column,
} from "../components/ui";
import { ChartCard } from "../components/ui/ChartCard";
import type { CaptureTypeFilter } from "../components/CaptureFeedCard";
import { getAgentLabel } from "../lib/agents";
import {
  api,
  formatBytes,
  formatMoney,
  formatNumber,
  type ContentCaptureSessionRow,
  type ContentCapturesResponse,
  type ContentCaptureUserRow,
} from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { useLocalization } from "../lib/localization";
import { useServerPagination } from "../lib/useServerPagination";

interface ContentCapturesPageProps {
  days: number;
  startDate?: string;
  endDate?: string;
  provider?: string;
  team?: string;
  onOpenWorkspaceSettings: () => void;
  onSelectUser: (userIdentifier: string) => void;
  getUserHref: (userIdentifier: string) => string;
}

function sessionKey(session: ContentCaptureSessionRow): string {
  return JSON.stringify([session.session_id, session.user_identifier, session.agent_type]);
}

function shortSessionId(sessionId: string): string {
  if (sessionId.length <= 14) return sessionId;
  return `${sessionId.slice(0, 8)}…${sessionId.slice(-4)}`;
}

export function ContentCapturesPage({
  days,
  startDate,
  endDate,
  provider,
  team,
  onOpenWorkspaceSettings,
  onSelectUser,
  getUserHref,
}: ContentCapturesPageProps) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const [captureType, setCaptureType] = useState<CaptureTypeFilter>("");
  const reportScope = JSON.stringify([days, startDate, endDate, provider, team]);
  const [sessionSelection, setSessionSelection] = useState<{
    scope: string;
    row: ContentCaptureSessionRow;
  } | null>(null);
  const selectedSession = sessionSelection?.scope === reportScope ? sessionSelection.row : null;
  const selectedSessionKey = selectedSession ? sessionKey(selectedSession) : "";
  const toggleSession = useCallback((row: ContentCaptureSessionRow) => {
    setSessionSelection((previous) => previous?.scope === reportScope && sessionKey(previous.row) === sessionKey(row)
      ? null
      : { scope: reportScope, row });
  }, [reportScope]);
  const [data, setData] = useState<ContentCapturesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  const {
    pageSize,
    offset,
    searchInput,
    debouncedSearch,
    setOffset,
    setSearchInput,
    onPageSizeChange,
  } = useServerPagination({
    scopeKey: `${days}|${startDate ?? ""}|${endDate ?? ""}|${provider ?? ""}|${team ?? ""}|${captureType}|${selectedSessionKey}`,
    total: data?.total_count,
  });

  const load = useCallback(() => {
    const controller = new AbortController();
    setLoading(true);
    setFailed(false);
    api
      .contentCaptures({
        days,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        provider: selectedSession?.agent_type || provider || undefined,
        team: team || undefined,
        capture_type: captureType || undefined,
        search: debouncedSearch || undefined,
        user_identifier: selectedSession?.user_identifier,
        session_id: selectedSession?.session_id,
        limit: pageSize,
        offset,
      }, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setData(res);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [days, startDate, endDate, provider, team, captureType, debouncedSearch, selectedSession, pageSize, offset]);

  useEffect(() => load(), [load]);

  const typeCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const row of data?.by_type ?? []) {
      counts[row.capture_type] = row.captures;
    }
    return counts;
  }, [data]);

  const sessionColumns = useMemo<Column<ContentCaptureSessionRow>[]>(
    () => [
      {
        key: "session_id",
        label: "Session",
        tooltipKey: "captures_session_id",
        sortValue: (r) => r.session_id,
        render: (r) => {
          const isSelected = selectedSessionKey === sessionKey(r);
          return (
            <div className="min-w-0">
              <button
                type="button"
                aria-pressed={isSelected}
                aria-label={`${isSelected ? "Clear filter for" : "Filter captures by"} session ${r.session_id}`}
                onClick={(e) => {
                  e.stopPropagation();
                  toggleSession(r);
                }}
                className="rounded font-mono text-[11px] font-medium text-indigo-700 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                title={r.session_id}
              >
                {shortSessionId(r.session_id)}
              </button>
              <div className="text-[11px] text-slate-500">
                {getAgentLabel(r.agent_type)} · {r.model}
              </div>
            </div>
          );
        },
      },
      {
        key: "developer",
        label: "Developer",
        tooltipKey: "developer_profile_link",
        sortValue: (r) => r.display_name || r.user_identifier,
        render: (r) => (
          <div onClick={(e) => e.stopPropagation()}>
            <DeveloperLink
              developer={{ user_identifier: r.user_identifier, display_name: r.display_name }}
              onSelectUser={onSelectUser}
              getUserHref={getUserHref}
            />
          </div>
        ),
      },
      {
        key: "captures",
        label: "Captures",
        tooltipKey: "captures_row_count",
        align: "right",
        sortValue: (r) => r.captures,
        render: (r) => <span className="tabular-nums">{r.captures.toLocaleString()}</span>,
      },
      {
        key: "tokens",
        label: "Session Tokens",
        tooltipKey: "captures_session_tokens",
        align: "right",
        sortValue: (r) => r.total_tokens,
        render: (r) => (
          <span className="tabular-nums text-slate-700">
            {r.total_tokens > 0 ? formatNumber(r.total_tokens) : "—"}
          </span>
        ),
      },
      {
        key: "cost",
        label: "Session Spend",
        tooltipKey: "captures_session_cost",
        align: "right",
        sortValue: (r) => r.cost_usd,
        render: (r) => (
          <span className="font-medium tabular-nums text-slate-900">
            {r.cost_usd > 0 ? formatMoney(r.cost_usd) : "—"}
          </span>
        ),
      },
    ],
    [getUserHref, onSelectUser, selectedSessionKey, toggleSession]
  );

  const userColumns = useMemo<Column<ContentCaptureUserRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
        tooltipKey: "developer_profile_link",
        sortValue: (r) => r.display_name || r.user_identifier,
        render: (r) => (
          <DeveloperLink
            developer={{ user_identifier: r.user_identifier, display_name: r.display_name }}
            onSelectUser={onSelectUser}
            getUserHref={getUserHref}
          />
        ),
      },
      {
        key: "team",
        label: "Team",
        tooltipKey: "captures_user_team",
        sortValue: (r) => r.team_name,
        render: (r) => <span className="text-slate-600">{r.team_name}</span>,
      },
      {
        key: "captures",
        label: "Captures",
        tooltipKey: "captures_row_count",
        align: "right",
        sortValue: (r) => r.captures,
        render: (r) => <span className="tabular-nums font-medium">{r.captures.toLocaleString()}</span>,
      },
      {
        key: "avg_prompt_chars",
        label: "Avg Prompt",
        tooltipKey: "captures_avg_prompt_chars",
        align: "right",
        sortValue: (r) => r.avg_prompt_chars,
        render: (r) => (
          <span className="tabular-nums text-slate-700">
            {r.avg_prompt_chars > 0 ? `${r.avg_prompt_chars.toLocaleString()} ch` : "—"}
          </span>
        ),
      },
      {
        key: "cost",
        label: "Session Spend",
        tooltipKey: "captures_correlated_spend",
        align: "right",
        sortValue: (r) => r.cost_usd,
        render: (r) => (
          <span className="tabular-nums text-slate-900">
            {r.cost_usd > 0 ? formatMoney(r.cost_usd) : "—"}
          </span>
        ),
      },
    ],
    [getUserHref, onSelectUser]
  );

  if (loading && !data) {
    return (
      <p role="status" className="text-sm text-slate-500">
        Loading captured prompts and responses…
      </p>
    );
  }

  if (failed && !data) {
    return (
      <AnalyticsError retry={load}>
        Could not load captured prompt and response payloads.
      </AnalyticsError>
    );
  }

  if (!data) return null;

  const hasActiveNarrowing = Boolean(captureType || debouncedSearch || selectedSession);
  if (data.privacy_mode === "privacy_first" && data.total_count === 0 && !hasActiveNarrowing) {
    return (
      <div className="space-y-6">
        <PageHeading
          title="Prompt & Content Captures"
          description="Inspect opt-in prompts, intent workflows, session cost correlations, and tool arguments routed through metis.content.captures."
        />
        <div className="rounded-xl border border-emerald-200 bg-white p-6 shadow-xs">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-emerald-50 text-emerald-700">
              <ShieldCheck className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="space-y-2">
              <h2 className="text-sm font-semibold text-slate-900">
                Privacy-First mode is active
              </h2>
              <p className="max-w-2xl text-xs leading-relaxed text-slate-600">
                This workspace strips prompts, assistant responses, code snippets, and tool arguments
                in memory at the HTTP edge before anything touches Redpanda or PostgreSQL. Switch to{" "}
                <strong>Full Content Capture</strong> in Workspace Settings to start collecting
                content payloads and prompt intelligence.
              </p>
              <div className="pt-1">
                <Button variant="primary" onClick={onOpenWorkspaceSettings}>
                  <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                  Open Workspace Privacy Settings
                </Button>
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const isFullCapture = data.privacy_mode === "full_capture";
  const summary = data.summary;
  const hasLengthBuckets = data.by_length_bucket.some((b) => b.captures > 0);
  const hasCorrelatedSpend = summary.correlated_cost_usd > 0 || summary.correlated_tokens > 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <PageHeading
          title="Prompt & Content Captures"
          description="Analyze opt-in prompts, intent workflows, session cost correlations, and raw payloads routed through metis.content.captures."
        />
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset ${
              isFullCapture
                ? "bg-indigo-50 text-indigo-700 ring-indigo-200"
                : "bg-emerald-50 text-emerald-700 ring-emerald-200"
            }`}
          >
            {isFullCapture ? (
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {isFullCapture ? "Full Content Capture" : "Privacy-First (archived captures)"}
          </span>
          <Button onClick={load} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
            Refresh
          </Button>
          <Button onClick={onOpenWorkspaceSettings}>
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            Privacy Settings
          </Button>
        </div>
      </div>

      {data.insights.highlights.length > 0 && (
        <InsightsPanel
          storageKey="captures"
          title="Prompt Intelligence — Automated Insights"
          headline={data.insights.headline}
          highlights={data.insights.highlights}
        />
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        <KpiCard
          label="Captured Payloads"
          value={formatNumber(data.total_count)}
          subtext={`${summary.unique_sessions.toLocaleString()} sessions · ${summary.unique_users.toLocaleString()} devs`}
          tooltipKey="captures_total"
          icon={<FileText className="h-4 w-4" />}
        />
        <KpiCard
          label="Avg Prompt Length"
          value={summary.prompt_count > 0 ? `${summary.avg_prompt_chars.toLocaleString()} ch` : "—"}
          subtext={
            summary.prompt_count > 0
              ? `Median ${summary.median_prompt_chars.toLocaleString()} · P95 ${summary.p95_prompt_chars.toLocaleString()} ch`
              : "No prompt text in window"
          }
          tooltipKey="captures_avg_prompt_chars"
          icon={<Code2 className="h-4 w-4" />}
        />
        <KpiCard
          label="Repeat / Retry Rate"
          value={summary.prompt_count > 0 ? `${summary.duplicate_prompt_rate_pct.toFixed(1)}%` : "—"}
          subtext={`${summary.duplicate_prompt_count.toLocaleString()} repeated prompts`}
          tooltipKey="captures_retry_rate"
          accent={summary.duplicate_prompt_rate_pct >= 12 ? "amber" : undefined}
          icon={<Repeat className="h-4 w-4" />}
        />
        {hasCorrelatedSpend ? (
          <KpiCard
            label="Correlated Session Spend"
            value={summary.correlated_cost_usd > 0 ? formatMoney(summary.correlated_cost_usd) : formatNumber(summary.correlated_tokens)}
            subtext={
              summary.correlated_cost_usd > 0
                ? `${formatNumber(summary.correlated_tokens)} tokens · ${summary.correlated_requests.toLocaleString()} reqs`
                : `${summary.correlated_requests.toLocaleString()} correlated API requests`
            }
            tooltipKey="captures_correlated_spend"
            accent="indigo"
            icon={<DollarSign className="h-4 w-4" />}
          />
        ) : (
          <KpiCard
            label="Code & Trace Context"
            value={summary.prompt_count > 0 ? `${summary.prompts_with_code_pct.toFixed(1)}%` : "—"}
            subtext={`${summary.prompts_with_code_count.toLocaleString()} prompts with code`}
            tooltipKey="captures_code_context"
            accent="indigo"
            icon={<Code2 className="h-4 w-4" />}
          />
        )}
        <KpiCard
          label="Content Retention"
          value={`${data.content_retention_days} days`}
          subtext={`${formatBytes(summary.total_bytes)} stored in window`}
          tooltipKey="captures_retention"
          icon={<ShieldCheck className="h-4 w-4" />}
        />
      </div>

      {/* Charts Row */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Daily Captures & Avg Prompt Length"
          tooltipKey="captures_daily_chart"
          subtitle="Payload volume vs. mean prompt size (characters) per day."
          isEmpty={data.daily.length === 0}
          emptyMessage="No daily capture activity in the selected window."
          headerRight={
            <ChartLegend
              items={[
                { label: "Captures (left)", color: chartTheme.series.indigoSoft, marker: "bar" },
                { label: "Avg prompt chars (right)", color: chartTheme.series.emerald, marker: "line" },
              ]}
            />
          }
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatChartDate(v)}
                />
                <YAxis
                  yAxisId="left"
                  allowDecimals={false}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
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
                />
                <Bar
                  yAxisId="left"
                  dataKey="captures"
                  name="Captured payloads"
                  fill={chartTheme.series.indigoSoft}
                  radius={[4, 4, 0, 0]}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="avg_prompt_chars"
                  name="Avg prompt chars"
                  stroke={chartTheme.series.emerald}
                  strokeWidth={2}
                  dot={{ r: 3 }}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <InsightBars
          title="Prompt Intent Breakdown"
          tooltipKey="captures_intent_chart"
          subtitle="Workflow distribution inferred from prompt content."
          categoryWidth={156}
          minHeight={240}
          allowDecimals={false}
          emptyMessage="No prompt text available to classify developer intent."
          rows={data.by_intent.map((r) => ({ label: r.label, captures: r.captures }))}
          series={[{ key: "captures", label: "Prompts", color: "indigo" }]}
        />
      </div>

      {hasLengthBuckets && (
        <ChartCard
          title="Prompt Size vs. Correlated Session Tokens"
          tooltipKey="captures_length_efficiency_chart"
          subtitle="Compares prompt volume and average correlated session tokens across prompt character-length buckets."
          headerRight={
            <ChartLegend
              items={[
                { label: "Prompts (left)", color: chartTheme.series.slate, marker: "bar" },
                { label: "Avg session tokens (right)", color: chartTheme.series.amber, marker: "line" },
              ]}
            />
          }
        >
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={data.by_length_bucket}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="label"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <YAxis
                  yAxisId="left"
                  allowDecimals={false}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(v) => formatNumber(Number(v))}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  formatter={(val, name) => {
                    if (typeof val !== "number") return val;
                    return typeof name === "string" && name.includes("tokens")
                      ? [formatNumber(val), name]
                      : [val.toLocaleString(), name];
                  }}
                />
                <Bar
                  yAxisId="left"
                  dataKey="captures"
                  name="Prompts"
                  fill={chartTheme.series.slate}
                  radius={[4, 4, 0, 0]}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="avg_session_tokens"
                  name="Avg session tokens"
                  stroke={chartTheme.series.amber}
                  strokeWidth={2}
                  dot={{ r: 3 }}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      )}

      {/* Breakdown Tables */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <DataTable
          title="Top Correlated Sessions"
          titleTooltipKey="captures_top_sessions"
          rows={data.top_sessions}
          columns={sessionColumns}
          rowKey={sessionKey}
          defaultSortKey="cost"
          defaultSortDir="desc"
          searchPlaceholder="Filter sessions…"
          emptyMessage="No session-linked captures in this window."
          onRowClick={toggleSession}
        />
        <DataTable
          title="Top Prompting Developers"
          titleTooltipKey="captures_top_users"
          rows={data.top_users}
          columns={userColumns}
          rowKey={(r) => r.user_identifier}
          defaultSortKey="captures"
          defaultSortDir="desc"
          searchPlaceholder="Filter developers…"
          emptyMessage="No developer capture summaries in this window."
        />
      </div>

      {/* Payload Inspector */}
      <CaptureFeedCard
        title="Captured Payloads"
        titleTooltipKey="content_captures_table"
        captures={data.captures}
        totalCount={data.total_count}
        offset={data.offset ?? offset}
        pageSize={pageSize}
        onOffsetChange={setOffset}
        onPageSizeChange={onPageSizeChange}
        loading={loading}
        search={searchInput}
        onSearchChange={setSearchInput}
        captureType={captureType}
        onCaptureTypeChange={setCaptureType}
        typeCounts={typeCounts}
        selectedSessionId={selectedSession?.session_id}
        onClearSession={() => setSessionSelection(null)}
        showUserLink={true}
        onSelectUser={onSelectUser}
        getUserHref={getUserHref}
      />
    </div>
  );
}
