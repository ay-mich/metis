import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Code2,
  Copy,
  DollarSign,
  Eye,
  FileText,
  RefreshCw,
  Repeat,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { DeveloperLink } from "../components/DeveloperLink";
import {
  Button,
  ChartCard,
  ChartLegend,
  DataTable,
  InfoTooltip,
  InsightsPanel,
  KpiCard,
  PageHeading,
  type Column,
} from "../components/ui";
import { getAgentLabel } from "../lib/agents";
import {
  api,
  formatBytes,
  formatMoney,
  formatNumber,
  formatRelativeTime,
  type ContentCaptureRow,
  type ContentCaptureSessionRow,
  type ContentCapturesResponse,
  type ContentCaptureUserRow,
} from "../lib/api";
import { useChartTheme } from "../lib/chartTheme";
import { formatDateTime, useAppSettings, useLocalization } from "../lib/localization";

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

type CaptureTypeFilter = "" | ContentCaptureRow["capture_type"];

const CAPTURE_TYPE_FILTERS: Array<{ id: CaptureTypeFilter; label: string }> = [
  { id: "", label: "All" },
  { id: "prompt", label: "Prompt" },
  { id: "response", label: "Response" },
  { id: "exchange", label: "Exchange" },
  { id: "tool_call", label: "Tool Call" },
];

