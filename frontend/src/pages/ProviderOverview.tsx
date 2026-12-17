import { useCallback, useId, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock, HardDrive, Trash2 } from "lucide-react";
import { DrilldownLink } from "../components/DrilldownLink";
import { AnalyticsError } from "../components/AnalyticsError";
import { formatDateRangeLabel, type DateRangeValue } from "../components/DateRangePicker";
import { ProviderObservationsTable, providerObservationKey, providerSignalColumns, providerSignalKey } from "../components/ProviderSignals";
import { AlertBanner, Button, DataTable, InfoTooltip, KpiCard, PageHeading, type Column } from "../components/ui";
import {
  api,
  formatBytes,
  formatNumber,
  formatRelativeTime,
  type CollectorCompletenessStatus,
  type CollectorEntry,
  type CollectorStatus,
  type ProviderMetricRegistration,
  type ProviderOverviewEntry,
  type ProviderReportTab,
  type ProviderSchemaObservation,
} from "../lib/api";
import { getAgentLabel } from "../lib/agents";
import { formatDateTime } from "../lib/localization";
import { getTooltip } from "../lib/tooltips";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface Props extends DateRangeValue {
  canManageCollectors?: boolean;
  setupHref?: string;
  onSetup: () => void;
  providerHref: (id: string) => string;
  onProvider: (id: string) => void;
  onOpenView: (tab: ProviderReportTab, id: string) => void;
}

type ObservationRow = ProviderSchemaObservation & { providerId: string; providerName: string };

const COMPLETENESS_META: Record<CollectorCompletenessStatus, { label: string; badgeClass: string }> = {
  complete: {
    label: "Complete",
    badgeClass: "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200",
  },
  backfilling: {
    label: "Backfilling",
    badgeClass: "bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-200",
  },
  degraded: {
    label: "Degraded",
    badgeClass: "bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200",
  },
  data_loss: {
    label: "Data Loss Reported",
    badgeClass: "bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200",
  },
  direct_only: {
    label: "Direct Mode",
    badgeClass: "bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200",
  },
};

const COLLECTOR_STATUS_META: Record<CollectorStatus, { label: string; badgeClass: string }> = {
  healthy: {
    label: "Healthy",
    badgeClass: "bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200",
  },
  recovering: {
    label: "Recovering",
    badgeClass: "bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-200",
  },
  degraded: {
    label: "Degraded",
    badgeClass: "bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200",
  },
  paused: {
    label: "Paused",
    badgeClass: "bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200",
  },
  auth_error: {
    label: "Auth Error",
    badgeClass: "bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200",
  },
  offline: {
    label: "Offline",
    badgeClass: "bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200",
  },
};

