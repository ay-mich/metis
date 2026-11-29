import { useState } from "react";
import { ArrowLeft, ArrowRight, Check, KeyRound, Shield, Sparkles, X } from "lucide-react";
import { AGENT_BY_ID, AGENT_CATALOG, isAgentId, type AgentId } from "../lib/agents";
import { api, type SetupResponse } from "../lib/api";
import { AgentInstallCard } from "./AgentInstallCard";
import { SelectableCard } from "./ui";

interface Props {
  setup: SetupResponse;
  onComplete: (updatedAgents: AgentId[]) => void;
  onClose: () => void;
}

export function OnboardingModal({ setup, onComplete, onClose }: Props) {
  const initialSelected = setup.enabled_agents.filter(isAgentId);
  const [step, setStep] = useState<1 | 2>(1);
  const [selected, setSelected] = useState<AgentId[]>(
    initialSelected.length > 0 ? initialSelected : ["claude_code"]
  );
  const [activeAgent, setActiveAgent] = useState<AgentId>(
    initialSelected[0] || "claude_code"
  );
  const [generatedKey, setGeneratedKey] = useState<string | null>(null);
  const [generatedKeyExpiresAt, setGeneratedKeyExpiresAt] = useState<string | null>(null);
  const [keyCopied, setKeyCopied] = useState(false);
  const [creatingKey, setCreatingKey] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAgent = (id: AgentId) => {
    setError(null);
    setSelected((prev) => {
      if (prev.includes(id)) {
        if (prev.length === 1) return prev;
        return prev.filter((a) => a !== id);
      }
      return [...prev, id];
    });
  };

  const handleNext = () => {
    if (selected.length === 0) {
      setError("Select at least one coding agent or provider.");
      return;
    }
    if (!selected.includes(activeAgent)) {
      setActiveAgent(selected[0]);
    }
    setStep(2);
  };

  const handleGenerateKey = async () => {
    setCreatingKey(true);
    try {
      const res = await api.createKey("Onboarding Key");
      setGeneratedKey(res.key);
      setGeneratedKeyExpiresAt(res.expires_at ?? null);
    } catch {
      setError("Could not generate an ingest key.");
    } finally {
      setCreatingKey(false);
    }
  };

  const handleFinish = async () => {
    setSaving(true);
    setError(null);
    try {
      await api.updatePreferences(selected, true);
      onComplete(selected);
    } catch {
      setError("Failed to save onboarding preferences.");
    } finally {
      setSaving(false);
    }
  };

  const handleSkip = async () => {
    setSaving(true);
    try {
      await api.updatePreferences(selected, true);
      onComplete(selected);
    } catch {
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const currentDef = AGENT_BY_ID[activeAgent] || AGENT_CATALOG[0];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="onboarding-title"
    >
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
              <Shield className="h-4 w-4" />
            </div>
            <div>
              <h2 id="onboarding-title" className="text-sm font-semibold text-slate-900">
                Welcome to Metis
              </h2>
              <p className="text-xs text-slate-500">
                Step {step} of 2 ·{" "}
                {step === 1
                  ? "Choose your coding agents"
                  : "Install telemetry or distribute it through MDM"}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={handleSkip}
            disabled={saving}
            aria-label="Close onboarding"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6">
          {step === 1 ? (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900">
                  Which coding agents or providers do you want to track?
                </h3>
                <p className="mt-1 text-xs text-slate-500">
                  Select one or more. All adapters normalize into the same unified seat, spend,
                  cache, and adoption dashboards—and you can change this anytime in Settings.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {AGENT_CATALOG.map((agent) => {
                  const isSelected = selected.includes(agent.id);
                  return (
                    <SelectableCard key={agent.id} selected={isSelected} className="p-4">
                      <button
                        type="button"
                        onClick={() => toggleAgent(agent.id)}
                        className="flex flex-1 flex-col text-left"
                      >
                        <div className="flex w-full items-start justify-between gap-2">
                          <div>
                            <span className="text-[11px] font-medium uppercase tracking-wide text-indigo-600">
                              {agent.provider}
                            </span>
                            <div className="text-sm font-semibold text-slate-900">{agent.name}</div>
                          </div>
                          <span
                            className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full border ${
                              isSelected
                                ? "border-indigo-600 bg-indigo-600 text-white"
                                : "border-slate-300 bg-white"
                            }`}
                          >
                            {isSelected && <Check className="h-3 w-3" />}
                          </span>
                        </div>
                        <p className="mt-2 text-xs text-slate-600">{agent.tagline}</p>
                        <div className="mt-3 flex flex-wrap gap-1.5 text-[10px] font-medium text-slate-500">
                          <span className="rounded bg-slate-100 px-1.5 py-0.5">{agent.surfaces}</span>
                          <span className="rounded bg-slate-100 px-1.5 py-0.5">{agent.protocol}</span>
                        </div>
                      </button>
                    </SelectableCard>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
                <div className="flex items-center gap-2 text-slate-700">
                  <KeyRound className="h-4 w-4 text-indigo-600" />
                  {generatedKey ? (
                    <span>
                      Save this ingest key now. Enter it when the installer prompts for it.
                    </span>
                  ) : (
                    <span>
                      Generate an ingest key to use in the installer or your deployment secret manager.
                    </span>
                  )}
                </div>
                {!generatedKey && (
                  <button
                    type="button"
                    onClick={handleGenerateKey}
                    disabled={creatingKey}
                    className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    {creatingKey ? "Creating…" : "Generate Key"}
                  </button>
                )}
              </div>

              {generatedKey && (
                <div className="space-y-1.5 rounded-lg bg-slate-50 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <code className="break-all">{generatedKey}</code>
                    <div className="flex items-center gap-3">
                      <button
                        type="button"
                        className="shrink-0 font-medium text-indigo-600 hover:text-indigo-800"
                        onClick={async () => {
                          try {
                            await navigator.clipboard.writeText(generatedKey);
                            setKeyCopied(true);
                          } catch {
                            setError("Could not copy the ingest key.");
                          }
                        }}
                      >
                        {keyCopied ? "Key copied" : "Copy ingest key"}
                      </button>
                      <button
                        type="button"
                        className="shrink-0 font-medium text-slate-600 hover:text-slate-800"
                        onClick={() => {
                          setGeneratedKey(null);
                          setGeneratedKeyExpiresAt(null);
                          setKeyCopied(false);
                        }}
                      >
                        Hide key
                      </button>
                    </div>
                  </div>
                  {generatedKeyExpiresAt && (
                    <div className="text-[11px] text-slate-500">
                      Expires {new Date(generatedKeyExpiresAt).toLocaleDateString()}.
                    </div>
                  )}
                </div>
              )}

              {selected.length > 1 && (
                <div className="flex flex-wrap gap-1.5">
                  {selected.map((id) => {
                    const def = AGENT_BY_ID[id];
                    const active = activeAgent === id;
                    return (
                      <button
                        key={id}
                        type="button"
                        onClick={() => setActiveAgent(id)}
                        className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                          active
                            ? "bg-slate-900 text-white"
                            : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                        }`}
                      >
                        {def.name}
                      </button>
                    );
                  })}
                </div>
              )}

              <AgentInstallCard
                agent={currentDef}
                publicUrl={setup.public_url}
              />
            </div>
          )}

          {error && <p className="mt-3 text-xs text-rose-600">{error}</p>}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50 px-6 py-3.5">
          {step === 1 ? (
            <button
              type="button"
              onClick={handleSkip}
              disabled={saving}
              className="text-xs font-medium text-slate-500 hover:text-slate-700"
            >
              Skip for now
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setStep(1)}
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back
            </button>
          )}

          {step === 1 ? (
            <button
              type="button"
              onClick={handleNext}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-700"
            >
              Continue ({selected.length} selected)
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          ) : (
            <button
              type="button"
              onClick={handleFinish}
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              <Check className="h-3.5 w-3.5" />
              {saving ? "Saving…" : "Finish & Open Dashboard"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