const CAPTURE_TYPE_STYLES: Record<ContentCaptureRow["capture_type"], string> = {
  prompt: "bg-indigo-50 text-indigo-700",
  response: "bg-emerald-50 text-emerald-700",
  exchange: "bg-violet-50 text-violet-700",
  tool_call: "bg-amber-50 text-amber-800",
};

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
  const appSettings = useAppSettings();
  const { formatChartDate } = useLocalization();
  const [captureType, setCaptureType] = useState<CaptureTypeFilter>("");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<ContentCapturesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const pageSize = 100;
  const filterKey = `${days}|${startDate ?? ""}|${endDate ?? ""}|${provider}|${team}|${captureType}|${debouncedSearch}|${selectedSessionId ?? ""}`;
  const [prevFilterKey, setPrevFilterKey] = useState(filterKey);
  if (filterKey !== prevFilterKey) {
    setPrevFilterKey(filterKey);
    setOffset(0);
  }

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const load = useCallback(() => {
    let cancelled = false;
    setLoading(true);
    setFailed(false);
    api
      .contentCaptures({
        days,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        provider: provider || undefined,
        team: team || undefined,
        capture_type: captureType || undefined,
        search: debouncedSearch || undefined,
        session_id: selectedSessionId || undefined,
        limit: pageSize,
        offset,
      })
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [days, startDate, endDate, provider, team, captureType, debouncedSearch, selectedSessionId, offset]);

  useEffect(() => load(), [load]);

  const typeCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const row of data?.by_type ?? []) {
      counts[row.capture_type] = row.captures;
    }
    return counts;
  }, [data]);

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const copyPayload = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(key);
      window.setTimeout(() => setCopiedId((cur) => (cur === key ? null : cur)), 1500);
    } catch {
      setCopiedId(null);
    }
  };

  const sessionColumns = useMemo<Column<ContentCaptureSessionRow>[]>(
    () => [
      {
        key: "session_id",
        label: "Session",
        sortValue: (r) => r.session_id,
        render: (r) => (
          <div className="min-w-0">
            <span
              className="font-mono text-[11px] font-medium text-indigo-700"
              title={r.session_id}
            >
              {shortSessionId(r.session_id)}
            </span>
            <div className="text-[11px] text-slate-500">
              {getAgentLabel(r.agent_type)} · {r.model}
            </div>
          </div>
        ),
      },
      {
        key: "developer",
        label: "Developer",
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
    [getUserHref, onSelectUser]
  );

  const userColumns = useMemo<Column<ContentCaptureUserRow>[]>(
    () => [
      {
        key: "developer",
        label: "Developer",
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
        sortValue: (r) => r.team_name,
        render: (r) => <span className="text-slate-600">{r.team_name}</span>,
      },
      {
        key: "captures",
        label: "Captures",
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

  const hasActiveNarrowing = Boolean(captureType || debouncedSearch || selectedSessionId);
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

        <ChartCard
          title="Prompt Intent Breakdown"
          tooltipKey="captures_intent_chart"
          subtitle="Workflow distribution inferred from prompt content."
          isEmpty={data.by_intent.length === 0}
          emptyMessage="No prompt text available to classify developer intent."
        >
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.by_intent} layout="vertical" margin={{ left: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  type="number"
                  allowDecimals={false}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <YAxis
                  type="category"
                  dataKey="label"
                  width={150}
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  cursor={{ fill: chartTheme.cursorFill }}
                  formatter={(val: unknown) => [Number(val).toLocaleString(), "Prompts"]}
                />
                <Bar
                  dataKey="captures"
                  name="Prompts"
                  fill={chartTheme.series.indigo}
                  radius={[0, 4, 4, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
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
                  formatter={(val: unknown, name: string) =>
                    name.includes("tokens")
                      ? [formatNumber(Number(val)), name]
                      : [Number(val).toLocaleString(), name]
                  }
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
          rowKey={(r) => r.session_id}
          defaultSortKey="cost"
          defaultSortDir="desc"
          searchPlaceholder="Filter sessions…"
          emptyMessage="No session-linked captures in this window."
          onRowClick={(r) =>
            setSelectedSessionId((cur) => (cur === r.session_id ? null : r.session_id))
          }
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
      <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>Captured Payloads</span>
              <InfoTooltip tooltipKey="content_captures_table" />
            </div>
            {selectedSessionId && (
              <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-700 ring-1 ring-inset ring-indigo-200">
                Session: <span className="font-mono">{shortSessionId(selectedSessionId)}</span>
                <button
                  type="button"
                  onClick={() => setSelectedSessionId(null)}
                  aria-label="Clear session filter"
                  className="ml-0.5 rounded-full p-0.5 hover:bg-indigo-100"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex items-center">
              <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
              <input
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search prompts, responses, models…"
                aria-label="Search captured payloads"
                className="w-56 rounded-lg border border-slate-300 bg-white py-1 pl-8 pr-3 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none sm:w-64"
              />
            </div>
            <InfoTooltip tooltipKey="captures_search" />
            <div className="flex flex-wrap items-center gap-1.5">
              <InfoTooltip tooltipKey="captures_filter_type" />
              {CAPTURE_TYPE_FILTERS.map((opt) => {
                const active = captureType === opt.id;
                const count = opt.id ? (typeCounts[opt.id] ?? 0) : undefined;
                return (
                  <button
                    key={opt.id || "all"}
                    type="button"
                    onClick={() => setCaptureType(opt.id)}
                    className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                      active
                        ? "bg-slate-900 text-white"
                        : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                    }`}
                  >
                    {opt.label}
                    {count !== undefined && count > 0 ? ` (${count})` : ""}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {data.captures.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            No captured prompts, responses, or tool calls match the current filters.
          </div>
        ) : (
          <ul className="divide-y divide-slate-100">
            {data.captures.map((row) => {
              const expanded = expandedIds.has(row.id);
              const previewText =
                row.prompt_text ?? row.response_text ?? row.tool_arguments ?? "";
              return (
                <li key={row.id} className="px-5 py-3.5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="flex min-w-0 flex-1 items-start gap-2">
                      <button
                        type="button"
                        onClick={() => toggleExpand(row.id)}
                        aria-expanded={expanded}
                        aria-label={expanded ? "Collapse captured payload" : "Expand captured payload"}
                        className="mt-0.5 shrink-0 text-slate-400 hover:text-slate-600"
                      >
                        {expanded ? (
                          <ChevronDown className="h-4 w-4" aria-hidden="true" />
                        ) : (
                          <ChevronRight className="h-4 w-4" aria-hidden="true" />
                        )}
                      </button>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ${
                              CAPTURE_TYPE_STYLES[row.capture_type]
                            }`}
                          >
                            {row.capture_type.replace("_", " ")}
                          </span>
                          <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                            {row.intent_label}
                          </span>
                          {row.has_code_context && (
                            <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700">
                              <Code2 className="h-3 w-3" aria-hidden="true" />
                              Code context
                            </span>
                          )}
                          <span className="font-medium text-slate-900">
                            {getAgentLabel(row.agent_type)}
                          </span>
                          <span className="font-mono text-[11px] text-slate-500">{row.model}</span>
                          {row.tool_name && (
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                              {row.tool_name}
                            </span>
                          )}
                          <DeveloperLink
                            developer={{
                              user_identifier: row.user_identifier,
                              display_name: row.display_name,
                            }}
                            onSelectUser={onSelectUser}
                            getUserHref={getUserHref}
                          />
                          <span className="text-slate-500">· {row.team_name}</span>
                        </div>
                        {!expanded && previewText && (
                          <button
                            type="button"
                            onClick={() => toggleExpand(row.id)}
                            className="block w-full truncate text-left text-xs text-slate-600 hover:text-slate-900"
                          >
                            {previewText}
                          </button>
                        )}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-3 text-xs tabular-nums text-slate-500">
                      {row.session_cost_usd > 0 && (
                        <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700">
                          {formatMoney(row.session_cost_usd)} session
                        </span>
                      )}
                      {row.session_tokens > 0 && row.session_cost_usd === 0 && (
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                          {formatNumber(row.session_tokens)} tok
                        </span>
                      )}
                      <span>{formatBytes(row.content_bytes)}</span>
                      <span title={formatDateTime(row.occurred_at, appSettings)}>
                        {formatRelativeTime(row.occurred_at)}
                      </span>
                    </div>
                  </div>

                  {expanded && (
                    <div className="mt-3 space-y-3 pl-6">
                      {[
                        { label: "Prompt", key: `p-${row.id}`, text: row.prompt_text },
                        { label: "Assistant Response", key: `r-${row.id}`, text: row.response_text },
                        { label: "Tool Arguments", key: `t-${row.id}`, text: row.tool_arguments },
                      ]
                        .filter((block) => Boolean(block.text))
                        .map((block) => (
                          <div
                            key={block.key}
                            className="rounded-lg border border-slate-200 bg-slate-50 p-3"
                          >
                            <div className="mb-1.5 flex items-center justify-between text-xs">
                              <span className="font-semibold text-slate-700">{block.label}</span>
                              <button
                                type="button"
                                onClick={() => copyPayload(block.key, block.text!)}
                                className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
                              >
                                {copiedId === block.key ? (
                                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                                ) : (
                                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                                )}
                                {copiedId === block.key ? "Copied" : "Copy"}
                              </button>
                            </div>
                            <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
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
        )}

        {data.total_count > 0 && (() => {
          const displayedOffset = data.offset ?? offset;
          const startRow = data.captures.length === 0 ? 0 : displayedOffset + 1;
          const endRow = Math.min(displayedOffset + data.captures.length, data.total_count);
          const canPrev = !loading && displayedOffset > 0;
          const canNext = !loading && displayedOffset + pageSize < data.total_count;
          const hasMultiplePages = displayedOffset > 0 || displayedOffset + pageSize < data.total_count;
          return (
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-5 py-3 text-xs text-slate-600">
              <span className="tabular-nums">
                Showing {startRow.toLocaleString()}–{endRow.toLocaleString()} of{" "}
                {data.total_count.toLocaleString()} captured payloads
              </span>
              {hasMultiplePages && (
                <div className="inline-flex items-center gap-2">
                  <button
                    type="button"
                    disabled={!canPrev}
                    onClick={() => setOffset((prev) => Math.max(0, prev - pageSize))}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                    Previous
                  </button>
                  <button
                    type="button"
                    disabled={!canNext}
                    onClick={() => setOffset((prev) => prev + pageSize)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Next
                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              )}
            </div>
          );
        })()}
      </section>
    </div>
  );
}
