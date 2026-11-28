import { useEffect, useState } from "react";
import {
  ArrowRight,
  Check,
  Copy,
  KeyRound,
  Plus,
  RotateCcw,
  Save,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { AgentInstallCard } from "../components/AgentInstallCard";
import { AlertBanner, SelectableCard } from "../components/ui";
import { AGENT_CATALOG, isAgentId, type AgentId } from "../lib/agents";
import { api, formatNumber, formatRelativeTime, type SetupResponse } from "../lib/api";

interface Props {
  onSetupChanged?: (setup: SetupResponse) => void;
  onRedoOnboarding?: () => void;
  onOpenApiKeys?: () => void;
  onInspectProvider?: (providerId: string) => void;
}

export function SetupPage({
  onSetupChanged,
  onRedoOnboarding,
  onOpenApiKeys,
  onInspectProvider,
}: Props) {
  const [data, setData] = useState<SetupResponse | null>(null);
  const [selectedAgents, setSelectedAgents] = useState<AgentId[]>(["claude_code"]);
  const [activeAgentTab, setActiveAgentTab] = useState<AgentId>("claude_code");
  const [showAllAdapters, setShowAllAdapters] = useState(false);
  const [savingAgents, setSavingAgents] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);

  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyTeam, setNewKeyTeam] = useState("");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const load = () => {
    api
      .setup()
      .then((res) => {
        setData(res);
        const valid = res.enabled_agents.filter(isAgentId);
        const nextAgents: AgentId[] = valid.length > 0 ? valid : ["claude_code"];
        setSelectedAgents(nextAgents);
        setActiveAgentTab((prev) => (nextAgents.includes(prev) ? prev : nextAgents[0]));
        onSetupChanged?.(res);
      })
      .catch(console.error);
  };

  useEffect(() => {
    load();
  }, []);

  const toggleAgent = (id: AgentId) => {
    setSavedNotice(false);
    setSelectedAgents((prev) => {
      if (prev.includes(id)) {
        if (prev.length === 1) return prev;
        return prev.filter((a) => a !== id);
      }
      return [...prev, id];
    });
  };

  const handleSaveAgents = async () => {
    setSavingAgents(true);
    setSavedNotice(false);
    try {
      await api.updatePreferences(selectedAgents);
      setSavedNotice(true);
      load();
      setTimeout(() => setSavedNotice(false), 2000);
    } finally {
      setSavingAgents(false);
    }
  };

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
    return <div className="p-8 text-sm text-slate-500">Loading settings…</div>;
  }

  const tokenPlaceholder = createdKey || "<YOUR_METIS_INGEST_KEY>";
  const observedSet = new Set(data.observed_agents || []);
  const visibleAgents = showAllAdapters
    ? AGENT_CATALOG
    : AGENT_CATALOG.filter((a) => selectedAgents.includes(a.id));
  const currentTabAgent =
    visibleAgents.find((a) => a.id === activeAgentTab) || visibleAgents[0] || AGENT_CATALOG[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Settings &amp; Agent Setup</h1>
          <p className="text-sm text-slate-500">
            Choose your coding agents, manage ingest keys, and deploy via 1-line install or MDM.
          </p>
        </div>
        {onRedoOnboarding && (
          <button
            type="button"
            onClick={onRedoOnboarding}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Redo Onboarding
          </button>
        )}
      </div>

      <AlertBanner
        variant="emerald"
        icon={<ShieldCheck className="h-4 w-4" />}
      >
        <span className="font-semibold">Privacy-first guarantee:</span> Metis enforces a strict
        server-side attribute allowlist across every adapter. Raw prompts, assistant responses,
        code snippets, and tool arguments are stripped in memory before anything touches
        PostgreSQL.
      </AlertBanner>

      {/* Admin Coding Agent Selector */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Coding Agents &amp; Providers</h2>
            <p className="text-xs text-slate-500">
              Select the agents your organization uses. All charts stay unified across every
              adapter.
            </p>
          </div>
          <button
            type="button"
            onClick={handleSaveAgents}
            disabled={savingAgents}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
          >
            {savedNotice ? <Check className="h-3.5 w-3.5" /> : <Save className="h-3.5 w-3.5" />}
            {savingAgents ? "Saving…" : savedNotice ? "Saved" : "Save Selection"}
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {AGENT_CATALOG.map((agent) => {
            const isSelected = selectedAgents.includes(agent.id);
            const live = observedSet.has(agent.id);
            return (
              <SelectableCard key={agent.id} selected={isSelected}>
                <button
                  type="button"
                  onClick={() => toggleAgent(agent.id)}
                  className="flex flex-1 flex-col text-left"
                >
                  <div className="flex w-full items-start justify-between gap-2">
                    <div>
                      <div className="text-[10px] font-semibold uppercase tracking-wide text-indigo-600">
                        {agent.provider}
                      </div>
                      <div className="text-xs font-semibold text-slate-900">{agent.name}</div>
                    </div>
                    <span
                      className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                        isSelected
                          ? "border-indigo-600 bg-indigo-600 text-white"
                          : "border-slate-300 bg-white"
                      }`}
                    >
                      {isSelected && <Check className="h-2.5 w-2.5" />}
                    </span>
                  </div>
                  <p className="mt-1.5 text-[11px] text-slate-600">{agent.surfaces}</p>
                  <div className="mt-2.5 flex items-center gap-1.5 text-[10px] text-slate-500">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        live ? "bg-emerald-500" : "bg-slate-300"
                      }`}
                    />
                    {live ? "Receiving telemetry" : agent.protocol}
                  </div>
                </button>
                {onInspectProvider && (
                  <button
                    type="button"
                    onClick={() => onInspectProvider(agent.id)}
                    className="mt-3 inline-flex items-center justify-between border-t border-slate-200/80 pt-2 text-[11px] font-medium text-indigo-600 hover:text-indigo-800"
                  >
                    <span>Signals, status &amp; test</span>
                    <ArrowRight className="h-3 w-3" aria-hidden="true" />
                  </button>
                )}
              </SelectableCard>
            );
          })}
        </div>
      </div>

      {/* Ingest API Keys */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <KeyRound className="h-4 w-4 text-indigo-600" />
            Ingest API Keys
          </h2>
          {onOpenApiKeys && (
            <button
              type="button"
              onClick={onOpenApiKeys}
              className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-800"
            >
              Performance &amp; Key Analytics
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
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
          <AlertBanner variant="amber" className="p-3">
            <div className="font-medium">
              Copy this key now—it will not be shown again (also pre-filled in installer commands
              below):
            </div>
            <div className="mt-1.5 flex items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5 font-mono text-slate-900">
              <span className="truncate">{createdKey}</span>
              <button
                type="button"
                onClick={() => copyText("new-key", createdKey)}
                className="text-indigo-600 hover:text-indigo-800"
              >
                {copiedId === "new-key" ? (
                  <Check className="h-4 w-4" />
                ) : (
                  <Copy className="h-4 w-4" />
                )}
              </button>
            </div>
          </AlertBanner>
        )}

        <div className="divide-y divide-slate-100 text-xs">
          {data.keys.map((k) => (
            <div key={k.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
              <div className="space-y-0.5">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-slate-900">{k.name}</span>
                  {k.default_team && (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                      {k.default_team}
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[11px] text-slate-500">
                  <span>{k.key_prefix}…</span>
                  <span className="font-sans">
                    · first used{" "}
                    {k.first_used_at ? new Date(k.first_used_at).toLocaleDateString() : "never"}
                  </span>
                  <span className="font-sans">
                    · last used {formatRelativeTime(k.last_used_at)}
                  </span>
                  <span className="font-sans tabular-nums">
                    · {formatNumber(k.request_count)} reqs ({k.avg_daily_requests}/day)
                  </span>
                  {k.request_count > 0 && (
                    <span className="font-sans tabular-nums">
                      · {k.avg_latency_ms}ms avg · {k.error_rate_pct}% err
                    </span>
                  )}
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

      {/* Adapter Installer & MDM Rollout */}
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1.5">
            {visibleAgents.map((agent) => {
              const active = currentTabAgent.id === agent.id;
              return (
                <button
                  key={agent.id}
                  type="button"
                  onClick={() => setActiveAgentTab(agent.id)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    active
                      ? "bg-slate-900 text-white"
                      : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  {agent.name}
                </button>
              );
            })}
          </div>
          {selectedAgents.length < AGENT_CATALOG.length && (
            <button
              type="button"
              onClick={() => setShowAllAdapters((v) => !v)}
              className="text-xs font-medium text-indigo-600 hover:text-indigo-800"
            >
              {showAllAdapters ? "Show selected only" : "Show all adapters"}
            </button>
          )}
        </div>

        <AgentInstallCard
          agent={currentTabAgent}
          publicUrl={data.public_url}
          token={tokenPlaceholder}
        />
      </div>
    </div>
  );
}
