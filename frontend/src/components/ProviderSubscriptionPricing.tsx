import { useId, useState, type FormEvent } from "react";
import { AGENT_CATALOG, getAgentLabel } from "../lib/agents";
import { api, type ProviderSubscriptionRule } from "../lib/api";
import { AnalyticsError } from "./AnalyticsError";
import { Button, InfoTooltip, SettingsRow, SettingsSection, settingsControlClass } from "./ui";

interface Props {
  subscriptions: ProviderSubscriptionRule[];
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  onChanged: () => void;
}

export function ProviderSubscriptionPricing({
  subscriptions,
  loading,
  failed,
  onRetry,
  onChanged,
}: Props) {
  const id = useId();
  const [agentType, setAgentType] = useState("gemini_cli");
  const [planName, setPlanName] = useState("");
  const [billingCycle, setBillingCycle] = useState<"monthly" | "annual">("monthly");
  const [seatCost, setSeatCost] = useState("");
  const [includedAllModels, setIncludedAllModels] = useState(true);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  function loadForEdit(rule: ProviderSubscriptionRule) {
    setAgentType(rule.agent_type);
    setPlanName(rule.plan_name);
    setBillingCycle(rule.billing_cycle);
    setSeatCost(String(rule.seat_cost_usd));
    setIncludedAllModels(rule.included_all_models);
    setStatus("");
    setError("");
  }

  async function mutate(action: () => Promise<string>) {
    setBusy(true);
    setStatus("");
    setError("");
    try {
      setStatus(await action());
      onChanged();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not update provider subscription pricing."
      );
    } finally {
      setBusy(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const parsedCost = Number(seatCost);
    if (seatCost.trim() === "" || !Number.isFinite(parsedCost) || parsedCost < 0) {
      setError("Enter a valid non-negative seat cost.");
      return;
    }
    void mutate(async () => {
      const saved = await api.saveProviderSubscription({
        agent_type: agentType,
        plan_name: planName.trim(),
        seat_cost_usd: Number(parsedCost.toFixed(2)),
        billing_cycle: billingCycle,
        included_all_models: includedAllModels,
      });
      return saved.included_all_models
        ? `Saved ${getAgentLabel(saved.agent_type)} subscription pricing. Recalculate retained requests below to mark past requests as subscription-included.`
        : `Saved ${getAgentLabel(saved.agent_type)} subscription pricing.`;
    });
  }

  const parsedPreview = Number(seatCost);
  const showAnnualPreview =
    billingCycle === "annual" &&
    seatCost.trim() !== "" &&
    Number.isFinite(parsedPreview) &&
    parsedPreview >= 0;

  return (
    <SettingsSection
      title="Provider Subscriptions"
      tooltipKey="workspace_provider_subscriptions"
      description="Configure flat per-seat subscription plans by provider. Each developer's monthly seat fee in Seat Utilization sums the subscriptions of the providers they use unless manually overridden."
    >
      {failed && (
        <AnalyticsError retry={onRetry}>Could not load provider subscriptions.</AnalyticsError>
      )}
      {loading && (
        <p role="status" className="text-xs text-slate-500">
          Loading provider subscriptions…
        </p>
      )}
      {!loading && !failed && (
        <>
          <form onSubmit={handleSubmit} className="space-y-3">
            <fieldset disabled={busy} className="divide-y divide-slate-200">
              <SettingsRow
                label="Provider"
                htmlFor={`${id}-provider`}
                tooltipKey="subscription_provider"
              >
                <select
                  id={`${id}-provider`}
                  className={settingsControlClass}
                  value={agentType}
                  onChange={(e) => {
                    const nextAgent = e.target.value;
                    setAgentType(nextAgent);
                    const existing = subscriptions.find((s) => s.agent_type === nextAgent);
                    if (existing) {
                      setPlanName(existing.plan_name);
                      setBillingCycle(existing.billing_cycle);
                      setSeatCost(String(existing.seat_cost_usd));
                      setIncludedAllModels(existing.included_all_models);
                    } else {
                      setPlanName("");
                      setBillingCycle("monthly");
                      setSeatCost("");
                      setIncludedAllModels(true);
                    }
                    setStatus("");
                    setError("");
                  }}
                >
                  {AGENT_CATALOG.map((entry) => (
                    <option key={entry.id} value={entry.id}>
                      {entry.name} ({entry.provider})
                    </option>
                  ))}
                </select>
              </SettingsRow>

              <SettingsRow
                label="Plan label (optional)"
                htmlFor={`${id}-plan`}
                tooltipKey="subscription_plan_name"
              >
                <input
                  id={`${id}-plan`}
                  type="text"
                  maxLength={120}
                  placeholder="e.g. Google Pro, Claude Team, OpenAI Codex"
                  className={settingsControlClass}
                  value={planName}
                  onChange={(e) => setPlanName(e.target.value)}
                />
              </SettingsRow>

              <SettingsRow
                label="Billing cycle"
                htmlFor={`${id}-cycle`}
                tooltipKey="subscription_billing_cycle"
              >
                <select
                  id={`${id}-cycle`}
                  className={settingsControlClass}
                  value={billingCycle}
                  onChange={(e) =>
                    setBillingCycle(e.target.value === "annual" ? "annual" : "monthly")
                  }
                >
                  <option value="monthly">Monthly</option>
                  <option value="annual">Annual (billed yearly)</option>
                </select>
              </SettingsRow>

              <SettingsRow
                label={`Seat cost (USD / ${billingCycle === "annual" ? "year" : "month"})`}
                htmlFor={`${id}-cost`}
                tooltipKey="subscription_seat_cost"
              >
                <div className="space-y-1">
                  <input
                    id={`${id}-cost`}
                    type="number"
                    required
                    min="0"
                    max="99999999.99"
                    step="0.01"
                    placeholder={billingCycle === "annual" ? "e.g. 300.00" : "e.g. 20.00"}
                    className={`${settingsControlClass} tabular-nums`}
                    value={seatCost}
                    onChange={(e) => setSeatCost(e.target.value)}
                  />
                  {showAnnualPreview && (
                    <p className="text-[11px] text-slate-500 tabular-nums">
                      Equals USD {(parsedPreview / 12).toFixed(2)}/mo per seat
                    </p>
                  )}
                </div>
              </SettingsRow>

              <SettingsRow
                label="Model coverage"
                htmlFor={`${id}-all-models`}
                tooltipKey="subscription_include_all_models"
              >
                <label
                  htmlFor={`${id}-all-models`}
                  className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-700"
                >
                  <input
                    id={`${id}-all-models`}
                    type="checkbox"
                    checked={includedAllModels}
                    onChange={(e) => setIncludedAllModels(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 accent-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                  />
                  Include all models from this provider in subscription
                </label>
              </SettingsRow>
            </fieldset>

            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" variant="primary" disabled={busy}>
                Save subscription
              </Button>
            </div>
          </form>

          {subscriptions.length > 0 ? (
            <div className="space-y-2 border-t border-slate-200 pt-3">
              <div className="flex items-center gap-1 text-xs font-semibold text-slate-800">
                Active provider subscriptions <InfoTooltip tooltipKey="subscription_rule_actions" />
              </div>
              <ul
                aria-label="Active provider subscriptions"
                className="divide-y divide-slate-200"
              >
                {subscriptions.map((sub) => {
                  const estimatedMonthly = sub.licensed_developers * sub.monthly_seat_cost_usd;
                  return (
                    <li
                      key={sub.agent_type}
                      className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5 font-medium text-slate-900">
                          <span>{getAgentLabel(sub.agent_type)}</span>
                          {sub.plan_name && (
                            <span className="inline-flex items-center rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
                              {sub.plan_name}
                            </span>
                          )}
                          <span
                            className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${
                              sub.included_all_models
                                ? "bg-emerald-50 text-emerald-700"
                                : "bg-slate-100 text-slate-600"
                            }`}
                          >
                            {sub.included_all_models
                              ? "All models included"
                              : "Selected models only"}
                          </span>
                        </div>
                        <p className="text-[11px] text-slate-500 tabular-nums">
                          {sub.billing_cycle === "annual"
                            ? `USD ${sub.seat_cost_usd.toFixed(2)}/yr (USD ${sub.monthly_seat_cost_usd.toFixed(2)}/mo)`
                            : `USD ${sub.monthly_seat_cost_usd.toFixed(2)}/mo`}
                          {" · "}
                          {sub.licensed_developers} licensed ({sub.observed_developers} seen)
                          {" · "}
                          USD {estimatedMonthly.toFixed(2)}/mo estimated seat total
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <Button
                          variant="secondary"
                          disabled={busy}
                          onClick={() => loadForEdit(sub)}
                        >
                          Edit
                        </Button>
                        <Button
                          variant="secondary"
                          disabled={busy}
                          onClick={() =>
                            void mutate(async () => {
                              await api.deleteProviderSubscription(sub.agent_type);
                              return `Removed ${getAgentLabel(sub.agent_type)} subscription rule.`;
                            })
                          }
                        >
                          Remove
                        </Button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          ) : (
            <p className="border-t border-slate-200 pt-3 text-xs text-slate-500">
              No provider subscriptions configured yet. Add one above so Seat Utilization calculates
              each developer&apos;s monthly seat fee automatically from the providers they use.
            </p>
          )}
        </>
      )}
      {status && (
        <p role="status" className="text-xs text-emerald-700">
          {status}
        </p>
      )}
      {error && (
        <p role="alert" className="text-xs text-rose-700">
          {error}
        </p>
      )}
    </SettingsSection>
  );
}
