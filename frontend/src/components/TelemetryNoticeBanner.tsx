import { useState } from "react";
import { Eye, ShieldCheck, X } from "lucide-react";
import { api, type UsageTelemetryStatus } from "../lib/api";
import { AlertBanner, Button } from "./ui";
import { TelemetryPayloadModal } from "./UsageTelemetrySettings";

export function TelemetryNoticeBanner({
  status,
  onStatusChange,
}: {
  status: UsageTelemetryStatus | null;
  onStatusChange: (next: UsageTelemetryStatus) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);

  if (!status || !status.show_notice_banner) {
    return previewOpen ? (
      <TelemetryPayloadModal open={previewOpen} onClose={() => setPreviewOpen(false)} />
    ) : null;
  }

  async function handleAction(payload: { enabled?: boolean; dismiss_prompt: boolean }) {
    if (busy) return;
    setBusy(true);
    try {
      const updated = await api.updateUsageTelemetry(payload);
      onStatusChange(updated);
    } catch {
      // Keep non-intrusive; admin can always adjust in Application Settings.
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="mb-4">
        <AlertBanner
          variant="indigo"
          icon={<ShieldCheck className="h-4 w-4" aria-hidden="true" />}
          title="Anonymous product telemetry is enabled"
          action={
            <button
              type="button"
              disabled={busy}
              onClick={() => handleAction({ dismiss_prompt: true })}
              aria-label="Dismiss telemetry notice"
              className="rounded p-1 opacity-70 hover:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          }
        >
          <p className="leading-relaxed">
            Metis sends anonymous instance counts and feature milestones to help improve the project—never
            prompts, user IDs, workspace names, API keys, or IPs. You can opt out here or anytime in{" "}
            <span className="font-medium">Application Settings → Workspace</span>.
          </p>
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <Button
              variant="primary"
              disabled={busy}
              onClick={() => handleAction({ dismiss_prompt: true })}
            >
              Got it
            </Button>
            <Button disabled={busy} onClick={() => setPreviewOpen(true)}>
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              Preview payload
            </Button>
            <Button
              disabled={busy}
              onClick={() => handleAction({ enabled: false, dismiss_prompt: true })}
            >
              Disable telemetry
            </Button>
          </div>
        </AlertBanner>
      </div>
      <TelemetryPayloadModal open={previewOpen} onClose={() => setPreviewOpen(false)} />
    </>
  );
}
