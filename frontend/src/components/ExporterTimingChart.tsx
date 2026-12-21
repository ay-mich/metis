import { useState } from "react";
import { getAgentLabel } from "../lib/agents";
import type { ExporterMetricRow } from "../lib/api";
import { exporterMetricLabel } from "./ExporterMetricsTable";
import { ChartPagination, EXPORTER_CHART_PAGE_SIZE } from "./ChartPagination";
import { InsightBars } from "./InsightBars";
import { InfoTooltip, settingsControlClass } from "./ui";

export function ExporterTimingChart({ id, rows, title }: { id: string; rows: ExporterMetricRow[]; title: string }) {
  const [selection, setSelection] = useState("");
  const [page, setPage] = useState(0);
  const instruments = new Map<string, { label: string; rows: ExporterMetricRow[] }>();
  for (const row of rows) {
    if (!row.samples) continue;
    const key = JSON.stringify([row.agent_type, row.metric_name, row.source_metric]);
    const entry = instruments.get(key);
    if (entry) entry.rows.push(row);
    else instruments.set(key, {
      label: `${exporterMetricLabel(row.metric_name)} · ${getAgentLabel(row.agent_type)}`,
      rows: [row],
    });
  }
  const defaultInstrument = Array.from(instruments).find(([, entry]) =>
    entry.rows.some((row) => row.p50_upper_ms != null || row.p95_upper_ms != null));
  const selected = instruments.has(selection) ? selection : defaultInstrument?.[0] ?? instruments.keys().next().value ?? "";
  const instrument = instruments.get(selected);
  const samples = instrument?.rows ?? [];
  const labelCounts = new Map<string, number>();
  for (const { label } of instruments.values()) {
    labelCounts.set(label, (labelCounts.get(label) ?? 0) + 1);
  }
  const finite = samples.filter((row) => row.p50_upper_ms != null || row.p95_upper_ms != null)
    .sort((a, b) => b.samples - a.samples);
  const currentPage = Math.max(0, Math.min(page, Math.ceil(finite.length / EXPORTER_CHART_PAGE_SIZE) - 1));
  const offset = currentPage * EXPORTER_CHART_PAGE_SIZE;
  const chartRows = finite.slice(offset, offset + EXPORTER_CHART_PAGE_SIZE).map((row) => ({
      label: row.model === "unknown" ? "Model unspecified" : row.model,
      detail: `${row.samples.toLocaleString()} ${row.samples === 1 ? "sample" : "samples"}`,
      p50: row.p50_upper_ms,
      p95: row.p95_upper_ms,
    }));

  return <InsightBars id={id} title={title} tooltipKey="exporter_timing_chart" unit="ms" rows={chartRows}
    className="scroll-mt-6"
    exportFilename={`${id}-chart`}
    exportCsv={() => ({
      headers: ["Model", "Source Metric", "Samples", "P50 Upper Bound (ms)", "P95 Upper Bound (ms)"],
      rows: finite.map((row) => [
        row.model === "unknown" ? "Model unspecified" : row.model,
        row.source_metric,
        row.samples,
        row.p50_upper_ms,
        row.p95_upper_ms,
      ]),
    })}
    emptyMessage={samples.length ? "The exporter supplied no finite percentile bounds for this instrument." : "No exporter timing samples in this date range."}
    series={[{ key: "p50", label: "P50 upper bound", color: "sky" }, { key: "p95", label: "P95 upper bound", color: "indigo" }]}
    control={instrument && <div className="flex min-w-0 flex-wrap items-center gap-2">
      <div className="flex min-w-0 max-w-full items-center gap-1.5">
      {instruments.size > 1 ? <div className="w-56 max-w-full">
        <select aria-label="Timing instrument" value={selected}
          onChange={(event) => { setSelection(event.target.value); setPage(0); }}
          title={`${instrument.label} · ${instrument.rows[0].source_metric}`} className={`${settingsControlClass} truncate`}>
          {Array.from(instruments, ([key, entry]) => <option key={key} value={key} title={entry.rows[0].source_metric}>
            {labelCounts.get(entry.label) === 1 ? entry.label : `${entry.label} · ${entry.rows[0].source_metric}`}
          </option>)}
        </select>
      </div> : <span className="text-[11px] text-slate-500" title={instrument.rows[0].source_metric}>{instrument.label}</span>}
      <InfoTooltip tooltipKey="exporter_timing_instrument" />
      </div>
      <ChartPagination page={currentPage} total={finite.length} onChange={setPage} />
    </div>} />;
}
