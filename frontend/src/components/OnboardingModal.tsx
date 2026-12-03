import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, Eye, KeyRound, Shield, ShieldCheck, Sparkles, X } from "lucide-react";
import { AGENT_BY_ID, AGENT_CATALOG, isAgentId, type AgentId } from "../lib/agents";
import { api, type PrivacyMode, type SetupResponse } from "../lib/api";
import { formatDate } from "../lib/localization";
import { AgentInstallCard } from "./AgentInstallCard";
import { WorkspaceInstallCard } from "./WorkspaceInstallCard";
import { SelectableCard } from "./ui";

interface Props {
  setup: SetupResponse;
  onComplete: (updatedAgents: AgentId[]) => void;
  onClose: () => void;
}

export function OnboardingModal({ setup, onComplete, onClose }: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const initialSelected = setup.enabled_agents.filter(isAgentId);
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [selected, setSelected] = useState<AgentId[]>(
    initialSelected.length > 0 ? initialSelected : ["claude_code"]
  );
  const [privacyMode, setPrivacyMode] = useState<PrivacyMode>(
    setup.privacy_mode === "full_capture" ? "full_capture" : "privacy_first"
  );
  const [generatedKey, setGeneratedKey] = useState<string | null>(null);
  const [generatedKeyExpiresAt, setGeneratedKeyExpiresAt] = useState<string | null>(null);
  const [keyCopied, setKeyCopied] = useState(false);
  const [creatingKey, setCreatingKey] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) {
      dialog.showModal();
    }
    return () => {
      if (dialog?.open) {
        dialog.close();
      }
    };
  }, []);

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

  const handleNext = async () => {
    if (step === 1) {
      if (selected.length === 0) {
        setError("Select at least one coding agent or provider.");
        return;
      }
      setStep(2);
      return;
    }
    if (step === 2) {
      setSaving(true);
      setError(null);
      try {
        await api.updatePreferences(selected, undefined, privacyMode);
        setStep(3);
      } catch {
        setError("Failed to save workspace preferences.");
      } finally {
        setSaving(false);
      }
    }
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
      await api.updatePreferences(selected, true, privacyMode);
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
      await api.updatePreferences(selected, true, privacyMode);
      onComplete(selected);
    } catch {
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const hasLocalSelected = selected.some((id) => AGENT_BY_ID[id]?.supportsInstallerScript);
  const dashboardSelected = selected
    .map((id) => AGENT_BY_ID[id])
    .filter((def): def is (typeof AGENT_CATALOG)[number] => Boolean(def && !def.supportsInstallerScript));

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="onboarding-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!saving) {
          void handleSkip();
        }
      }}
      className="m-auto w-[calc(100%-2rem)] max-w-2xl overflow-hidden rounded-2xl border border-slate-200 bg-white p-0 shadow-2xl backdrop:bg-slate-950/60"
    >
      <div className="flex max-h-[90vh] w-full flex-col overflow-hidden">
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
                Step {step} of 3 ·{" "}
                {step === 1
                  ? "Choose your coding agents"
                  : step === 2
                    ? "Choose your telemetry privacy mode"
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
                        aria-pressed={isSelected}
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
          ) : step === 2 ? (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900">
                  How should Metis handle prompts and responses?
                </h3>
                <p className="mt-1 text-xs text-slate-500">
                  Choose whether Metis strips prompt/response content in memory at the edge or captures it into an isolated stream and table. You can change this anytime in Workspace Settings.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <SelectableCard selected={privacyMode === "privacy_first"} className="p-4">
                  <button
                    type="button"
                    aria-pressed={privacyMode === "privacy_first"}
                    onClick={() => setPrivacyMode("privacy_first")}
                    className="flex flex-1 flex-col text-left"
                  >
                    <div className="flex w-full items-start justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <ShieldCheck className="h-4 w-4 text-emerald-600" aria-hidden="true" />
                        <div>
                          <span className="text-[11px] font-medium uppercase tracking-wide text-emerald-700">
                            Recommended
                          </span>
                          <div className="text-sm font-semibold text-slate-900">Privacy-First</div>
                        </div>
                      </div>
                      <span
                        className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full border ${
                          privacyMode === "privacy_first"
                            ? "border-indigo-600 bg-indigo-600 text-white"
                            : "border-slate-300 bg-white"
                        }`}
                      >
                        {privacyMode === "privacy_first" && <Check className="h-3 w-3" />}
                      </span>
                    </div>
                    <p className="mt-2 text-xs text-slate-600">
                      Prompts, assistant responses, code snippets, and tool arguments are dropped in memory at the HTTP edge and never hit Redpanda or PostgreSQL.
                    </p>
                  </button>
                </SelectableCard>

                <SelectableCard selected={privacyMode === "full_capture"} className="p-4">
                  <button
                    type="button"
                    aria-pressed={privacyMode === "full_capture"}
                    onClick={() => setPrivacyMode("full_capture")}
                    className="flex flex-1 flex-col text-left"
                  >
                    <div className="flex w-full items-start justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Eye className="h-4 w-4 text-indigo-600" aria-hidden="true" />
                        <div>
                          <span className="text-[11px] font-medium uppercase tracking-wide text-indigo-600">
                            Opt-in Inspection
                          </span>
                          <div className="text-sm font-semibold text-slate-900">Full Content Capture</div>
                        </div>
                      </div>
                      <span
                        className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full border ${
                          privacyMode === "full_capture"
                            ? "border-indigo-600 bg-indigo-600 text-white"
                            : "border-slate-300 bg-white"
                        }`}
                      >
                        {privacyMode === "full_capture" && <Check className="h-3 w-3" />}
                      </span>
                    </div>
                    <p className="mt-2 text-xs text-slate-600">
                      Routes prompt, response, and tool-argument payloads to the isolated <code className="text-[11px]">metis.content.captures</code> topic and <code className="text-[11px]">content_captures</code> table with shorter retention (14d default).
                    </p>
                  </button>
                </SelectableCard>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
                <div className="flex items-center gap-2 text-slate-700">
                  <KeyRound className="h-4 w-4 text-indigo-600" />
                  {generatedKey ? (
                    <span>
                      Save this ingest key now. Enter it when <code className="text-[11px]">install-metis.sh</code> prompts for it.
                    </span>
                  ) : (
                    <span>
                      Generate an ingest key to use once with <code className="text-[11px]">install-metis.sh</code> or your deployment secret manager.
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
                      Expires {formatDate(generatedKeyExpiresAt)}.
                    </div>
                  )}
                </div>
              )}

              {hasLocalSelected && (
                <WorkspaceInstallCard
                  publicUrl={setup.public_url}
                  enabledAgents={selected}
                  privacyMode={privacyMode}
                />
              )}

              {dashboardSelected.map((def) => (
                <AgentInstallCard
                  key={def.id}
                  agent={def}
                  publicUrl={setup.public_url}
                  privacyMode={privacyMode}
                />
              ))}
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
              onClick={() => setStep(step === 3 ? 2 : 1)}
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back
            </button>
          )}

          {step < 3 ? (
            <button
              type="button"
              onClick={handleNext}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-700"
            >
              {step === 1 ? `Continue (${selected.length} selected)` : "Continue"}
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
    </dialog>
  );
}
