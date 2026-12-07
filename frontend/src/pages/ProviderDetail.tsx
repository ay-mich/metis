import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowLeft,
  ArrowUpRight,
  CheckCircle2,
  Cpu,
  FlaskConical,
  Layers,
  ShieldCheck,
  Users,
  XCircle,
} from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { formatDateRangeLabel, type DateRangeValue } from "../components/DateRangePicker";
import { DrilldownLink } from "../components/DrilldownLink";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { ProviderObservationsTable, providerObservationKey, providerSignalColumns, providerSignalKey, SUPPORT_STYLES } from "../components/ProviderSignals";
import { AgentInstallCard } from "../components/AgentInstallCard";
import { AlertBanner, DataTable, KpiCard, type Column } from "../components/ui";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import { formatDateTime } from "../lib/localization";
import {
  api,
  formatNumber,
  formatRelativeTime,
  formatKnownCost,
  formatCostCoverage,
  type ProviderReportTab,
  type ProviderRequestSurface,
  type ProviderTestResult,
  type SetupResponse,
} from "../lib/api";

interface Props extends DateRangeValue {
  providerId: string;
  setup: SetupResponse | null;
  setupHref?: string;
  onSetup: () => void;
  onBack: () => void;
  onOpenView: (tab: ProviderReportTab, agentId: string) => void;
  canManage: boolean;
}

const CAPABILITY_LABELS: Array<{ key: string; label: string }> = [
  { key: "tokens", label: "Token Counts" },
  { key: "cost", label: "USD Cost" },
  { key: "prompt_cache", label: "Prompt Cache" },
  { key: "tools", label: "Tool Calls" },
  { key: "errors", label: "API Errors" },
  { key: "sessions", label: "Sessions" },
  { key: "active_time", label: "Active Time" },
  { key: "loc_commits", label: "LOC & Commits" },
];

const surfaceColumns: Column<ProviderRequestSurface>[] = [
  { key: "surface", label: "Client Surface", tooltipKey: "provider_request_surface", sortValue: (row) => row.client_surface,
    render: (row) => row.client_surface === "cli" ? "CLI" : row.client_surface },
  { key: "requests", label: "Requests", tooltipKey: "provider_api_requests", align: "right", sortValue: (row) => row.requests,
    render: (row) => row.requests.toLocaleString() },
  { key: "with_tokens", label: "With Token Usage", tooltipKey: "provider_request_tokens", align: "right", sortValue: (row) => row.with_tokens,
    render: (row) => row.with_tokens.toLocaleString() },
  { key: "with_cache", label: "With Cache Reuse", tooltipKey: "provider_request_cache", align: "right", sortValue: (row) => row.with_cache,
    render: (row) => row.with_cache.toLocaleString() },
  { key: "last_seen", label: "Last Request", tooltipKey: "provider_otlp_last_seen", align: "right", sortValue: (row) => row.last_request_at,
    render: (row) => formatDateTime(row.last_request_at) },
];

