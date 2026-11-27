import { useEffect, useState } from "react";
import { Check, Copy, KeyRound, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { api, type SetupResponse } from "../lib/api";

export function SetupPage() {
  const [data, setData] = useState<SetupResponse | null>(null);
  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyTeam, setNewKeyTeam] = useState("");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const load = () => {
    api.setup().then(setData).catch(console.error);
  };

  useEffect(() => {
    load();
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const res = await api.createKey(newKeyName || "Team Key", newKeyTeam || undefined);
    setCreatedKey(res.key);
    setNewKeyName("");
    setNewKeyTeam("");
    load();
  };

  const handleRevoke = async (id: string) => {
    await api.revokeKey(id);
    load();
  };

  const copyText = (id: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading setup…</div>;
  }

  const tokenPlaceholder = createdKey || "<YOUR_METIS_INGEST_KEY>";
  const cliSnippet = `export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=${data.public_url}
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer ${tokenPlaceholder}"
export OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta`;

  const managedJson = JSON.stringify(
    {
      env: {
        CLAUDE_CODE_ENABLE_TELEMETRY: "1",
        OTEL_METRICS_EXPORTER: "otlp",
        OTEL_LOGS_EXPORTER: "otlp",
        OTEL_EXPORTER_OTLP_PROTOCOL: "http/protobuf",
        OTEL_EXPORTER_OTLP_ENDPOINT: data.public_url,
        OTEL_EXPORTER_OTLP_HEADERS: `Authorization=Bearer ${tokenPlaceholder}`,
        OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE: "delta",
      },
    },
    null,
    2
  );

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Setup &amp; Ingest Keys</h1>
        <p className="text-sm text-slate-500">
          Connect Claude Code (Terminal CLI &amp; Desktop) via native OpenTelemetry—zero proxy required.
        </p>
      </div>

      <div className="flex items-start gap-3 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
        <div>
          <span className="font-semibold">Privacy-first guarantee:</span> Metis enforces a strict
          server-side attribute allowlist. Raw prompts, assistant responses, code snippets, and tool
          arguments are stripped in memory before anything touches PostgreSQL.
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <KeyRound className="h-4 w-4 text-indigo-600" />
            Ingest API Keys
          </h2>
        </div>

        <form onSubmit={handleCreate} className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            placeholder="Key name (e.g. MDM Rollout)"
            value={newKeyName}
            onChange={(e) => setNewKeyName(e.target.value)}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
          />
          <input
            type="text"
            placeholder="Default team (optional)"
            value={newKeyTeam}
            onChange={(e) => setNewKeyTeam(e.target.value)}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
          />
          <button
            type="submit"
            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
          >
            <Plus className="h-3.5 w-3.5" />
            Create Key
          </button>
        </form>

        {createdKey && (
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs">
            <div className="font-medium text-amber-900">
              Copy this key now—it will not be shown again:
            </div>
            <div className="mt-1.5 flex items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5 font-mono text-slate-900">
              <span className="truncate">{createdKey}</span>
              <button
                type="button"
                onClick={() => copyText("new-key", createdKey)}
                className="text-indigo-600 hover:text-indigo-800"
              >
                {copiedId === "new-key" ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
              </button>
            </div>
          </div>
        )}

        <div className="divide-y divide-slate-100 text-xs">
          {data.keys.map((k) => (
            <div key={k.id} className="flex items-center justify-between py-2.5">
              <div>
                <div className="font-medium text-slate-900">{k.name}</div>
                <div className="font-mono text-[11px] text-slate-500">
                  {k.key_prefix}… {k.default_team ? `· team=${k.default_team}` : ""} · last used{" "}
                  {k.last_used_at ? new Date(k.last_used_at).toLocaleString() : "never"}
                </div>
              </div>
              <button
                type="button"
                onClick={() => handleRevoke(k.id)}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-rose-600 hover:bg-rose-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Revoke
              </button>
            </div>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">1. Terminal CLI (Shell Profile)</h2>
            <button
              type="button"
              onClick={() => copyText("cli", cliSnippet)}
              className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-800"
            >
              {copiedId === "cli" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedId === "cli" ? "Copied" : "Copy"}
            </button>
          </div>
          <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3.5 text-[11px] leading-relaxed text-slate-100">
            {cliSnippet}
          </pre>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">
              2. CLI + Desktop (settings.json / MDM)
            </h2>
            <button
              type="button"
              onClick={() => copyText("mdm", managedJson)}
              className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-800"
            >
              {copiedId === "mdm" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedId === "mdm" ? "Copied" : "Copy"}
            </button>
          </div>
          <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3.5 text-[11px] leading-relaxed text-slate-100">
            {managedJson}
          </pre>
          <p className="mt-2.5 text-[11px] text-slate-500">
            Place in <code className="rounded bg-slate-100 px-1">~/.claude/settings.json</code> or
            deploy org-wide via MDM to{" "}
            <code className="rounded bg-slate-100 px-1">
              /Library/Application Support/ClaudeCode/managed-settings.json
            </code>{" "}
            (macOS).
          </p>
        </div>
      </div>
    </div>
  );
}
