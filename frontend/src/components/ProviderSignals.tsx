import { ArrowUpRight } from "lucide-react";
import { DataTable, type Column } from "./ui";
import { formatNumber, formatRelativeTime, type ProviderReportTab, type ProviderSignal, type ProviderSchemaObservation } from "../lib/api";
import { formatDateTime } from "../lib/localization";

export const SUPPORT_STYLES: Record<string, { label: string; cls: string }> = {
  native: { label: "Native OTLP", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  estimated: { label: "Estimated by Metis", cls: "bg-indigo-50 text-indigo-700 border-indigo-200" },
  via_hooks: { label: "Via Hooks / OTLP", cls: "bg-sky-50 text-sky-700 border-sky-200" },
  unsupported: { label: "Not Emitted", cls: "bg-slate-100 text-slate-500 border-slate-200" },
};

const schemaColumns: Column<ProviderSchemaObservation>[] = [
  { key: "instrument", label: "Instrument or Operation", tooltipKey: "provider_otlp_instrument",
    sortValue: (row) => row.item_name, render: (row) => row.item_name === "other" ? "Other" : row.item_name },
  { key: "signal", label: "Signal", tooltipKey: "provider_otlp_signal", sortValue: (row) => row.signal,
    render: (row) => [row.signal, row.point_kind, row.temporality === row.point_kind ? "" : row.temporality, row.unit]
      .filter(Boolean).join(" · ") },
  { key: "status", label: "Status", tooltipKey: "provider_otlp_status",
    sortValue: (row) => row.status, render: (row) => row.status.replaceAll("_", " ") },
  { key: "observations", label: "Observations", tooltipKey: "provider_otlp_observations", align: "right",
    sortValue: (row) => row.observations, render: (row) => row.observations.toLocaleString() },
  { key: "last_seen", label: "Last Observed", tooltipKey: "provider_otlp_last_seen", align: "right",
    sortValue: (row) => row.last_seen_at, render: (row) => formatDateTime(row.last_seen_at) },
];

export function providerSignalColumns<T extends ProviderSignal>(onOpenView: (tab: ProviderReportTab, signal: T) => void): Column<T>[] {
  return [
    {
      key: "signal_name",
      tooltipKey: "provider_catalog_signal",
      label: "OTLP Signal / Metric",
      sortValue: (s) => s.signal_name,
      searchValue: (s) => `${s.signal_name} ${s.description} ${s.category}`,
      render: (s) => (
        <div>
          <div className="font-mono text-xs font-medium text-slate-900">{s.signal_name}</div>
          <div className="mt-0.5 text-[11px] text-slate-500">{s.description}</div>
        </div>
      ),
    },
    {
      key: "endpoint",
      tooltipKey: "provider_catalog_endpoint",
      label: "Endpoint",
      sortValue: (s) => s.endpoint,
      render: (s) => (
        <span className="inline-flex rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
          {[s.endpoint, ...(s.additional_endpoints ?? [])].map((path) => `POST ${path}`).join(" · ")}
        </span>
      ),
    },
    {
      key: "category",
      tooltipKey: "provider_catalog_category",
      label: "Category",
      sortValue: (s) => s.category,
      cellClassName: "text-slate-600 whitespace-nowrap",
      render: (s) => s.category,
    },
    {
      key: "support",
      tooltipKey: "provider_catalog_support",
      label: "Provider Support",
      sortValue: (s) => s.support,
      render: (s) => {
        const meta = SUPPORT_STYLES[s.support] ?? SUPPORT_STYLES.unsupported;
        return (
          <span
            className={`inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 text-[10px] font-medium ${meta.cls}`}
          >
            {meta.label}
          </span>
        );
      },
    },
    {
      key: "status",
      tooltipKey: "provider_catalog_status",
      label: "Capture Status",
      sortValue: (s) => (s.status === "capturing" ? s.observed_count : s.status === "not_seen" ? 0 : -1),
      searchValue: (s) => `${s.status} ${s.observed_count}`,
      render: (s) => {
        if (s.status === "unsupported") {
          return <span className="text-[11px] text-slate-400">Not emitted</span>;
        }
        if (s.status === "capturing") {
          return (
            <div>
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                Seen ({formatNumber(s.observed_count)})
              </span>
              {s.last_seen_at && (
                <div className="mt-0.5 text-[10px] text-slate-400">
                  Last {formatRelativeTime(s.last_seen_at)}
                </div>
              )}
            </div>
          );
        }
        return (
          <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700">
            <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
            No data in range
          </span>
        );
      },
    },
    {
      key: "metis_views",
      tooltipKey: "provider_catalog_views",
      label: "Where in Metis",
      sortValue: (s) => s.metis_views.map((v) => v.label).join(", "),
      render: (s) => (
        <div className="flex flex-wrap gap-1">
          {s.metis_views.map((v) => (
            s.status === "capturing" ? <button
              key={v.tab}
              type="button"
              onClick={() => onOpenView(v.tab, s)}
              className="inline-flex items-center gap-0.5 rounded-md border border-indigo-200 bg-indigo-50/60 px-2 py-0.5 text-[10px] font-medium text-indigo-700 hover:bg-indigo-100"
            >
              {v.label}
              <ArrowUpRight className="h-2.5 w-2.5" aria-hidden="true" />
            </button> : (
              <span key={v.tab} className="rounded-md border border-slate-200 px-2 py-0.5 text-[10px] text-slate-500">
                {v.label}
              </span>
            )
          ))}
        </div>
      ),
    },
  ];
}

export function providerSignalKey(signal: ProviderSignal): string {
  return `${signal.endpoint}-${signal.signal_name}`;
}

export function providerObservationKey(row: ProviderSchemaObservation): string {
  return JSON.stringify([row.signal, row.item_name, row.status, row.temporality, row.unit, row.point_kind]);
}

export function ProviderObservationsTable<T extends ProviderSchemaObservation>({ rows, extraColumns = [], rowKey }: {
  rows: T[];
  extraColumns?: Column<T>[];
  rowKey: (row: T) => string;
}) {
  return <DataTable title="Observed OpenTelemetry Signals" titleTooltipKey="provider_otlp_schema"
    rows={rows} columns={[...extraColumns, ...schemaColumns]} rowKey={rowKey}
    defaultSortKey="last_seen" defaultSortDir="desc" searchPlaceholder="Search instruments and status…"
    emptyMessage="No receiver observations recorded yet." />;
}
