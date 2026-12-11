import { useEffect, useRef, useState } from "react";
import { Eye, X } from "lucide-react";
import {
  api,
  type UsageTelemetryStatus,
  type UsageTelemetryPreviewResponse,
} from "../lib/api";
import { formatDateTime, useAppSettings } from "../lib/localization";
import { useReportRefresh } from "../lib/useAnalyticsData";
import { AlertBanner, Button, InfoTooltip, SettingsRow, SettingsSection } from "./ui";

const LOCK_REASON_LABELS: Record<NonNullable<UsageTelemetryStatus["env_locked_reason"]>, string> = {
  do_not_track: "Locked off by DO_NOT_TRACK=1.",
  ci: "Locked off in CI environments.",
  pytest: "Locked off during test runs.",
  unconfigured: "Locked off because telemetry endpoint or key is empty.",
  env_disabled: "Locked off by METIS_TELEMETRY_ENABLED=false.",
  env_enabled: "Locked on by METIS_TELEMETRY_ENABLED=true.",
};

export function TelemetryPayloadModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<UsageTelemetryPreviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api
      .usageTelemetryPreview(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setPreview(res);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setError("Could not load telemetry payload preview.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [open]);

  if (!open) return null;

  return (
    <dialog
      ref={dialogRef}
      onClose={onClose}
      onClick={(event) => {
        if (event.target === dialogRef.current) onClose();
      }}
      aria-labelledby="telemetry-preview-title"
      className="m-auto w-full max-w-2xl rounded-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-2xl backdrop:bg-slate-950/50"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
        <div>
          <h3 id="telemetry-preview-title" className="text-sm font-semibold text-slate-900">
            Exact Usage Telemetry Payload
          </h3>
          <p className="mt-0.5 text-[11px] text-slate-500">
            Generated directly from the server-side heartbeat builder. Demo workspaces, PII, and content are excluded.
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close telemetry payload preview"
          className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-2 focus-visible:outline-indigo-600"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
      <div className="space-y-3 p-5 text-xs">
        {loading && <p role="status" className="text-slate-500">Generating preview…</p>}
        {error && (
          <AlertBanner variant="rose">
            <span role="alert">{error}</span>
          </AlertBanner>
        )}
        {!loading && !error && preview && (
          <>
            <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
              <span className="font-medium text-slate-800">Endpoint:</span>{" "}
              <code className="font-mono text-slate-800">{preview.endpoint || "Unconfigured"}</code>
            </div>
            <pre className="max-h-96 overflow-auto rounded-lg border border-slate-200 bg-slate-950 p-3.5 font-mono text-[11px] leading-relaxed text-slate-100">
              {JSON.stringify(preview.payload, null, 2)}
            </pre>
          </>
        )}
      </div>
      <div className="flex justify-end border-t border-slate-200 px-5 py-3">
        <Button onClick={onClose}>Close</Button>
      </div>
    </dialog>
  );
}

export function UsageTelemetrySettings({
  onTelemetryChanged,
}: {
  onTelemetryChanged?: (status: UsageTelemetryStatus) => void;
}) {
  const appSettings = useAppSettings();
  const reportRefresh = useReportRefresh();
  const [status, setStatus] = useState<UsageTelemetryStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [notice, setNotice] = useState<{ kind: "saved" | "error"; message: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setNotice(null);
    api
      .usageTelemetry(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setStatus(res);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setNotice({ kind: "error", message: "Could not load anonymous telemetry settings." });
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [reportRefresh]);

  if (!loading && status && !status.can_manage) {
    return null;
  }

  async function handleToggle(nextEnabled: boolean) {
    if (!status || status.env_locked || saving) return;
    setSaving(true);
    setNotice(null);
    try {
      const updated = await api.updateUsageTelemetry({ enabled: nextEnabled, dismiss_prompt: true });
      setStatus(updated);
      onTelemetryChanged?.(updated);
      setNotice({
        kind: "saved",
        message: updated.effective_enabled
          ? "Anonymous usage telemetry enabled."
          : "Anonymous usage telemetry disabled.",
      });
    } catch {
      setNotice({ kind: "error", message: "Could not update anonymous usage telemetry setting." });
    } finally {
      setSaving(false);
    }
  }

  const lockNote =
    status?.env_locked && status.env_locked_reason
      ? LOCK_REASON_LABELS[status.env_locked_reason]
      : undefined;

  return (
    <>
      <SettingsSection
        title="Anonymous Product Telemetry"
        description="Helps improve Metis with coarse adoption milestones and daily aggregate counts. Prompts, user IDs, emails, workspace names, API keys, and IPs are never collected."
        tooltipKey="usage_telemetry"
      >
        {loading ? (
          <p className="text-xs text-slate-500">Loading telemetry settings…</p>
        ) : !status ? (
          <AlertBanner variant="rose">
            <span role="alert">Could not load anonymous telemetry settings.</span>
          </AlertBanner>
        ) : (
          <div className="divide-y divide-slate-100">
            <SettingsRow
              label="Share anonymous usage telemetry"
              htmlFor="settings-usage-telemetry-toggle"
              description={lockNote}
              tooltipKey="usage_telemetry_toggle"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <label
                  htmlFor="settings-usage-telemetry-toggle"
                  className="inline-flex cursor-pointer items-center gap-2.5 text-xs font-medium text-slate-800"
                >
                  <input
                    id="settings-usage-telemetry-toggle"
                    type="checkbox"
                    checked={status.effective_enabled}
                    disabled={status.env_locked || saving}
                    onChange={(event) => handleToggle(event.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
                  />
                  <span>{status.effective_enabled ? "Enabled (default opt-out)" : "Disabled"}</span>
                </label>
                <div className="flex items-center gap-1.5">
                  <Button
                    onClick={() => setPreviewOpen(true)}
                    disabled={!status.can_manage}
                  >
                    <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                    Preview Payload
                  </Button>
                  <InfoTooltip tooltipKey="usage_telemetry_preview" />
                </div>
              </div>
            </SettingsRow>
            <SettingsRow
              label="Anonymous instance ID"
              htmlFor="settings-usage-telemetry-id"
              tooltipKey="usage_telemetry_instance_id"
            >
              <div
                id="settings-usage-telemetry-id"
                className="font-mono text-xs tabular-nums text-slate-700"
              >
                {status.instance_id ?? "Not generated"}
              </div>
            </SettingsRow>
            <SettingsRow label="Last daily heartbeat" htmlFor="settings-usage-telemetry-heartbeat">
              <div
                id="settings-usage-telemetry-heartbeat"
                className="text-xs tabular-nums text-slate-600"
              >
                {status.last_heartbeat_at
                  ? formatDateTime(status.last_heartbeat_at, appSettings, true)
                  : "Not sent yet"}
              </div>
            </SettingsRow>
          </div>
        )}
        {notice?.kind === "error" && (
          <AlertBanner variant="rose">
            <span role="alert">{notice.message}</span>
          </AlertBanner>
        )}
        {notice?.kind === "saved" && (
          <p role="status" className="text-xs font-medium text-emerald-700">
            {notice.message}
          </p>
        )}
      </SettingsSection>

      <TelemetryPayloadModal open={previewOpen} onClose={() => setPreviewOpen(false)} />
    </>
  );
}
