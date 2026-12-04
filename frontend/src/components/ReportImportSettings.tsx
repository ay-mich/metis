import { useId, useState, type FormEvent } from "react";
import { api, type ReportImportDataset } from "../lib/api";
import { Button, InfoTooltip, SettingsSection, settingsControlClass } from "./ui";

const samples = {
  billing: [{ day: "2026-11-01", source: "openrouter", measure: "billed", unit: "USD", amount: "0.42" }],
  adoption: [{ day: "2026-11-01", source: "copilot_usage", measure: "active_users", amount: 12 }],
  delivery: [
    { kind: "pull_request", reference: "repo/123", occurred_at: "2026-11-01T02:00:00Z", agent_type: "github_copilot",
      reviewed_at: "2026-11-01T04:00:00Z", merged_at: "2026-11-01T06:00:00Z", first_ci_passed: true },
    { kind: "deployment", reference: "repo/deploy-456", occurred_at: "2026-11-02T01:00:00Z",
      commit_at: "2026-11-01T06:00:00Z", failed: false, rework: false },
  ],
} as const;

export function ReportImportSettings() {
  const datasetId = useId();
  const fileId = useId();
  const [dataset, setDataset] = useState<ReportImportDataset>("billing");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ message: string; error: boolean } | null>(null);

  async function importReport(event: FormEvent) {
    event.preventDefault();
    if (!file || busy) return;
    if (file.size > 1024 * 1024) {
      setFeedback({ message: "Choose a JSON file of 1 MiB or smaller.", error: true });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.importProviderReport(dataset, file);
      setFeedback({ message: `${result.changed.toLocaleString()} of ${result.processed.toLocaleString()} records changed.`, error: false });
    } catch (error) {
      setFeedback({ message: error instanceof Error ? error.message : "Unable to import this report.", error: true });
    } finally {
      setBusy(false);
    }
  }

  return <SettingsSection title="Import Provider & Delivery Reports" description="Upload normalized JSON records for Spend, Adoption, or Productivity.">
    <form onSubmit={importReport} className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1 text-sm">
          <span className="flex items-center gap-1"><label htmlFor={datasetId}>Report type</label> <InfoTooltip tooltipKey="provider_import_dataset" /></span>
          <select id={datasetId} className={settingsControlClass} value={dataset} disabled={busy} onChange={(event) => {
            setDataset(event.target.value as ReportImportDataset);
            setFeedback(null);
          }}>
            <option value="billing">Billing & credits</option>
            <option value="adoption">Provider adoption</option>
            <option value="delivery">PRs & deployments</option>
          </select>
        </div>
        <div className="space-y-1 text-sm">
          <span className="flex items-center gap-1"><label htmlFor={fileId}>JSON file</label> <InfoTooltip tooltipKey="provider_import_file" /></span>
          <input id={fileId} type="file" accept=".json,application/json" className="block max-w-full text-sm" disabled={busy}
            onChange={(event) => { setFile(event.target.files?.[0] ?? null); setFeedback(null); }} />
        </div>
        <Button type="submit" variant="primary" disabled={!file || busy}>{busy ? "Importing…" : "Import Report"}</Button>
      </div>
      <details className="text-xs text-slate-600">
        <summary className="cursor-pointer font-medium">Format and example</summary>
        <p className="mt-2">
          {dataset === "billing"
            ? "Sources: openai_api, codex_workspace, copilot_billing, openrouter, google_cloud. Use billed or estimated for currency and consumed for credits or aiu."
            : dataset === "adoption"
              ? "Sources: copilot_usage, gemini_code_assist, codex_workspace. Measures: active_users, assigned_seats, suggestions, accepted_suggestions, accepted_lines, requests."
              : "Use a stable reference per PR or production deployment. Set agent_type only for explicitly attributed records. Follow-up timestamps and outcomes are optional."}
          {" Add team_name only when the record belongs to an existing team."}
        </p>
        <pre className="mt-2 overflow-x-auto rounded-md bg-slate-50 p-3">{JSON.stringify(samples[dataset], null, 2)}</pre>
      </details>
      {feedback && <p role={feedback.error ? "alert" : "status"} className={feedback.error ? "text-sm text-rose-700" : "text-sm text-emerald-700"}>{feedback.message}</p>}
    </form>
  </SettingsSection>;
}
