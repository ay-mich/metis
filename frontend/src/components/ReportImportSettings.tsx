import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import {
  ApiError,
  api,
  type ReportImportBatchSummary,
  type ReportImportDataset,
  type ReportImportFieldError,
  type ReportImportSummaryResponse,
} from "../lib/api";
import { ImportedReportBatches } from "./ImportedReports";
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

function formatFieldError(err: ReportImportFieldError): string {
  const location =
    err.row !== null && err.field
      ? `Row ${err.row + 1} (index ${err.row}) · ${err.field}`
      : err.row !== null
        ? `Row ${err.row + 1} (index ${err.row})`
        : err.field
          ? `Field ${err.field}`
          : "Payload";
  return `${location}: ${err.message}`;
}

export function ReportImportSettings() {
  const datasetId = useId();
  const fileId = useId();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dataset, setDataset] = useState<ReportImportDataset>("billing");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{
    message: string;
    error: boolean;
    details?: ReportImportFieldError[];
  } | null>(null);
  const [summary, setSummary] = useState<ReportImportSummaryResponse | null>(null);
  const [loadingBatches, setLoadingBatches] = useState(true);
  const [batchesError, setBatchesError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const refreshBatches = useCallback(() => {
    setReloadTick((t) => t + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingBatches(true);
    setBatchesError(null);
    api
      .reportImportSummary(dataset, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setSummary(res);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) {
          setSummary(null);
          setBatchesError(err instanceof Error ? err.message : "Unable to load imported batches.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingBatches(false);
      });
    return () => controller.abort();
  }, [dataset, reloadTick]);

  async function importReport(event: FormEvent) {
    event.preventDefault();
    if (!file || busy) return;
    if (file.size > 1024 * 1024) {
      setFeedback({ message: "Choose a JSON or CSV file of 1 MiB or smaller.", error: true });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.importProviderReport(dataset, file);
      setFeedback({
        message: `${result.changed.toLocaleString()} of ${result.processed.toLocaleString()} records changed.`,
        error: false,
      });
      setFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      refreshBatches();
    } catch (error) {
      setFeedback({
        message: error instanceof Error ? error.message : "Unable to import this report.",
        error: true,
        details: error instanceof ApiError ? error.errors : undefined,
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteBatch(batch: ReportImportBatchSummary) {
    if (busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.deleteReportImport(dataset, {
        day: batch.day,
        ...(dataset === "delivery" ? { kind: batch.kind ?? batch.source } : { source: batch.source }),
        agent_type: batch.agent_type,
        team_name: batch.team_name,
      });
      setFeedback({
        message: `Removed ${result.deleted.toLocaleString()} ${dataset} report ${result.deleted === 1 ? "record" : "records"}.`,
        error: false,
      });
      refreshBatches();
    } catch (error) {
      setFeedback({
        message: error instanceof Error ? error.message : "Unable to remove imported batch.",
        error: true,
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleClearAll() {
    if (busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.deleteReportImport(dataset);
      setFeedback({
        message: `Cleared ${result.deleted.toLocaleString()} ${dataset} report ${result.deleted === 1 ? "record" : "records"}.`,
        error: false,
      });
      refreshBatches();
    } catch (error) {
      setFeedback({
        message: error instanceof Error ? error.message : "Unable to clear imported reports.",
        error: true,
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-5">
      <SettingsSection
        title="Import Provider & Delivery Reports"
        description="Upload normalized JSON or CSV records for Spend, Adoption, or Productivity."
      >
        <form onSubmit={importReport} className="space-y-3">
          <div className="flex flex-wrap items-end gap-3">
            <div className="space-y-1 text-sm">
              <span className="flex items-center gap-1">
                <label htmlFor={datasetId}>Report type</label>
                <InfoTooltip tooltipKey="provider_import_dataset" />
              </span>
              <select
                id={datasetId}
                className={settingsControlClass}
                value={dataset}
                disabled={busy}
                onChange={(event) => {
                  setDataset(event.target.value as ReportImportDataset);
                  setFeedback(null);
                }}
              >
                <option value="billing">Billing & credits</option>
                <option value="adoption">Provider adoption</option>
                <option value="delivery">PRs & deployments</option>
              </select>
            </div>
            <div className="space-y-1 text-sm">
              <span className="flex items-center gap-1">
                <label htmlFor={fileId}>JSON or CSV file</label>
                <InfoTooltip tooltipKey="provider_import_file" />
              </span>
              <input
                ref={fileInputRef}
                id={fileId}
                type="file"
                accept=".json,.csv,application/json,text/csv"
                className="block max-w-full text-sm"
                disabled={busy}
                onChange={(event) => {
                  setFile(event.target.files?.[0] ?? null);
                  setFeedback(null);
                }}
              />
            </div>
            <Button type="submit" variant="primary" disabled={!file || busy}>
              {busy ? "Working…" : "Import Report"}
            </Button>
          </div>
          <details className="text-xs text-slate-600">
            <summary className="cursor-pointer font-medium">Format and example</summary>
            <p className="mt-2">
              {dataset === "billing"
                ? "Sources: openai_api, codex_workspace, copilot_billing, openrouter, google_cloud. Use billed or estimated for currency and consumed for credits or aiu."
                : dataset === "adoption"
                  ? "Sources: copilot_usage, gemini_code_assist, codex_workspace. Measures: active_users, assigned_seats, suggestions, accepted_suggestions, accepted_lines, requests."
                  : "Use a stable reference per PR or production deployment. Set agent_type only for explicitly attributed records. Follow-up timestamps and outcomes are optional."}
              {" Add team_name only when the record belongs to an existing team. CSV headers match the JSON keys."}
            </p>
            <pre className="mt-2 overflow-x-auto rounded-md bg-slate-50 p-3">
              {JSON.stringify(samples[dataset], null, 2)}
            </pre>
          </details>
          {feedback && (
            <div
              role={feedback.error ? "alert" : "status"}
              className={feedback.error ? "space-y-1.5 text-sm text-rose-700" : "text-sm text-emerald-700"}
            >
              <p>{feedback.message}</p>
              {feedback.error && feedback.details && feedback.details.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-5 text-xs text-rose-700">
                  {feedback.details.map((item, idx) => (
                    <li key={`${item.row ?? "payload"}-${item.field ?? "none"}-${idx}`}>
                      {formatFieldError(item)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </form>
      </SettingsSection>

      <ImportedReportBatches
        dataset={dataset}
        batches={summary?.batches ?? []}
        totalRows={summary?.total_rows ?? 0}
        loading={loadingBatches}
        error={batchesError}
        busy={busy}
        onRetry={refreshBatches}
        onDeleteBatch={(batch) => void handleDeleteBatch(batch)}
        onClearAll={() => void handleClearAll()}
      />
    </div>
  );
}
