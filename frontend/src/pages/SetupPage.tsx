import { useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Eye,
  Plus,
  RotateCcw,
  Save,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { AgentInstallCard } from "../components/AgentInstallCard";
import { WorkspaceInstallCard } from "../components/WorkspaceInstallCard";
import { DrilldownLink } from "../components/DrilldownLink";
import { AlertBanner, SelectableCard } from "../components/ui";
import { AGENT_CATALOG, isAgentId, type AgentId } from "../lib/agents";
import { formatDate } from "../lib/localization";
import { AnalyticsError } from "../components/AnalyticsError";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { api, formatNumber, formatRelativeTime, type SetupResponse } from "../lib/api";

interface Props {
  onSetupChanged?: (setup: SetupResponse) => void;
  onRedoOnboarding?: () => void;
  onOpenApiKeys?: () => void;
  onInspectProvider?: (providerId: string) => void;
  telemetryHref: string;
  onTelemetry: () => void;
}

export function SetupPage({
  onSetupChanged,
  onRedoOnboarding,
  onOpenApiKeys,
  onInspectProvider,
  telemetryHref,
  onTelemetry,
}: Props) {
  const { t } = useTranslation();
  const { data, failed, retry } = useAnalyticsData(api.setup);
  const [selectedAgents, setSelectedAgents] = useState<AgentId[]>(["claude_code"]);
  const [activeAgentTab, setActiveAgentTab] = useState<AgentId>("claude_code");
  const [showManualAdapters, setShowManualAdapters] = useState(false);
  const [showAllAdapters, setShowAllAdapters] = useState(false);
  const [savingAgents, setSavingAgents] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);
  const [agentsDirty, setAgentsDirty] = useState(false);
  const agentsDirtyRef = useRef(false);

  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyTeam, setNewKeyTeam] = useState("");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [createdKeyExpiresAt, setCreatedKeyExpiresAt] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmRevokeId, setConfirmRevokeId] = useState<string | null>(null);
  const [revokingId, setRevokingId] = useState<string | null>(null);

  useEffect(() => {
    if (!data) return;
    if (!agentsDirtyRef.current) {
      const valid = data.enabled_agents.filter(isAgentId);
      const nextAgents: AgentId[] = valid.length > 0 ? valid : ["claude_code"];
      setSelectedAgents(nextAgents);
      setActiveAgentTab((prev) => (nextAgents.includes(prev) ? prev : nextAgents[0]));
    }
    onSetupChanged?.(data);
  }, [data, onSetupChanged]);

  const toggleAgent = (id: AgentId) => {
    agentsDirtyRef.current = true;
    setAgentsDirty(true);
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
    setActionError(null);
    try {
      await api.updatePreferences(selectedAgents);
      agentsDirtyRef.current = false;
      setAgentsDirty(false);
      setSavedNotice(true);
      retry();
      setTimeout(() => setSavedNotice(false), 2000);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Could not save agent selection.");
    } finally {
      setSavingAgents(false);
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setActionError(null);
    try {
      const res = await api.createKey(newKeyName || "Team Key", newKeyTeam || undefined);
      setCreatedKey(res.key);
      setCreatedKeyExpiresAt(res.expires_at ?? null);
      setNewKeyName("");
      setNewKeyTeam("");
      retry();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Could not create API key.");
    }
  };

  const handleRevoke = async (id: string) => {
    setActionError(null);
    setRevokingId(id);
    try {
      await api.revokeKey(id);
      setConfirmRevokeId(null);
      retry();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Could not revoke API key.");
    } finally {
      setRevokingId(null);
    }
  };

  const copyText = (id: string, text: string) => {
    navigator.clipboard
      ?.writeText(text)
      .then(() => {
        setCopiedId(id);
        setTimeout(() => setCopiedId(null), 1500);
      })
      .catch(() => {
        setActionError("Could not copy to clipboard.");
      });
  };

  if (failed) return <AnalyticsError retry={retry}>Could not load agent setup.</AnalyticsError>;

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading settings…</div>;
  }

  const observedSet = new Set(data.observed_agents || []);
  const dashboardAgents = AGENT_CATALOG.filter(
    (a) => !a.supportsInstallerScript && selectedAgents.includes(a.id)
  );
  const visibleAgents = showAllAdapters
    ? AGENT_CATALOG
    : AGENT_CATALOG.filter((a) => selectedAgents.includes(a.id));
  const currentTabAgent =
    visibleAgents.find((a) => a.id === activeAgentTab) || visibleAgents[0] || AGENT_CATALOG[0];
  const isFullCapture = data.privacy_mode === "full_capture";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Agent Setup</h1>
          <p className="text-sm text-slate-500">
            Select your coding agents, create an ingest key, and run one command to sync telemetry on your machines.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <DrilldownLink href={telemetryHref} onNavigate={onTelemetry}>All-provider telemetry</DrilldownLink>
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
      </div>

      {isFullCapture ? (
        <AlertBanner variant="indigo" icon={<Eye className="h-4 w-4" />}>
          <span className="font-semibold">Full Content Capture active:</span> Prompts, assistant
          responses, and tool arguments are routed to the isolated{" "}
          <code className="text-[11px]">metis.content.captures</code> topic with automatic{" "}
          {data.content_retention_days}-day expiry. Running{" "}
          <code className="text-[11px]">install-metis.sh</code> enables client content logging
          across all supported local agents automatically.
        </AlertBanner>
      ) : (
        <AlertBanner variant="emerald" icon={<ShieldCheck className="h-4 w-4" />}>
          <span className="font-semibold">Privacy-first guarantee:</span> Metis enforces a strict
          server-side attribute allowlist across every adapter. Raw prompts, assistant responses,
          code snippets, and tool arguments are stripped in memory before anything touches Redpanda
          or PostgreSQL.
        </AlertBanner>
      )}

      {actionError && (
        <AlertBanner variant="rose" className="px-4 py-3">
          <span role="alert">{actionError}</span>
        </AlertBanner>
      )}

      {/* Step 1: Admin Coding Agent Selector */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wide text-indigo-600">
              Step 1 of 3
            </div>
            <h2 className="mt-0.5 text-sm font-semibold text-slate-900">
              Choose Coding Agents &amp; Providers
            </h2>
            <p className="text-xs text-slate-500">
              {t("setup.agentsSubtitle")}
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
                  aria-pressed={isSelected}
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
      </section>

      {/* Step 2: Ingest API Keys */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wide text-indigo-600">
              Step 2 of 3
            </div>
            <h2 className="mt-0.5 text-sm font-semibold text-slate-900">
              Create or Manage Ingest API Keys
            </h2>
            <p className="text-xs text-slate-500">
              Generate a write-only ingest key to authenticate telemetry from the installer below.
            </p>
          </div>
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
            aria-label="New key name"
            value={newKeyName}
            onChange={(e) => setNewKeyName(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
          />
          <input
            type="text"
            placeholder="Default team (optional)"
            aria-label="Default team"
            value={newKeyTeam}
            onChange={(e) => setNewKeyTeam(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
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
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-medium">
                Copy this key now and enter it when the installer prompts for it.
                {createdKeyExpiresAt && (
                  <span className="ml-1 font-normal opacity-90">
                    Expires {new Date(createdKeyExpiresAt).toLocaleDateString()}.
                  </span>
                )}
              </div>
              <button
                type="button"
                onClick={() => {
                  setCreatedKey(null);
                  setCreatedKeyExpiresAt(null);
                }}
                className="text-xs font-medium underline hover:opacity-80"
              >
                Hide key
              </button>
            </div>
            <div className="mt-1.5 flex items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5 font-mono text-slate-900">
              <span className="truncate">{createdKey}</span>
              <button
                type="button"
                aria-label="Copy new API key"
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
                  {k.status === "expired" && <span className="font-sans text-rose-700">Expired</span>}
                  <span className="font-sans">
                    · first used{" "}
                    {k.first_used_at ? formatDate(k.first_used_at) : "never"}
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
              {confirmRevokeId === k.id ? (
                <div className="inline-flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={revokingId === k.id}
                    onClick={() => handleRevoke(k.id)}
                    className="inline-flex items-center gap-1 rounded-md bg-rose-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-rose-700 disabled:opacity-60"
                  >
                    {revokingId === k.id ? "Revoking…" : "Confirm revoke"}
                  </button>
                  <button
                    type="button"
                    disabled={revokingId === k.id}
                    onClick={() => setConfirmRevokeId(null)}
                    className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setConfirmRevokeId(k.id)}
                  className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-rose-600 hover:bg-rose-50"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Revoke
                </button>
              )}
            </div>
          ))}
        </div>
      </section>

      {/* Step 3: Workspace-Synced Installer & MDM Rollout */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wide text-indigo-600">
              Step 3 of 3
            </div>
            <h2 className="mt-0.5 text-sm font-semibold text-slate-900">
              Install &amp; Sync Telemetry (Local or MDM)
            </h2>
            <p className="text-xs text-slate-500">
              Run one command with your ingest key to automatically configure every selected local
              agent and sync this workspace&apos;s privacy mode.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowManualAdapters((v) => !v)}
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
          >
            {showManualAdapters ? (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {showManualAdapters ? "Hide per-agent details" : "Show per-agent details"}
          </button>
        </div>

        <WorkspaceInstallCard
          publicUrl={data.public_url}
          enabledAgents={selectedAgents}
          privacyMode={data.privacy_mode}
          hasUnsavedSelection={agentsDirty}
        />

        {dashboardAgents.length > 0 && (
          <div className="space-y-3 border-t border-slate-100 pt-4">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Cloud / Dashboard Integrations
            </h3>
            <div className="grid grid-cols-1 gap-4">
              {dashboardAgents.map((agent) => (
                <AgentInstallCard
                  key={agent.id}
                  agent={agent}
                  publicUrl={data.public_url}
                  privacyMode={data.privacy_mode}
                />
              ))}
            </div>
          </div>
        )}

        {showManualAdapters && (
          <div className="space-y-3 border-t border-slate-100 pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-semibold text-slate-700">
                Per-Agent Snippets &amp; Overrides
              </span>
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

            <AgentInstallCard
              agent={currentTabAgent}
              publicUrl={data.public_url}
              privacyMode={data.privacy_mode}
            />
          </div>
        )}
      </section>
    </div>
  );
}
