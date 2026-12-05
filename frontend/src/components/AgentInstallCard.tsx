import { useState } from "react";
import {
  Building2,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  Eye,
  Terminal,
  Trash2,
} from "lucide-react";
import type { AgentDefinition } from "../lib/agents";
import type { PrivacyMode } from "../lib/api";
import { downloadBlob } from "../lib/csv";
import { AlertBanner } from "./ui";

interface Props {
  agent: AgentDefinition;
  publicUrl: string;
  privacyMode?: PrivacyMode;
}

export interface VerifiedInstaller {
  text: string;
  version: string;
  checksum: string;
}

export async function loadVerifiedInstaller(): Promise<VerifiedInstaller> {
  const response = await fetch("/setup/install.sh", {
    cache: "no-store",
    credentials: "same-origin",
  });
  const version = response.headers.get("X-Metis-Installer-Version");
  const checksum = response.headers.get("X-Metis-Installer-SHA256");
  if (!response.ok || !version || !checksum || !globalThis.crypto?.subtle) {
    throw new Error("Installer verification is unavailable");
  }
  const expected = checksum.trim().toLowerCase();
  const bytes = await response.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const actual = Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
  if (actual !== expected) throw new Error("Installer checksum differs");
  return { text: new TextDecoder("utf-8", { fatal: true }).decode(bytes), version, checksum: expected };
}

