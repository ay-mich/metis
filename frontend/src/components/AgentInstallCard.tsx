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

interface Props {
  agent: AgentDefinition;
  publicUrl: string;
  token: string;
}

export function AgentInstallCard({ agent, publicUrl, token }: Props) {
  const [mode, setMode] = useState<"quick" | "mdm">("quick");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [showManual, setShowManual] = useState(false);
  const [showUninstall, setShowUninstall] = useState(false);
  const [showScript, setShowScript] = useState(false);
  const [scriptText, setScriptText] = useState<string | null>(null);
  const [loadingScript, setLoadingScript] = useState(false);

  const copyText = (id: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  const handleToggleScript = async () => {
    const next = !showScript;
    setShowScript(next);
    if (next && !scriptText) {
      setLoadingScript(true);
      try {
        const res = await fetch("/setup/install.sh");
        setScriptText(await res.text());
      } catch {
        setScriptText("# Failed to load /setup/install.sh");
      } finally {
        setLoadingScript(false);
      }
    }
  };

  const handleDownloadConfig = () => {
    const cfg = agent.getManagedConfig?.(publicUrl, token);
    if (!cfg) return;
    const blob = new Blob([cfg.content], { type: cfg.mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = cfg.filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const snippets = agent.getSnippets(publicUrl, token);

  // Server-side / admin-dashboard integrations (OpenRouter Broadcast, Cursor Enterprise)
  if (!agent.supportsInstallerScript && agent.getDashboardSetup) {
    const info = agent.getDashboardSetup(publicUrl, token);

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

  const quickCmd = agent.getQuickInstallCmd!(publicUrl, token);
  const mdmCmd = agent.getMdmInstallCmd!(publicUrl, token);
  const managedCfg = agent.getManagedConfig!(publicUrl, token);
  const agentCliArg = agent.id === "gemini_cli" ? "gemini" : agent.id;
  const uninstallCmd =
    mode === "mdm"
      ? `curl -fsSL ${publicUrl}/setup/install.sh | sudo bash -s -- --agent ${agentCliArg} --mdm --uninstall`
      : `curl -fsSL ${publicUrl}/setup/install.sh | bash -s -- --agent ${agentCliArg} --uninstall`;

  return (
    <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      {/* Mode Switcher: Individual 1-Line Auto-Install vs. Team MDM Rollout */}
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
            1-Line Auto-Install (This Machine)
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
            Team / MDM Rollout (Zero Dev Setup)
          </button>
        </div>

        <div className="flex items-center gap-3 text-xs">
          <button
            type="button"
            onClick={handleToggleScript}
            className="inline-flex items-center gap-1 font-medium text-slate-600 hover:text-indigo-600"
          >
            <Eye className="h-3.5 w-3.5" />
            {showScript ? "Hide script" : "Inspect script"}
          </button>
        </div>
      </div>

      {mode === "quick" ? (
        <div className="space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Install {agent.name} telemetry automatically
              </h3>
              <p className="text-xs text-slate-500">
                Paste once in your terminal. Safely backs up and merges your config file—no manual
                file editing or env vars needed.
              </p>
            </div>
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
          <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3.5 text-[11px] leading-relaxed text-slate-100">
            {quickCmd}
          </pre>
          <p className="text-[11px] text-slate-500">
            Re-run anytime with <code className="rounded bg-slate-100 px-1">--uninstall</code> to
            cleanly remove Metis telemetry.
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
                Push once via IT/MDM—<strong>zero developers</strong> have to open a terminal or
                edit any config files.
              </p>
            </div>
            <button
              type="button"
              onClick={handleDownloadConfig}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
            >
              <Download className="h-3.5 w-3.5" />
              Download {managedCfg.filename}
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
                Or run this 1-line MDM post-install script:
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
              Auditable Script Preview (/setup/install.sh)
            </span>
            <a
              href="/setup/install.sh"
              download="install-metis.sh"
              className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
            >
              <Download className="h-3.5 w-3.5" />
              Download .sh
            </a>
          </div>
          <pre className="max-h-56 overflow-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
            {loadingScript ? "Loading script…" : scriptText}
          </pre>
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
          <div className="rounded-lg border border-rose-200 bg-rose-50/50 p-3.5">
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-rose-900">
                Run this to remove {agent.name} Metis telemetry{" "}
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
            <p className="mt-2 text-[11px] text-rose-800/80">
              Cleanly strips only Metis&apos;s telemetry keys/hooks and leaves your other settings
              untouched. No ingest key required.
            </p>
          </div>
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