export function ProviderDetail({
  providerId, days, startDate, endDate, setup, setupHref, onSetup, onBack, onOpenView, canManage,
}: Props) {
  const load = useCallback(
    (signal: AbortSignal) => api.providerDetail(providerId, { days, startDate, endDate }, signal),
    [providerId, days, startDate, endDate],
  );
  const { data, failed, retry } = useAnalyticsData(load);
  const [testFailed, setTestFailed] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ProviderTestResult | null>(null);

  useEffect(() => {
    setTestResult(null);
  }, [providerId]);

  const handleRunTest = async () => {
    setTesting(true);
    setTestFailed(false);
    try {
      const res = await api.testProvider(providerId);
      setTestResult(res);
    } catch {
      setTestFailed(true);
    } finally {
      setTesting(false);
    }
  };

  const columns = useMemo(() => providerSignalColumns((tab) => onOpenView(tab, providerId)), [onOpenView, providerId]);

  if (failed) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-slate-900"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Telemetry Coverage
        </button>
        <AnalyticsError retry={retry}>Could not load provider details.</AnalyticsError>
      </div>
    );
  }

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading provider inspector…</div>;
  }

  const agentDef = isAgentId(providerId) ? AGENT_BY_ID[providerId] : null;
  const capturingCount = data.signals.filter((s) => s.status === "capturing").length;
  const supportedCount = data.signals.filter((s) => s.status !== "unsupported").length;
  const hasTelemetry = Boolean(data.last_seen_in_range_at);
  const rangeLabel = formatDateRangeLabel({ days, startDate, endDate });

  return (
    <div className="space-y-6">
      {/* Top Bar */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Telemetry Coverage
          </button>
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <h1 className="text-xl font-semibold text-slate-900">{data.name}</h1>
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
              {data.vendor}
            </span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                data.enabled
                  ? "bg-emerald-50 text-emerald-700"
                  : "bg-slate-100 text-slate-500"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  data.enabled ? "bg-emerald-500" : "bg-slate-400"
                }`}
              />
              {data.enabled ? "Enabled" : "Not Enabled"}
            </span>
          </div>
          <p className="max-w-3xl text-xs text-slate-600">{data.summary}</p>
          <div className="flex flex-wrap items-center gap-4 pt-1 text-[11px] text-slate-500">
            <span>
              <strong>Transport:</strong> {data.transport}
            </span>
            <span>
              <strong>Enabled since:</strong>{" "}
              {data.enabled_since ? formatRelativeTime(data.enabled_since) : "—"}
            </span>
            <span>
              <strong>Last seen:</strong>{" "}
              {data.last_seen_at
                ? <time dateTime={data.last_seen_at} title={formatDateTime(data.last_seen_at)}>{formatRelativeTime(data.last_seen_at)}</time>
                : "Awaiting telemetry"}
            </span>
            <span>{rangeLabel}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {canManage && <button
            type="button"
            onClick={handleRunTest}
            disabled={testing}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
          >
            <FlaskConical className="h-3.5 w-3.5" />
            {testing ? "Running Dry-Run…" : "Dry-Run Parser & Privacy Test"}
          </button>}
          {data.stats.requests > 0 && <button
            type="button"
            onClick={() => onOpenView("spend", providerId)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Open Spend
            <ArrowUpRight className="h-3.5 w-3.5" />
          </button>}
        </div>
      </div>

      {/* Dry-Run Test Result Panel */}
      {testFailed && (
        <AnalyticsError retry={handleRunTest}>Could not run the provider test.</AnalyticsError>
      )}
      {testResult && (
        <AlertBanner
          variant={testResult.passed ? "emerald" : "rose"}
          icon={
            testResult.passed ? (
              <CheckCircle2 className="h-4 w-4" />
            ) : (
              <XCircle className="h-4 w-4" />
            )
          }
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="font-semibold">
              Dry-Run Test {testResult.passed ? "Passed" : "Failed"} · {testResult.parsed_count}{" "}
              items parsed from <code className="rounded bg-white/80 px-1">{testResult.endpoint}</code>
            </div>
            <span className="inline-flex items-center gap-1 rounded-full bg-white px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 shadow-2xs">
              <ShieldCheck className="h-3.5 w-3.5" />
              Privacy Allowlist {testResult.privacy_verified ? "Verified (0 leaks)" : "FAILED"}
            </span>
          </div>
          <p className="mt-1 text-[11px] opacity-85">
            {testResult.scenario} — Canary secrets injected into{" "}
            <code className="rounded bg-white/80 px-1">
              {testResult.canary_stripped_fields.join(", ")}
            </code>{" "}
            were stripped in memory. No production data was modified.
          </p>
          <pre className="mt-3 max-h-56 overflow-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
            {JSON.stringify(testResult.parsed_items, null, 2)}
          </pre>
        </AlertBanner>
      )}

      {hasTelemetry ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <KpiCard
            label="Core Signals Seen"
            value={`${capturingCount} / ${supportedCount}`}
            subtext="Supported categories with retained data"
            tooltipKey="provider_signals_capturing"
            accent={capturingCount > 0 ? "emerald" : "amber"}
            icon={<Activity className="h-4 w-4" />}
          />
          <KpiCard
            label="API Requests"
            value={formatNumber(data.stats.requests)}
            subtext={
              data.stats.errors > 0
                ? `${data.stats.errors.toLocaleString()} errors recorded`
                : "0 errors recorded"
            }
            tooltipKey="provider_api_requests"
            icon={<Cpu className="h-4 w-4" />}
          />
          <KpiCard
            label="Known API Spend"
            value={formatKnownCost(data.stats.total_cost_usd, data.stats.cost_coverage)}
            subtext={formatCostCoverage(data.stats.cost_coverage)}
            tooltipKey="estimated_spend"
            accent="indigo"
            icon={<Layers className="h-4 w-4" />}
          />
          <KpiCard
            label="Active Seats & Tools"
            value={data.stats.active_seats.toLocaleString()}
            subtext={`${formatNumber(data.stats.tool_calls)} tool calls captured`}
            tooltipKey="provider_active_seats_tools"
            icon={<Users className="h-4 w-4" />}
          />
        </div>
      ) : (
        <AlertBanner variant="slate" action={setupHref && !data.last_seen_at
          ? <DrilldownLink href={setupHref} onNavigate={onSetup}>Open Agent Setup</DrilldownLink>
          : undefined}>
          <p className="font-semibold">
            {data.last_seen_at ? "No telemetry in this date range" : data.enabled ? "Awaiting first telemetry" : "Available to set up"}
          </p>
          <p className="mt-0.5">
            {data.last_seen_at
              ? "Choose a different date range to see earlier or more recent activity."
              : data.enabled
                ? "Send a test request from a configured agent to see its telemetry here."
                : "The capabilities and endpoints below show what this integration can collect."}
          </p>
        </AlertBanner>
      )}

      {/* Capability Matrix Strip */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-900">Provider Capability Matrix</h2>
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
            {data.stats.models_seen.length > 0 && (
              <span>
                <strong>Models seen:</strong>{" "}
                {data.stats.models_seen
                  .slice(0, 3)
                  .map((m) => m.model)
                  .join(", ")}
              </span>
            )}
            {data.stats.surfaces_seen.length > 0 && (
              <span>
                <strong>Surfaces:</strong> {data.stats.surfaces_seen.join(", ")}
              </span>
            )}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          {CAPABILITY_LABELS.map(({ key, label }) => {
            const level = data.capabilities[key] ?? "unsupported";
            const style = SUPPORT_STYLES[level] ?? SUPPORT_STYLES.unsupported;
            return (
              <div
                key={key}
                className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2 text-xs"
              >
                <span className="font-medium text-slate-700">{label}</span>
                <span
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${style.cls}`}
                >
                  {style.label}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {data.request_surfaces.length > 0 && (
        <DataTable title="Request Coverage by Client Surface" titleTooltipKey="provider_request_surfaces"
          rows={data.request_surfaces} columns={surfaceColumns} rowKey={(row) => row.client_surface}
          defaultSortKey="requests" defaultSortDir="desc" />
      )}

      {/* OTLP Signals & Endpoints Discovery Table */}
      <DataTable
        title="OpenTelemetry Signals & Endpoints"
        titleTooltipKey="provider_catalog"
        rows={data.signals}
        columns={columns}
        rowKey={providerSignalKey}
        defaultSortKey="status"
        defaultSortDir="desc"
        searchPlaceholder="Search signals, endpoints, or views…"
      />

      {data.exporter.instruments > 0 && (
        <KpiCard label="Stored Exporter Instruments" tooltipKey="provider_exporter_metrics"
          value={formatNumber(data.exporter.instruments)}
          subtext={`${data.exporter.points.toLocaleString()} points in range`} />
      )}
      <details className="rounded-xl border border-slate-200 bg-white p-4">
        <summary className="cursor-pointer text-sm font-semibold text-slate-900">Receiver Diagnostics</summary>
        <div className="mt-3 space-y-3">
          <p className="text-xs text-slate-600">Receiver observations across retained history.</p>
          <ProviderObservationsTable rows={data.schema_observations ?? []} rowKey={providerObservationKey} />
        </div>
      </details>

      {canManage && agentDef && setupHref && (
        <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4" aria-label="Install telemetry">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">Install telemetry</h2>
              <p className="mt-1 text-xs text-slate-600">Use the workspace installer for the agents selected in Agent Setup.</p>
            </div>
            <DrilldownLink href={setupHref} onNavigate={onSetup}>Open Agent Setup</DrilldownLink>
          </div>
          {setup && <details className="border-t border-slate-200 pt-3">
            <summary className="cursor-pointer text-xs font-medium text-slate-700">
              {agentDef.getDashboardSetup ? `Configure ${data.name} directly` : `Install ${data.name} only or configure manually`}
            </summary>
            <div className="mt-3">
              <AgentInstallCard agent={agentDef} publicUrl={setup.public_url} privacyMode={setup.privacy_mode} />
            </div>
          </details>}
        </section>
      )}
    </div>
  );
}