export function AgentInstallCard({ agent, publicUrl, privacyMode = "privacy_first" }: Props) {
  const [mode, setMode] = useState<"quick" | "mdm">("quick");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [showManual, setShowManual] = useState(false);
  const [showUninstall, setShowUninstall] = useState(false);
  const [showScript, setShowScript] = useState(false);
  const [installer, setInstaller] = useState<VerifiedInstaller | null>(null);
  const [scriptError, setScriptError] = useState<string | null>(null);
  const [loadingScript, setLoadingScript] = useState(false);
  const [downloadingScript, setDownloadingScript] = useState(false);

  const copyText = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1500);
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
        setScriptError("Could not verify the installer. Open Metas over HTTPS or on localhost.");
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
        setScriptError("Could not verify the installer. Open Metas over HTTPS or on localhost.");
        return;
      } finally {
        setDownloadingScript(false);
      }
    }
    downloadBlob(
      new Blob([verified.text], { type: "text/x-shellscript" }),
      "install-metis.sh"
    );
  };

  const handleDownloadConfig = () => {
    const cfg = agent.getManagedConfig?.(publicUrl);
    if (!cfg) return;
    downloadBlob(new Blob([cfg.content], { type: cfg.mimeType }), cfg.filename);
  };

  const snippets = agent.getSnippets(publicUrl);

  // Server-side / admin-dashboard integrations (OpenRouter Broadcast, Cursor Enterprise)
  if (!agent.supportsInstallerScript && agent.getDashboardSetup) {
    const info = agent.getDashboardSetup(publicUrl);

    return (
      <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex items-start justify-between gap-3">
          <div>
            <span className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
              {info.badge}
            </span>
            <h3 className="mt-1.5 text-sm font-semibold text-slate-900">{info.heading}</h3>
            <p className="mt-0.5 text-xs text-slate-500">{info.instructions}</p>
          </div>
        </div>

        <div className="space-y-2.5 text-xs">
          {info.fields.map((field, idx) => {
            const fid = `${agent.id}-field-${idx}`;
            return (
              <div key={fid} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-slate-700">{field.label}</span>
                  <button
                    type="button"
                    onClick={() => copyText(fid, field.value)}
                    className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
                  >
                    {copiedId === fid ? (
                      <Check className="h-3.5 w-3.5" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                    {copiedId === fid ? "Copied" : "Copy"}
                  </button>
                </div>
                <div className="mt-1 truncate font-mono text-[11px] text-slate-900">
                  {field.value}
                </div>
              </div>
            );
          })}
        </div>

        {info.footerNote && <p className="text-[11px] text-slate-500">{info.footerNote}</p>}
      </div>
    );
  }

  const managedCfg = agent.getManagedConfig!(publicUrl);
  const agentCliArg = agent.id === "gemini_cli" ? "gemini" : agent.id;
  const captureArg = privacyMode === "full_capture" ? " --capture-content" : "";
  const baseQuickCmd = `bash ./install-metis.sh --agent ${agentCliArg}`;
  const managedArg = agent.id === "opencode" || agent.id === "cline" ? "" : " --mdm";
  const baseMdmCmd = baseQuickCmd + managedArg;
  const quickCmd = `cd ~/Downloads && ${baseQuickCmd}${captureArg}`;
  const mdmCmd = `${baseMdmCmd}${captureArg}`;
  const uninstallCmd = (mode === "mdm" ? baseMdmCmd : baseQuickCmd) + " --uninstall";

  return (
    <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      {/* Individual or team-managed installation */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs">
          <button
            type="button"
            onClick={() => setMode("quick")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
              mode === "quick"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Terminal className="h-3.5 w-3.5 text-indigo-600" />
            Install on this machine
          </button>
          <button
            type="button"
            onClick={() => setMode("mdm")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
              mode === "mdm"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Building2 className="h-3.5 w-3.5 text-indigo-600" />
            Team / MDM rollout
          </button>
        </div>

        <div className="flex items-center gap-3 text-xs">
          <button
            type="button"
            onClick={handleToggleScript}
            className="inline-flex items-center gap-1 font-medium text-slate-600 hover:text-indigo-600"
          >
            <Eye className="h-3.5 w-3.5" />
            {showScript ? "Hide installer" : "Inspect and download"}
          </button>
        </div>
      </div>

      {mode === "quick" ? (
        <div className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Install {agent.name} telemetry automatically
              </h3>
              <p className="text-xs text-slate-500">
                Download <code className="rounded bg-slate-100 px-1">install-metis.sh</code>, then run the command below from your Downloads folder. Enter the ingest key when prompted.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handleDownloadInstaller}
                disabled={downloadingScript}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
              >
                <Download className="h-3.5 w-3.5 text-indigo-600" />
                {downloadingScript ? "Downloading…" : "Download install-metis.sh"}
              </button>
              <button
                type="button"
                onClick={() => copyText("quick-cmd", quickCmd)}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
              >
                {copiedId === "quick-cmd" ? (
                  <Check className="h-3.5 w-3.5" />
                ) : (
                  <Copy className="h-3.5 w-3.5" />
                )}
                {copiedId === "quick-cmd" ? "Copied" : "Copy Command"}
              </button>
            </div>
          </div>
          {scriptError && !showScript && (
            <p role="alert" className="text-xs text-rose-600">{scriptError}</p>
          )}
          <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3.5 text-[11px] leading-relaxed text-slate-100">
            {quickCmd}
          </pre>
          <p className="text-[11px] text-slate-500">
            Re-run anytime with <code className="rounded bg-slate-100 px-1">--uninstall</code> to
            cleanly remove Metas telemetry.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Deploy across your entire team (Jamf / Kandji / Intune / Ansible)
              </h3>
              <p className="text-xs text-slate-500">
                Distribute the verified installer through IT. Supply the ingest key through your
                deployment secret manager. The config template includes a key placeholder.
              </p>
            </div>
            <button
              type="button"
              onClick={handleDownloadConfig}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
            >
              <Download className="h-3.5 w-3.5" />
              Download config template
            </button>
          </div>

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-[11px] text-slate-600 space-y-1">
            <div className="font-semibold text-slate-800">MDM Target Paths:</div>
            <div>
              <span className="font-medium text-slate-700">macOS:</span>{" "}
              <code className="rounded bg-white px-1 py-0.5">{managedCfg.macPath}</code>
            </div>
            <div>
              <span className="font-medium text-slate-700">Linux:</span>{" "}
              <code className="rounded bg-white px-1 py-0.5">{managedCfg.linuxPath}</code>
            </div>
            <div>
              <span className="font-medium text-slate-700">Windows:</span>{" "}
              <code className="rounded bg-white px-1 py-0.5">{managedCfg.windowsPath}</code>
            </div>
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between text-xs">
              <span className="font-medium text-slate-700">
                Run the downloaded installer on managed devices
              </span>
              <button
                type="button"
                onClick={() => copyText("mdm-cmd", mdmCmd)}
                className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
              >
                {copiedId === "mdm-cmd" ? (
                  <Check className="h-3.5 w-3.5" />
                ) : (
                  <Copy className="h-3.5 w-3.5" />
                )}
                {copiedId === "mdm-cmd" ? "Copied" : "Copy"}
              </button>
            </div>
            <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
              {mdmCmd}
            </pre>
          </div>
        </div>
      )}

      {/* Inspectable Script Preview */}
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
                  downloadBlob(new Blob([installer.text], { type: "text/x-shellscript" }),
                    "install-metis.sh");
                }
              }}
              className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
            >
              <Download className="h-3.5 w-3.5" />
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

      {/* Collapsible Manual Config & Uninstall */}
      <div className="space-y-3 border-t border-slate-100 pt-3">
        <div className="flex flex-wrap items-center gap-4">
          <button
            type="button"
            onClick={() => setShowManual((v) => !v)}
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-800"
          >
            {showManual ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
            Manual configuration (edit file yourself)
          </button>

          <button
            type="button"
            onClick={() => setShowUninstall((v) => !v)}
            className="inline-flex items-center gap-1 text-xs font-medium text-rose-600 hover:text-rose-800"
          >
            {showUninstall ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
            <Trash2 className="h-3 w-3" />
            Remove / Uninstall config
          </button>
        </div>

        {showUninstall && (
          <AlertBanner variant="rose" className="p-3.5">
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <span className="text-xs font-semibold">
                Run this to remove {agent.name} Metas telemetry{" "}
                {mode === "mdm" ? "(MDM / system-wide)" : "(this machine)"}
              </span>
              <button
                type="button"
                onClick={() => copyText("uninstall-cmd", uninstallCmd)}
                className="inline-flex items-center gap-1 text-xs font-medium text-rose-700 hover:text-rose-900"
              >
                {copiedId === "uninstall-cmd" ? (
                  <Check className="h-3.5 w-3.5" />
                ) : (
                  <Copy className="h-3.5 w-3.5" />
                )}
                {copiedId === "uninstall-cmd" ? "Copied" : "Copy"}
              </button>
            </div>
            <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
              {uninstallCmd}
            </pre>
            <p className="mt-2 text-[11px] opacity-85">
              Cleanly strips only Metas&apos;s telemetry keys/hooks and leaves your other settings
              untouched. No ingest key required.
            </p>
          </AlertBanner>
        )}

        {showManual && (
          <div className="space-y-3">
            {snippets.map((snippet) => (
              <div key={snippet.id} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="mb-1.5 flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-800">{snippet.title}</span>
                  <button
                    type="button"
                    onClick={() => copyText(snippet.id, snippet.code)}
                    className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-800"
                  >
                    {copiedId === snippet.id ? (
                      <Check className="h-3.5 w-3.5" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                    {copiedId === snippet.id ? "Copied" : "Copy"}
                  </button>
                </div>
                <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
                  {snippet.code}
                </pre>
                {snippet.note && (
                  <p className="mt-2 text-[11px] text-slate-500">{snippet.note}</p>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
