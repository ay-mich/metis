import { useCallback, useId, useState } from "react";
import { DrilldownLink } from "../components/DrilldownLink";
import { AnalyticsError } from "../components/AnalyticsError";
import { formatDateRangeLabel, type DateRangeValue } from "../components/DateRangePicker";
import { ProviderObservationsTable, providerObservationKey, providerSignalColumns, providerSignalKey } from "../components/ProviderSignals";
import { Button, DataTable, InfoTooltip, PageHeading, type Column } from "../components/ui";
import { api, formatRelativeTime, type ProviderMetricRegistration, type ProviderOverviewEntry, type ProviderReportTab, type ProviderSchemaObservation } from "../lib/api";
import { getAgentLabel } from "../lib/agents";
import { formatDateTime } from "../lib/localization";
import { getTooltip } from "../lib/tooltips";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface Props extends DateRangeValue {
  setupHref?: string;
  onSetup: () => void;
  providerHref: (id: string) => string;
  onProvider: (id: string) => void;
  onOpenView: (tab: ProviderReportTab, id: string) => void;
}

type ObservationRow = ProviderSchemaObservation & { providerId: string; providerName: string };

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
  days, startDate, endDate, setupHref, onSetup, providerHref, onProvider, onOpenView,
}: Props) {
  const load = useCallback(
    (signal: AbortSignal) => api.providerOverview({ days, startDate, endDate }, signal),
    [days, startDate, endDate],
  );
  const { data, failed, retry } = useAnalyticsData(load);
  const [showAll, setShowAll] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const providerPickerId = useId();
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
