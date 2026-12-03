import { DrilldownLink } from "../components/DrilldownLink";
import { AnalyticsError } from "../components/AnalyticsError";
import { ProviderObservationsTable, providerObservationKey, providerSignalColumns, providerSignalKey } from "../components/ProviderSignals";
import { DataTable, type Column } from "../components/ui";
import { api, type ProviderMetricRegistration, type ProviderOverviewEntry, type ProviderReportTab, type ProviderSchemaObservation, type ProviderSignal } from "../lib/api";
import { getAgentLabel } from "../lib/agents";
import { useAnalyticsData } from "../lib/useAnalyticsData";

interface Props {
  setupHref?: string;
  onSetup: () => void;
  providerHref: (id: string) => string;
  onProvider: (id: string) => void;
  onOpenView: (tab: ProviderReportTab, id: string) => void;
}

interface ProviderReference {
  providerId: string;
  providerName: string;
}

type SignalRow = ProviderSignal & ProviderReference;
type ObservationRow = ProviderSchemaObservation & ProviderReference;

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

export function ProviderOverview({ setupHref, onSetup, providerHref, onProvider, onOpenView }: Props) {
  const { data, failed, retry } = useAnalyticsData(api.providerOverview);
  if (failed) return <AnalyticsError retry={retry}>Could not load the provider telemetry overview.</AnalyticsError>;
  if (!data) return <div className="p-8 text-sm text-slate-500" role="status">Loading provider telemetry…</div>;

  const providerLink = (id: string, name: string) => <DrilldownLink href={providerHref(id)} onNavigate={() => onProvider(id)}>{name}</DrilldownLink>;
  const providerColumn: Column<ProviderReference> = {
    key: "provider", label: "Provider", tooltipKey: "provider_overview_provider", sortValue: (row) => row.providerName,
    render: (row) => row.providerId ? providerLink(row.providerId, row.providerName) : row.providerName,
  };
  const columns: Column<ProviderOverviewEntry>[] = [
    { key: "provider", label: "Provider", tooltipKey: "provider_overview_provider", sortValue: (row) => row.name,
      render: (row) => providerLink(row.id, row.name) },
    { key: "enabled", label: "Workspace Status", tooltipKey: "provider_overview_enabled", sortValue: (row) => row.enabled ? 1 : 0,
      render: (row) => row.enabled ? "Enabled" : "Available" },
    { key: "transport", label: "Transport", tooltipKey: "provider_catalog_endpoint", sortValue: (row) => row.transport,
      render: (row) => <div>{row.transport}<div className="font-mono text-xs text-slate-500">{row.endpoints.join(" · ")}</div></div> },
    { key: "coverage", label: "Core Signals Seen", tooltipKey: "provider_signals_capturing", align: "right",
      sortValue: (row) => providerCoverage(row)[0], render: (row) => providerCoverage(row).join(" / ") },
    { key: "instruments", label: "Stored Exporter Instruments", tooltipKey: "provider_exporter_metrics", align: "right",
      sortValue: (row) => row.exporter.instruments, render: (row) => row.exporter.instruments.toLocaleString() },
  ];
  const signals: SignalRow[] = data.providers.flatMap((provider) => provider.signals.map((signal) => ({
    ...signal, providerId: provider.id, providerName: provider.name,
  })));
  const observations: ObservationRow[] = [
    ...data.providers.flatMap((provider) => provider.schema_observations.map((row) => ({
      ...row, providerId: provider.id, providerName: provider.name,
    }))),
    ...data.unattributed_observations.map((row) => ({ ...row, providerId: "", providerName: "Unattributed" })),
  ];

  return <div className="space-y-6">
    <div className="space-y-2">
      {setupHref && <DrilldownLink href={setupHref} onNavigate={onSetup}>Agent Setup</DrilldownLink>}
      <h1 className="text-xl font-semibold text-slate-900">All-provider telemetry</h1>
      <p className="max-w-3xl text-sm text-slate-500">Compare available adapters and check what Metis has received and stored in this workspace.</p>
    </div>
    <DataTable title="Provider Coverage" titleTooltipKey="provider_overview" rows={data.providers} columns={columns}
      rowKey={(row) => row.id} defaultSortKey="enabled" defaultSortDir="desc" searchPlaceholder="Search providers…" />
    <DataTable title="OpenTelemetry Signals & Endpoints" titleTooltipKey="provider_catalog" rows={signals}
      columns={[providerColumn, ...providerSignalColumns<SignalRow>((tab, row) => onOpenView(tab, row.providerId))]}
      rowKey={(row) => `${row.providerId}-${providerSignalKey(row)}`} searchPlaceholder="Search providers, signals, or endpoints…" />
    <ProviderObservationsTable rows={observations} extraColumns={[providerColumn]}
      rowKey={(row) => `${row.providerId}-${providerObservationKey(row)}`} />
    <DataTable title="Registered OTLP Metrics" titleTooltipKey="provider_registered_metrics" rows={data.metrics} columns={metricsColumns}
      rowKey={(row) => row.name} searchPlaceholder="Search metric names and providers…" />
  </div>;
}
