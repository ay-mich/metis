import { useState } from "react";
import {
  Building2,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  Eye,
  HardDrive,
  ShieldCheck,
  Terminal,
  Trash2,
} from "lucide-react";
import { AGENT_BY_ID, type AgentId } from "../lib/agents";
import type { PrivacyMode } from "../lib/api";
import { downloadBlob } from "../lib/csv";
import { loadVerifiedInstaller, type VerifiedInstaller } from "./AgentInstallCard";
import { AlertBanner, InfoTooltip } from "./ui";

interface Props {
  publicUrl: string;
  enabledAgents: AgentId[];
  privacyMode: PrivacyMode;
  hasUnsavedSelection?: boolean;
}

export function WorkspaceInstallCard({
  publicUrl,
  enabledAgents,
  privacyMode,
  hasUnsavedSelection = false,
}: Props) {
  const [mode, setMode] = useState<"quick" | "mdm">("quick");
  const [deliveryMode, setDeliveryMode] = useState<"direct" | "collector">("direct");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [showUninstall, setShowUninstall] = useState(false);
  const [showScript, setShowScript] = useState(false);
  const [installer, setInstaller] = useState<VerifiedInstaller | null>(null);
  const [scriptError, setScriptError] = useState<string | null>(null);
  const [loadingScript, setLoadingScript] = useState(false);
  const [downloadingScript, setDownloadingScript] = useState(false);

  const localAgents = enabledAgents.filter((id) => AGENT_BY_ID[id]?.supportsInstallerScript);
  const normalizedUrl = publicUrl.replace(/\/$/, "");
  const isCollectorMode = deliveryMode === "collector";
  const collectorFlag = isCollectorMode ? " --collector" : "";
  const quickCmd = `cd ~/Downloads && bash ./install-metis.sh${collectorFlag}`;
  const mdmCmd = `METIS_KEY="<your-ingest-key>" METIS_URL="${normalizedUrl}" bash ./install-metis.sh --mdm${collectorFlag}`;
  const uninstallCmd =
    mode === "mdm"
      ? `bash ./install-metis.sh --mdm${collectorFlag} --uninstall`
      : `cd ~/Downloads && bash ./install-metis.sh${collectorFlag} --uninstall`;
  const collectorInstallCliCmd = `uv tool install "git+https://github.com/ay-mich/metis.git#subdirectory=backend"`;
  const collectorDiagCmd = `metis collector status\nmetis collector diagnostics`;

  const copyText = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 1500);
    } catch {
      setCopiedId(null);
    }
  };

  const handleToggleScript = async () => {
    const next = !showScript;
    setShowScript(next);
    if (next && !installer && !loadingScript) {
      setLoadingScript(true);
      setScriptError(null);
      try {
        setInstaller(await loadVerifiedInstaller());
      } catch {
        setScriptError("Could not verify the installer. Open Metis over HTTPS or on localhost.");
      } finally {
        setLoadingScript(false);
      }
    }
  };

  const handleDownloadInstaller = async () => {
    setScriptError(null);
    let verified = installer;
    if (!verified) {
      setDownloadingScript(true);
      try {
        verified = await loadVerifiedInstaller();
        setInstaller(verified);
      } catch {
        setScriptError("Could not verify the installer. Open Metis over HTTPS or on localhost.");
        return;
      } finally {
        setDownloadingScript(false);
      }
    }
    downloadBlob(new Blob([verified.text], { type: "text/x-shellscript" }), "install-metis.sh");
  };

  const isFullCapture = privacyMode === "full_capture";

  return (
    <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      {/* Mode Switcher + Synced Workspace Summary */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex rounded-lg bg-slate-100 p-1">
          <button
            type="button"
            onClick={() => setMode("quick")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
              mode === "quick"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Terminal className="h-3.5 w-3.5" aria-hidden="true" />
            Quick Install / Sync
          </button>
          <button
            type="button"
            onClick={() => setMode("mdm")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
              mode === "mdm"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Building2 className="h-3.5 w-3.5" aria-hidden="true" />
            MDM / Fleet Rollout
          </button>
        </div>

        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ring-1 ring-inset ${
            isFullCapture
              ? "bg-indigo-50 text-indigo-700 ring-indigo-200"
              : "bg-emerald-50 text-emerald-700 ring-emerald-200"
          }`}
        >
          {isFullCapture ? (
            <Eye className="h-3 w-3" aria-hidden="true" />
          ) : (
            <ShieldCheck className="h-3 w-3" aria-hidden="true" />
          )}
          {isFullCapture ? "Syncs content capture" : "Syncs metadata-only mode"}
        </span>
      </div>

      {/* Delivery Mode Toggle + Synced Local Agents Summary */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 text-xs font-medium text-slate-700">
            Delivery Mode
            <InfoTooltip tooltipKey="setup_collector_mode" />:
          </span>
          <div
            role="group"
            aria-label="Delivery Mode"
            className="inline-flex rounded-lg bg-slate-100 p-1"
          >
            <button
              type="button"
              aria-pressed={deliveryMode === "direct"}
              onClick={() => setDeliveryMode("direct")}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                deliveryMode === "direct"
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Direct
            </button>
            <button
              type="button"
              aria-pressed={deliveryMode === "collector"}
              onClick={() => setDeliveryMode("collector")}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                deliveryMode === "collector"
                  ? "bg-white text-slate-900 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
              Local Collector
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="inline-flex items-center gap-1 font-medium text-slate-700">
            Syncs local agents
            <InfoTooltip tooltipKey="setup_unified_sync" />:
          </span>
          {localAgents.length > 0 ? (
            localAgents.map((id) => (
              <span
                key={id}
                className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-800"
              >
                {AGENT_BY_ID[id].name}
              </span>
            ))
          ) : (
            <span className="text-slate-500">No local scriptable agents enabled</span>
          )}
        </div>
      </div>

      {isCollectorMode && (
        <AlertBanner
          variant="indigo"
          icon={<HardDrive className="h-4 w-4" aria-hidden="true" />}
          title="Local Collector (512 MB / 7-day encrypted disk buffer)"
        >
          <div className="space-y-2.5">
            <p>
              Runs a lightweight native daemon independently of Docker, queuing OTLP telemetry in
              an encrypted 512 MB / 7-day local disk buffer when offline and automatically
              backfilling once connectivity returns. Install the Metis CLI first (e.g. via{" "}
              <code className="rounded bg-indigo-100/70 px-1 py-0.5 font-mono text-[11px]">uv tool install</code>
              ). Setup checks the running service before changing agent settings. Collector mode always filters content before buffering.
            </p>
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium">1. Install Metis CLI</span>
                <button
                  type="button"
                  onClick={() => copyText("workspace-collector-cli", collectorInstallCliCmd)}
                  aria-label="Copy Metis CLI install command"
                  className="inline-flex items-center gap-1 font-medium text-indigo-700 hover:text-indigo-900"
                >
                  {copiedId === "workspace-collector-cli" ? (
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {copiedId === "workspace-collector-cli" ? "Copied" : "Copy"}
                </button>
              </div>
              <pre className="overflow-x-auto rounded-lg bg-slate-900 p-2.5 font-mono text-[11px] leading-relaxed text-slate-100">
                {collectorInstallCliCmd}
              </pre>
            </div>
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium">2. Collector diagnostics</span>
                <button
                  type="button"
                  onClick={() => copyText("workspace-collector-diag", collectorDiagCmd)}
                  aria-label="Copy collector diagnostics commands"
                  className="inline-flex items-center gap-1 font-medium text-indigo-700 hover:text-indigo-900"
                >
                  {copiedId === "workspace-collector-diag" ? (
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {copiedId === "workspace-collector-diag" ? "Copied" : "Copy"}
                </button>
              </div>
              <pre className="overflow-x-auto rounded-lg bg-slate-900 p-2.5 font-mono text-[11px] leading-relaxed text-slate-100">
                {collectorDiagCmd}
              </pre>
            </div>
            <p className="text-[11px]">
              Windows host? Download or run the{" "}
              <a
                href="/setup/install-collector.ps1"
                download="install-collector.ps1"
                className="font-medium underline hover:no-underline"
              >
                Windows PowerShell installer (/setup/install-collector.ps1)
              </a>
              .
            </p>
          </div>
        </AlertBanner>
      )}

      {hasUnsavedSelection && (
        <AlertBanner variant="amber" className="px-3.5 py-2.5 text-xs">
          You have unsaved changes in Step 1. Click <strong>Save Selection</strong> above before
          running the script so <code className="text-[11px]">install-metis.sh</code> syncs your new
          agent list.
        </AlertBanner>
      )}

      {mode === "quick" ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                One command configures every enabled agent on this machine
              </h3>
              <p className="text-xs text-slate-500">
                Download <code className="rounded bg-slate-100 px-1">install-metis.sh</code> once and
                paste your ingest key once. It fetches your workspace&apos;s active agents and privacy
                mode automatically, and clears Metis config from unchecked agents.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handleDownloadInstaller}
                disabled={downloadingScript}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                {downloadingScript ? "Downloading…" : "Download install-metis.sh"}
              </button>
              <button
                type="button"
                onClick={handleToggleScript}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {showScript ? "Hide script" : "Inspect script"}
              </button>
              <button
                type="button"
                onClick={() => copyText("workspace-quick-cmd", quickCmd)}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
              >
                {copiedId === "workspace-quick-cmd" ? (
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {copiedId === "workspace-quick-cmd" ? "Copied" : "Copy command"}
              </button>
            </div>
          </div>

          {scriptError && !showScript && (
            <p role="alert" className="text-xs text-rose-600">
              {scriptError}
            </p>
          )}

          <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3.5 text-[11px] leading-relaxed text-slate-100">
            {quickCmd}
          </pre>

          <p className="text-[11px] text-slate-500">
            Changed agents or privacy mode later? Just re-run{" "}
            <code className="rounded bg-slate-100 px-1">bash ./install-metis.sh{collectorFlag}</code>{" "}
            — no re-download required.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Deploy across managed devices (Jamf / Kandji / Intune / Ansible)
              </h3>
              <p className="text-xs text-slate-500">
                Distribute <code className="rounded bg-slate-100 px-1">install-metis.sh</code> via
                your MDM tool and inject <code className="rounded bg-slate-100 px-1">METIS_KEY</code>{" "}
                from your secret manager.
              </p>
            </div>
            <button
              type="button"
              onClick={handleDownloadInstaller}
              disabled={downloadingScript}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              {downloadingScript ? "Downloading…" : "Download install-metis.sh"}
            </button>
          </div>
          <div>
            <div className="mb-1.5 flex items-center justify-between text-xs">
              <span className="font-medium text-slate-700">
                Sync all workspace-enabled agents on managed hosts
              </span>
              <button
                type="button"
                onClick={() => copyText("workspace-mdm-cmd", mdmCmd)}
                className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
              >
                {copiedId === "workspace-mdm-cmd" ? (
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {copiedId === "workspace-mdm-cmd" ? "Copied" : "Copy"}
              </button>
            </div>
            <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
              {mdmCmd}
            </pre>
          </div>
        </div>
      )}

      {showScript && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <div className="mb-2 flex items-center justify-between text-xs">
            <span className="font-semibold text-slate-800">
              {installer ? `Installer ${installer.version}` : "Installer"}
            </span>
            <button
              type="button"
              disabled={!installer}
              onClick={() => {
                if (installer) {
                  downloadBlob(
                    new Blob([installer.text], { type: "text/x-shellscript" }),
                    "install-metis.sh"
                  );
                }
              }}
              className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Download .sh
            </button>
          </div>
          <pre className="max-h-56 overflow-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
            {loadingScript ? "Verifying installer…" : installer?.text ?? scriptError}
          </pre>
          {installer && (
            <p className="mt-2 break-all font-mono text-[10px] text-slate-500">
              SHA-256 {installer.checksum}
            </p>
          )}
        </div>
      )}

      {/* Collapsible One-Command Local Uninstall */}
      <div className="space-y-3 border-t border-slate-100 pt-3">
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => setShowUninstall((v) => !v)}
            className="inline-flex items-center gap-1 text-xs font-medium text-rose-600 hover:text-rose-800"
          >
            {showUninstall ? (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <Trash2 className="h-3 w-3" aria-hidden="true" />
            Uninstall all local Metis config
          </button>
          <InfoTooltip tooltipKey="setup_unified_uninstall" />
        </div>

        {showUninstall && (
          <AlertBanner variant="rose" className="p-3.5">
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <span className="text-xs font-semibold">
                Remove local Metis telemetry across all coding agents{" "}
                {mode === "mdm" ? "(MDM / system-wide)" : "(this machine)"}
              </span>
              <button
                type="button"
                onClick={() => copyText("workspace-uninstall-cmd", uninstallCmd)}
                className="inline-flex items-center gap-1 text-xs font-medium text-rose-700 hover:text-rose-900"
              >
                {copiedId === "workspace-uninstall-cmd" ? (
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {copiedId === "workspace-uninstall-cmd" ? "Copied" : "Copy"}
              </button>
            </div>
            <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
              {uninstallCmd}
            </pre>
            <p className="mt-2 text-[11px] opacity-85">
              Strips only Metis keys, hooks, and shell blocks from local config files while keeping
              your provider settings and Orca hooks intact. No ingest key or cloud changes needed.
            </p>
          </AlertBanner>
        )}
      </div>
    </div>
  );
}