function formatAgeSec(totalSec: number): string {
  const sec = Math.max(0, Math.floor(totalSec));
  if (sec < 60) return `${sec}s`;
  const mins = Math.floor(sec / 60);
  if (mins < 60) return `${mins}m`;
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  if (hours < 24) return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`;
  const days = Math.floor(hours / 24);
  const remHours = hours % 24;
  return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
}

const metricsColumns: Column<ProviderMetricRegistration>[] = [
  { key: "instrument", label: "Instrument", tooltipKey: "provider_registered_instrument", sortValue: (row) => row.name,
    render: (row) => <span className="break-all font-mono text-xs">{row.name}</span> },
  { key: "provider", label: "Provider", tooltipKey: "provider_registered_source", sortValue: (row) => metricSource(row.provider),
    render: (row) => metricSource(row.provider) },
];

function metricSource(provider: string) {
  return provider === "unknown" ? "Shared" : getAgentLabel(provider);
}

function providerCoverage(provider: ProviderOverviewEntry) {
  return [provider.signals.filter((row) => row.status === "capturing").length,
    provider.signals.filter((row) => row.status !== "unsupported").length];
}

function reportingRank(provider: ProviderOverviewEntry) {
  if (provider.last_seen_in_range_at) return 3;
  if (provider.last_seen_at) return 2;
  return provider.enabled ? 1 : 0;
}

function reportingLabel(provider: ProviderOverviewEntry) {
  if (provider.last_seen_in_range_at) return "Reporting in range";
  if (provider.last_seen_at) return "No data in range";
  return provider.enabled ? "Awaiting first data" : "Available";
}

export function ProviderOverview({
  days, startDate, endDate, canManageCollectors = false, setupHref, onSetup, providerHref, onProvider, onOpenView,
}: Props) {
  const load = useCallback(
    (signal: AbortSignal) => api.providerOverview({ days, startDate, endDate }, signal),
    [days, startDate, endDate],
  );
  const { data, failed, retry } = useAnalyticsData(load);
  const [showAll, setShowAll] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [confirmRemoveId, setConfirmRemoveId] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const providerPickerId = useId();

  const handleRemoveCollector = useCallback(
    async (collectorId: string, hostname: string) => {
      setRemovingId(collectorId);
      setRemoveError(null);
      try {
        await api.removeCollector(collectorId);
        setConfirmRemoveId(null);
        retry();
      } catch (err: unknown) {
        setRemoveError(
          err instanceof Error
            ? `Failed to remove collector ${hostname}: ${err.message}`
            : `Failed to remove collector ${hostname}. Please try again.`
        );
      } finally {
        setRemovingId(null);
      }
    },
    [retry]
  );

  if (failed) return <AnalyticsError retry={retry}>Could not load the provider telemetry overview.</AnalyticsError>;
  if (!data) return <div className="p-8 text-sm text-slate-500" role="status">Loading provider telemetry…</div>;

  const providers = [...data.providers].sort((a, b) =>
    reportingRank(b) - reportingRank(a) || (b.last_seen_at ?? "").localeCompare(a.last_seen_at ?? ""));
  const visible = showAll ? providers : providers.filter((row) => row.enabled || row.last_seen_in_range_at);
  const selected = visible.find((row) => row.id === selectedId) ?? visible[0];

  const providerLink = (id: string, name: string) => (
    <DrilldownLink href={providerHref(id)} onNavigate={() => onProvider(id)}>{name}</DrilldownLink>
  );
  const providerColumn: Column<ObservationRow> = {
    key: "provider", label: "Provider", tooltipKey: "provider_overview_provider", sortValue: (row) => row.providerName,
    render: (row) => row.providerId ? providerLink(row.providerId, row.providerName) : row.providerName,
  };
  const columns: Column<ProviderOverviewEntry>[] = [
    { key: "provider", label: "Provider", tooltipKey: "provider_overview_provider", sortValue: (row) => row.name,
      render: (row) => providerLink(row.id, row.name) },
    { key: "reporting", label: "Telemetry Status", tooltipKey: "provider_reporting", sortValue: reportingRank,
      searchValue: reportingLabel,
      render: (row) => <span className={row.last_seen_in_range_at ? "font-medium text-emerald-700" : "text-slate-600"}>
        {reportingLabel(row)}
      </span> },
    { key: "last_seen", label: "Last Seen", tooltipKey: "provider_last_retained",
      sortValue: (row) => row.last_seen_at ?? "",
      render: (row) => row.last_seen_at
        ? <time dateTime={row.last_seen_at} title={formatDateTime(row.last_seen_at)}>{formatRelativeTime(row.last_seen_at)}</time>
        : "—" },
    { key: "enabled", label: "Agent Setup", tooltipKey: "provider_overview_enabled", sortValue: (row) => row.enabled ? 1 : 0,
      render: (row) => row.enabled ? "Selected" : "Not selected" },
    { key: "transport", label: "Transport", tooltipKey: "provider_catalog_endpoint", sortValue: (row) => row.transport,
      render: (row) => row.transport },
    { key: "coverage", label: "Core Signals Seen", tooltipKey: "provider_signals_capturing", align: "right",
      sortValue: (row) => providerCoverage(row)[0], render: (row) => providerCoverage(row).join(" / ") },
    { key: "instruments", label: "Stored Exporter Instruments", tooltipKey: "provider_exporter_metrics", align: "right",
      sortValue: (row) => row.exporter.instruments, render: (row) => row.exporter.instruments.toLocaleString() },
  ];
  const observations: ObservationRow[] = [
    ...data.providers.flatMap((provider) => provider.schema_observations.map((row) => ({
      ...row, providerId: provider.id, providerName: provider.name,
    }))),
    ...data.unattributed_observations.map((row) => ({ ...row, providerId: "", providerName: "Unattributed" })),
  ];

  const collectorHealth = data.collector_health;
  const collectorSummary = collectorHealth?.summary;
  const collectors = collectorHealth?.collectors ?? [];
  const completenessMeta = collectorSummary
    ? COMPLETENESS_META[collectorSummary.completeness_status] ?? COMPLETENESS_META.direct_only
    : null;

  const collectorPendingSubtext = (() => {
    if (!collectorSummary) return undefined;
    if (collectorSummary.pending_events === 0 && collectorSummary.pending_bytes === 0) {
      return "Backlog clear";
    }
    if (collectorSummary.oldest_pending_age_sec != null) {
      return `Oldest ${formatAgeSec(collectorSummary.oldest_pending_age_sec)} · ${formatBytes(collectorSummary.pending_bytes)} buffered`;
    }
    return `${formatBytes(collectorSummary.pending_bytes)} buffered`;
  })();

  const collectorColumns: Column<CollectorEntry>[] = [
    {
      key: "host",
      label: "Host / Developer",
      tooltipKey: "collector_col_host",
      sortValue: (row) => row.hostname,
      searchValue: (row) =>
        `${row.hostname} ${row.developer_identifier ?? ""} ${row.collector_id} ${row.os_platform} ${row.collector_version} ${row.key_prefix}`,
      render: (row) => (
        <div>
          <div className="font-medium text-slate-900">{row.hostname}</div>
          <div className="text-[11px] text-slate-500">
            {row.developer_identifier ? `${row.developer_identifier} · ` : ""}
            {row.os_platform} · v{row.collector_version}
            {row.key_prefix ? ` · ${row.key_prefix}` : ""}
          </div>
        </div>
      ),
    },
    {
      key: "mode",
      label: "Mode",
      tooltipKey: "collector_col_mode",
      sortValue: (row) => row.deployment_mode,
      searchValue: (row) => (row.deployment_mode === "gateway" ? "Gateway" : "Local"),
      render: (row) => (
        <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
          {row.deployment_mode === "gateway" ? "Gateway" : "Local"}
        </span>
      ),
    },
    {
      key: "status",
      label: "Status",
      tooltipKey: "collector_col_status",
      sortValue: (row) => row.effective_status,
      searchValue: (row) =>
        `${COLLECTOR_STATUS_META[row.effective_status]?.label ?? row.effective_status} ${row.heartbeat_stale ? "stale" : ""}`,
      render: (row) => {
        const meta = COLLECTOR_STATUS_META[row.effective_status] ?? COLLECTOR_STATUS_META.offline;
        return (
          <div className="inline-flex flex-wrap items-center gap-1.5">
            <span
              className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${meta.badgeClass}`}
            >
              {meta.label}
            </span>
            {row.heartbeat_stale && (
              <span className="inline-flex items-center rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 ring-1 ring-inset ring-amber-200">
                Stale
              </span>
            )}
          </div>
        );
      },
    },
    {
      key: "pending",
      label: "Pending",
      tooltipKey: "collector_col_pending",
      align: "right",
      sortValue: (row) => row.pending_events,
      cellClassName: "tabular-nums",
      render: (row) => (
        <div>
          <div className="font-medium text-slate-900">{formatNumber(row.pending_events)}</div>
          {row.pending_events > 0 && row.oldest_pending_age_sec != null && (
            <div className="text-[11px] text-slate-500">
              Oldest {formatAgeSec(row.oldest_pending_age_sec)}
            </div>
          )}
        </div>
      ),
    },
    {
      key: "buffer",
      label: "Buffer",
      tooltipKey: "collector_col_buffer",
      align: "right",
      sortValue: (row) => row.buffer_utilization_pct,
      cellClassName: "tabular-nums",
      render: (row) => {
        const isHigh = row.buffer_utilization_pct >= 80;
        const pctLabel = `${Number(row.buffer_utilization_pct.toFixed(1))}%`;
        return (
          <div>
            <div className={isHigh ? "font-medium text-amber-700" : "font-medium text-slate-900"}>
              {pctLabel}
            </div>
            <div className="text-[11px] text-slate-500">
              {formatBytes(row.pending_bytes)} / {formatBytes(row.max_buffer_bytes)}
            </div>
          </div>
        );
      },
    },
    {
      key: "dropped",
      label: "Dropped",
      tooltipKey: "collector_col_dropped",
      align: "right",
      sortValue: (row) => row.dropped_events,
      cellClassName: "tabular-nums",
      render: (row) => (
        <div>
          <div className={row.dropped_events > 0 ? "font-medium text-rose-600" : "text-slate-700"}>
            {formatNumber(row.dropped_events)}
          </div>
          {row.rejected_events > 0 && (
            <div className="text-[11px] text-amber-700">
              {formatNumber(row.rejected_events)} rejected
            </div>
          )}
        </div>
      ),
    },
    {
      key: "last_delivery",
      label: "Last Delivery",
      tooltipKey: "collector_col_last_delivery",
      sortValue: (row) => row.last_successful_delivery_at ?? "",
      render: (row) =>
        row.last_successful_delivery_at ? (
          <time
            dateTime={row.last_successful_delivery_at}
            title={formatDateTime(row.last_successful_delivery_at)}
          >
            {formatRelativeTime(row.last_successful_delivery_at)}
          </time>
        ) : (
          "Never"
        ),
    },
    {
      key: "last_heartbeat",
      label: "Last Heartbeat",
      tooltipKey: "collector_col_heartbeat",
      sortValue: (row) => row.last_heartbeat_at,
      render: (row) => (
        <time dateTime={row.last_heartbeat_at} title={formatDateTime(row.last_heartbeat_at)}>
          {formatRelativeTime(row.last_heartbeat_at)}
        </time>
      ),
    },
    ...(canManageCollectors
      ? [
          {
            key: "actions",
            label: "Actions",
            align: "right" as const,
            render: (row: CollectorEntry) => {
              const isConfirming = confirmRemoveId === row.collector_id;
              const isRemoving = removingId === row.collector_id;
              if (isConfirming) {
                return (
                  <div className="inline-flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={isRemoving}
                      aria-label={`Confirm remove collector ${row.hostname} (${row.collector_id})`}
                      onClick={() => handleRemoveCollector(row.collector_id, row.hostname)}
                      className="inline-flex items-center gap-1 rounded-md bg-rose-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-rose-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-600 disabled:opacity-60"
                    >
                      {isRemoving ? "Removing…" : "Confirm"}
                    </button>
                    <button
                      type="button"
                      disabled={isRemoving}
                      aria-label={`Cancel removing collector ${row.hostname}`}
                      onClick={() => setConfirmRemoveId(null)}
                      className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
                    >
                      Cancel
                    </button>
                  </div>
                );
              }
              return (
                <button
                  type="button"
                  aria-label={`Remove collector ${row.hostname} (${row.collector_id})`}
                  onClick={() => {
                    setRemoveError(null);
                    setConfirmRemoveId(row.collector_id);
                  }}
                  className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-rose-600 hover:bg-rose-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-600"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Remove
                </button>
              );
            },
          },
        ]
      : []),
  ];

  return <div className="space-y-6">
    <div className="space-y-2">
      <PageHeading title="Telemetry Coverage" description={`Workspace coverage · ${formatDateRangeLabel({ days, startDate, endDate })}`} />
      {setupHref && <DrilldownLink href={setupHref} onNavigate={onSetup}>Agent Setup</DrilldownLink>}
    </div>
    <DataTable title="Provider Coverage" titleTooltipKey="provider_overview" rows={visible} columns={columns}
      rowKey={(row) => row.id} defaultSortKey="reporting" defaultSortDir="desc" searchPlaceholder="Search providers…"
      emptyMessage="No agents are reporting in this date range or selected in Agent Setup."
      toolbarRight={<Button type="button" variant="secondary" aria-pressed={showAll}
        title={getTooltip("provider_show_all").text} onClick={() => setShowAll((all) => !all)}>
        {showAll ? "Show workspace agents" : "Show all supported agents"}
      </Button>} />
    {collectorHealth && collectorSummary && completenessMeta && (
      <section aria-labelledby="collector-health-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="collector-health-heading" className="inline-flex items-center gap-1.5 text-base font-semibold text-slate-900">
            <span>Collector Health</span>
            <InfoTooltip tooltipKey="collector_health_section" />
          </h2>
          <div className="inline-flex items-center gap-1.5">
            <span className="text-xs font-medium text-slate-500">Ingestion Completeness:</span>
            <span
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${completenessMeta.badgeClass}`}
            >
              {completenessMeta.label}
            </span>
            <InfoTooltip tooltipKey="collector_completeness" />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <KpiCard
            label="Registered Collectors"
            value={formatNumber(collectorSummary.registered)}
            subtext={`${collectorSummary.healthy} healthy · ${collectorSummary.degraded} degraded · ${collectorSummary.offline} offline`}
            tooltipKey="collector_registered"
            icon={<HardDrive className="h-4 w-4" />}
          />
          <KpiCard
            label="Pending Events"
            value={formatNumber(collectorSummary.pending_events)}
            subtext={collectorPendingSubtext}
            accent={collectorSummary.pending_events > 0 ? "indigo" : "default"}
            tooltipKey="collector_pending_events"
            icon={<Clock className="h-4 w-4" />}
          />
          <KpiCard
            label="Drops Reported in Period"
            value={formatNumber(collectorSummary.reported_drops)}
            subtext={`${formatNumber(collectorSummary.dropped_events)} lifetime drops`}
            accent={collectorSummary.reported_drops > 0 ? "amber" : "default"}
            tooltipKey="collector_dropped_events"
            icon={<AlertTriangle className="h-4 w-4" />}
          />
          <KpiCard
            label="Last Delivery"
            value={
              collectorSummary.last_successful_delivery_at
                ? formatRelativeTime(collectorSummary.last_successful_delivery_at)
                : "Never"
            }
            subtext={
              collectorSummary.last_successful_delivery_at ? (
                <time
                  dateTime={collectorSummary.last_successful_delivery_at}
                  title={formatDateTime(collectorSummary.last_successful_delivery_at)}
                >
                  {formatDateTime(collectorSummary.last_successful_delivery_at)}
                </time>
              ) : (
                "No collector deliveries yet"
              )
            }
            tooltipKey="collector_last_delivery"
            icon={<CheckCircle2 className="h-4 w-4" />}
          />
        </div>

        {removeError && (
          <AlertBanner variant="rose" className="text-xs">
            <span role="alert">{removeError}</span>
          </AlertBanner>
        )}

        {collectors.length > 0 ? (
          <DataTable
            title="Registered Collectors"
            titleTooltipKey="collector_table"
            rows={collectors}
            columns={collectorColumns}
            rowKey={(r) => r.collector_id}
            defaultSortKey="last_heartbeat"
            defaultSortDir="desc"
            searchPlaceholder="Search collectors by host, developer, or status…"
            itemLabel="collectors"
          />
        ) : (
          <AlertBanner
            variant="slate"
            icon={<HardDrive className="h-4 w-4" aria-hidden="true" />}
            title="Direct Mode Active"
            action={
              setupHref ? (
                <DrilldownLink href={setupHref} onNavigate={onSetup}>
                  Configure in Agent Setup
                </DrilldownLink>
              ) : undefined
            }
          >
            No local collectors are registered yet. Enabling <code className="rounded bg-slate-100 px-1 font-mono text-[11px]">--collector</code> in Agent Setup adds a 512 MB encrypted disk buffer for offline buffering and automatic recovery.
          </AlertBanner>
        )}
      </section>
    )}
    {selected && (
      <DataTable title="OpenTelemetry Signals & Endpoints" titleTooltipKey="provider_catalog" rows={selected.signals}
        columns={providerSignalColumns((tab) => onOpenView(tab, selected.id))}
        defaultSortKey="status" defaultSortDir="desc" rowKey={providerSignalKey}
        searchPlaceholder="Search signals or endpoints…"
        toolbarLeft={<div className="flex items-center gap-2">
          <label htmlFor={providerPickerId} className="text-xs font-medium text-slate-700">Provider</label>
          <select id={providerPickerId} value={selected.id} onChange={(event) => setSelectedId(event.target.value)}
            className="max-w-56 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-700 focus-visible:outline-2 focus-visible:outline-indigo-600">
            {visible.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
          <InfoTooltip tooltipKey="provider_signal_filter" />
        </div>} />
    )}
    <details className="rounded-xl border border-slate-200 bg-white p-4">
      <summary className="cursor-pointer text-sm font-semibold text-slate-900">Receiver Diagnostics</summary>
      <div className="mt-3 space-y-3">
        <p className="text-xs text-slate-600">Signals that reached the receiver across retained history, including records it couldn’t map.</p>
        <ProviderObservationsTable rows={observations} extraColumns={[providerColumn]}
          rowKey={(row) => `${row.providerId}-${providerObservationKey(row)}`} />
      </div>
    </details>
    <details className="rounded-xl border border-slate-200 bg-white p-4">
      <summary className="cursor-pointer text-sm font-semibold text-slate-900">Metric Reference</summary>
      <div className="mt-3 space-y-3">
        <p className="text-xs text-slate-600">Metric names Metis understands, including metrics your workspace has yet to send.</p>
        <DataTable title="Registered OTLP Metrics" titleTooltipKey="provider_registered_metrics" rows={data.metrics} columns={metricsColumns}
          rowKey={(row) => row.name} searchPlaceholder="Search metric names and providers…" />
      </div>
    </details>
  </div>;
}
