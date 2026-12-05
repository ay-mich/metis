import { useCallback, useState, type FormEvent } from "react";
import { Download } from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { AlertBanner, Button, InfoTooltip, SettingsRow, SettingsSection, settingsControlClass } from "../components/ui";
import { formatDateRangeLabel } from "../components/DateRangePicker";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import { api, type AdoptionInterval, type ReportSection } from "../lib/api";
import { downloadBlob } from "../lib/csv";
import { useAppSettings } from "../lib/localization";
import type { RouteState } from "../lib/router";
import { useAnalyticsData } from "../lib/useAnalyticsData";

export function ReportExportPage({ route }: { route: RouteState }) {
  const { timezone } = useAppSettings();
  const [sections, setSections] = useState<Set<ReportSection>>(() =>
    new Set(route.exportReport ? [route.exportReport] : [])
  );
  const [interval, setInterval] = useState<AdoptionInterval>(
    route.adoptionInterval ?? "week"
  );
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState(false);
  const loadCatalog = useCallback((signal: AbortSignal) => api.reportExportCatalog(signal), [route.workspace]);
  const { data: catalog, loading, failed, retry } = useAnalyticsData(loadCatalog);
  const reports = catalog?.reports.filter((report) => !report.requires_developer || route.exportDeveloper) ?? [];
  const selectedReports = reports.filter(({ id }) => sections.has(id)).map(({ id }) => id);

  async function download(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedReports.length || loading) return;
    setDownloading(true);
    setError(false);
    try {
      const bundle = await api.exportReports({
        sections: selectedReports,
        days: route.days,
        start_date: route.startDate || undefined,
        end_date: route.endDate || undefined,
        team: route.teams.join(",") || undefined,
        agent: route.agents.join(",") || undefined,
        adoption_interval: interval,
        developer_id: route.exportDeveloper,
      });
      downloadBlob(bundle, `metis-${route.workspace}-reports.zip`);
    } catch {
      setError(true);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <form onSubmit={download} className="space-y-4">
      <SettingsSection title="Data exports" tooltipKey="report_exports"
        description="Choose one or more reports. Metas downloads their CSV files together in a ZIP archive.">
        <dl className="grid gap-x-5 gap-y-2 rounded-lg bg-slate-50 p-3 text-xs sm:grid-cols-2">
          <div><dt className="text-slate-500">Workspace</dt><dd className="font-medium text-slate-800">{route.workspace === "demo" ? "Demo" : "Live"}</dd></div>
          <div><dt className="text-slate-500">Date range</dt><dd className="font-medium text-slate-800">{formatDateRangeLabel(route)} · {timezone}</dd></div>
          {route.teams.length > 0 && (
            <div><dt className="text-slate-500">Teams</dt><dd className="font-medium text-slate-800">{route.teams.join(", ")}</dd></div>
          )}
          {route.agents.length > 0 && (
            <div>
              <dt className="text-slate-500">Providers</dt>
              <dd className="font-medium text-slate-800">
                {route.agents.map((id) => (isAgentId(id) ? AGENT_BY_ID[id].name : id)).join(", ")}
              </dd>
            </div>
          )}
        </dl>
        <p className="text-xs text-slate-600">Use the header filters to change the export. Changes uses the date filter. Monetary amounts are exported in USD.</p>
        {loading && !catalog && <p role="status" className="text-xs text-slate-600">Loading available reports…</p>}
        {failed && <AnalyticsError retry={retry}>Could not load the available reports.</AnalyticsError>}
        {reports.length > 0 && !failed && (
          <fieldset disabled={downloading || loading} className="space-y-2">
            <legend className="mb-1 text-xs font-semibold text-slate-800">Reports</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {reports.map(({ id, label, description }) => (
                <label key={id} className="flex items-start gap-2 rounded-lg border border-slate-200 p-2.5 text-xs text-slate-800 hover:bg-slate-50">
                  <input type="checkbox" checked={sections.has(id)} className="h-4 w-4 shrink-0 accent-indigo-600"
                    onChange={(event) => {
                      const next = new Set(sections);
                      if (event.target.checked) next.add(id);
                      else next.delete(id);
                      setSections(next);
                    }} />
                  <span>
                    {label}
                    {description && <span className="mt-0.5 block text-slate-500">{description}</span>}
                  </span>
                </label>
              ))}
            </div>
            <div className="flex items-center gap-1.5">
              <Button onClick={() => setSections(new Set(reports.map(({ id }) => id)))}>Select all reports</Button>
              <InfoTooltip tooltipKey="report_export_selection" />
            </div>
          </fieldset>
        )}
        {selectedReports.includes("adoption") && (
          <SettingsRow label="Adoption interval" htmlFor="export-interval" tooltipKey="adoption_interval">
            <select id="export-interval" value={interval} disabled={downloading} className={settingsControlClass}
              onChange={(event) => setInterval(event.target.value as AdoptionInterval)}>
              <option value="day">Daily</option>
              <option value="week">Weekly</option>
              <option value="month">Monthly</option>
            </select>
          </SettingsRow>
        )}
        {error && (
          <AlertBanner variant="rose">
            <span role="alert">Could not export the selected reports. Try downloading them again.</span>
          </AlertBanner>
        )}
        <Button type="submit" variant="primary" disabled={downloading || loading || selectedReports.length === 0}>
          <Download className="h-3.5 w-3.5" aria-hidden="true" />
          {downloading ? "Preparing reports…" : "Download CSV bundle"}
        </Button>
      </SettingsSection>
    </form>
  );
}
