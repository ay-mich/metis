import { useMemo, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { getAgentLabel, AGENT_CATALOG } from "../lib/agents";
import { api, type CatalogPricingRule, type ModelPricingRule } from "../lib/api";
import { useLocalization } from "../lib/localization";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { AnalyticsError } from "./AnalyticsError";
import { ProviderSubscriptionPricing } from "./ProviderSubscriptionPricing";
import { Button, DataTable, InfoTooltip, SettingsRow, SettingsSection, settingsControlClass, type Column } from "./ui";

const rates = [
  ["input_per_1m", "Uncached input"],
  ["output_per_1m", "Output"],
  ["cache_read_per_1m", "Cache read"],
  ["cache_write_per_1m", "Cache write"],
] as const;
type RateKey = (typeof rates)[number][0];
type RateFields = Record<RateKey, string>;
const blankRates: RateFields = { input_per_1m: "", output_per_1m: "", cache_read_per_1m: "", cache_write_per_1m: "" };

function formatCatalogRate(rule: CatalogPricingRule, value: number): string {
  if (rule.billing_mode === "subscription") return "—";
  return `$${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
}

export function ModelPricingSettings() {
  const { formatDateTime } = useLocalization();
  const { data, failed, retry } = useAnalyticsData(api.modelPricing);
  const [agent, setAgent] = useState("codex");
  const [model, setModel] = useState("");
  const [mode, setMode] = useState<ModelPricingRule["billing_mode"]>("per_token");
  const [prices, setPrices] = useState<RateFields>(blankRates);
  const [replacement, setReplacement] = useState("");
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  function edit(provider: string, name: string, rule?: ModelPricingRule) {
    setAgent(provider);
    setModel(name);
    setMode(rule?.billing_mode ?? "per_token");
    setPrices(rule ? {
      input_per_1m: String(rule.input_per_1m), output_per_1m: String(rule.output_per_1m),
      cache_read_per_1m: String(rule.cache_read_per_1m), cache_write_per_1m: String(rule.cache_write_per_1m),
    } : blankRates);
    setReplacement(rule?.replacement_model ?? "");
  }

  function overrideCatalogRule(row: CatalogPricingRule) {
    const targetAgent = row.agent_type ?? agent;
    edit(targetAgent, row.model_pattern, {
      agent_type: targetAgent,
      model_pattern: row.model_pattern,
      billing_mode: row.billing_mode,
      input_per_1m: row.input_per_1m,
      output_per_1m: row.output_per_1m,
      cache_read_per_1m: row.cache_read_per_1m,
      cache_write_per_1m: row.cache_write_per_1m,
      replacement_model: null,
    });
    setStatus(`Loaded built-in pattern "${row.model_pattern}" into the form above.`);
    setError("");
  }

  const catalogColumns = useMemo<Column<CatalogPricingRule>[]>(
    () => [
      {
        key: "model_pattern",
        label: "Pattern",
        tooltipKey: "pricing_catalog_pattern",
        sortValue: (r) => r.model_pattern,
        cellClassName: "font-mono text-xs text-slate-900",
        render: (r) => r.model_pattern,
      },
      {
        key: "agent_type",
        label: "Provider",
        tooltipKey: "pricing_catalog_provider",
        sortValue: (r) => r.agent_type ?? "",
        searchValue: (r) => (r.agent_type ? `${r.agent_type} ${getAgentLabel(r.agent_type)}` : "All providers"),
        cellClassName: "text-xs text-slate-600",
        render: (r) => (r.agent_type ? getAgentLabel(r.agent_type) : "All providers"),
      },
      {
        key: "billing_mode",
        label: "Mode",
        tooltipKey: "pricing_catalog_mode",
        sortValue: (r) => r.billing_mode,
        cellClassName: "text-xs text-slate-600",
        render: (r) => (r.billing_mode === "subscription" ? "Subscription" : "Metered"),
      },
      {
        key: "input_per_1m",
        label: "Input / 1M",
        tooltipKey: "pricing_catalog_input",
        align: "right",
        sortValue: (r) => (r.billing_mode === "subscription" ? -1 : r.input_per_1m),
        cellClassName: "tabular-nums text-xs text-slate-700",
        render: (r) => formatCatalogRate(r, r.input_per_1m),
      },
      {
        key: "output_per_1m",
        label: "Output / 1M",
        tooltipKey: "pricing_catalog_output",
        align: "right",
        sortValue: (r) => (r.billing_mode === "subscription" ? -1 : r.output_per_1m),
        cellClassName: "tabular-nums text-xs text-slate-700",
        render: (r) => formatCatalogRate(r, r.output_per_1m),
      },
      {
        key: "cache_read_per_1m",
        label: "Cache Read / 1M",
        tooltipKey: "pricing_catalog_cache_read",
        align: "right",
        sortValue: (r) => (r.billing_mode === "subscription" ? -1 : r.cache_read_per_1m),
        cellClassName: "tabular-nums text-xs text-slate-700",
        render: (r) => formatCatalogRate(r, r.cache_read_per_1m),
      },
      {
        key: "cache_write_per_1m",
        label: "Cache Write / 1M",
        tooltipKey: "pricing_catalog_cache_write",
        align: "right",
        sortValue: (r) => (r.billing_mode === "subscription" ? -1 : r.cache_write_per_1m),
        cellClassName: "tabular-nums text-xs text-slate-700",
        render: (r) => formatCatalogRate(r, r.cache_write_per_1m),
      },
      {
        key: "actions",
        label: "Override",
        tooltipKey: "pricing_catalog_override",
        align: "right",
        exportable: false,
        render: (r) => (
          <Button
            type="button"
            variant="secondary"
            disabled={busy}
            onClick={() => overrideCatalogRule(r)}
          >
            Override
          </Button>
        ),
      },
    ],
    [agent, busy]
  );

  async function mutate(action: () => Promise<string>) {
    setBusy(true);
    setStatus("");
    setError("");
    try {
      setStatus(await action());
      retry();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update model pricing.");
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void mutate(async () => {
      await api.saveModelPricing({
        agent_type: agent, model_pattern: model.trim(), billing_mode: mode,
        input_per_1m: Number(prices.input_per_1m), output_per_1m: Number(prices.output_per_1m),
        cache_read_per_1m: Number(prices.cache_read_per_1m), cache_write_per_1m: Number(prices.cache_write_per_1m),
        replacement_model: mode === "per_token" ? replacement.trim() || null : null,
      });
      return "Model pricing saved. Recalculate retained requests to apply it to past usage.";
    });
  }

  const catalogRules = data?.catalog_rules ?? [];

  return (
    <div className="space-y-6">
      <ProviderSubscriptionPricing
        subscriptions={data?.provider_subscriptions ?? []}
        loading={!data && !failed}
        failed={failed}
        onRetry={retry}
        onChanged={retry}
      />
      <SettingsSection title="Model Pricing" tooltipKey="workspace_model_pricing"
        description="Set token rates for metered API access or mark specific models as subscription-included. Explicit per-model and wildcard rules override a provider subscription's include-all-models default and built-in catalog rates.">
      {failed && <AnalyticsError retry={retry}>Could not load model pricing.</AnalyticsError>}
      {!data && !failed && <p role="status" className="text-xs text-slate-500">Loading model pricing…</p>}
      {data && <>
        {data.unpriced_models.length > 0 && (
          <SettingsRow label="Observed models" htmlFor="pricing-observed" tooltipKey="pricing_observed">
            <select id="pricing-observed" className={settingsControlClass} value="" disabled={busy}
              onChange={(event) => {
                const selected = data.unpriced_models[Number(event.target.value)];
                if (selected) edit(selected.agent_type, selected.model,
                  data.rules.find((r) => r.agent_type === selected.agent_type && r.model_pattern === selected.model.toLowerCase()));
              }}>
              <option value="" disabled>Choose an unpriced model</option>
              {data.unpriced_models.map((row, index) => (
                <option key={JSON.stringify([row.agent_type, row.model])} value={index}>
                  {getAgentLabel(row.agent_type)} · {row.model} · {row.requests_with_usage}/{row.requests} with token usage
                </option>
              ))}
            </select>
          </SettingsRow>
        )}
        <form onSubmit={save} className="space-y-3">
          <fieldset disabled={busy} className="space-y-2">
            <SettingsRow label="Provider" htmlFor="pricing-provider" tooltipKey="pricing_provider">
              <select id="pricing-provider" className={settingsControlClass} value={agent} onChange={(e) => setAgent(e.target.value)}>
                {AGENT_CATALOG.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
              </select>
            </SettingsRow>
            <SettingsRow
              label="Model ID or pattern"
              htmlFor="pricing-model"
              tooltipKey="pricing_model"
              description="Supports % wildcards (e.g. claude-sonnet-4% or %sonnet-4). Exact rules always take priority."
            >
              <input id="pricing-model" className={settingsControlClass} value={model} required maxLength={128}
                placeholder="e.g. claude-sonnet-4% or gpt-5.2"
                onChange={(e) => setModel(e.target.value)} />
            </SettingsRow>
            <SettingsRow label="Billing mode" htmlFor="pricing-mode" tooltipKey="pricing_billing_mode">
              <select id="pricing-mode" className={settingsControlClass} value={mode}
                onChange={(e) => setMode(e.target.value === "subscription" ? "subscription" : "per_token")}>
                <option value="per_token">Metered API</option>
                <option value="subscription">Included in subscription</option>
              </select>
            </SettingsRow>
            {mode === "per_token" && <>
              {rates.map(([name, label]) => (
                <SettingsRow key={name} label={`${label} (USD per million tokens)`} htmlFor={name} tooltipKey="pricing_rate">
                  <input id={name} type="number" required min="0" max="10000" step="0.0001"
                    className={settingsControlClass} value={prices[name]}
                    onChange={(e) => setPrices((previous) => ({ ...previous, [name]: e.target.value }))} />
                </SettingsRow>
              ))}
              <SettingsRow label="Alternative model (optional)" htmlFor="pricing-alternative" tooltipKey="right_sizing_alternative">
                <input id="pricing-alternative" className={settingsControlClass} value={replacement} maxLength={128}
                  onChange={(e) => setReplacement(e.target.value)} />
              </SettingsRow>
            </>}
          </fieldset>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" disabled={busy}>Save pricing</Button>
            <Button type="button" variant="secondary" disabled={busy} onClick={() => void mutate(async () => {
              const result = await api.recalculatePricing();
              return `Updated ${result.events_updated.toLocaleString()} requests and ${result.daily_rows_updated.toLocaleString()} daily totals.`;
            })}>Recalculate retained requests</Button>
            <InfoTooltip tooltipKey="pricing_recalculate" />
          </div>
        </form>
        {data.rules.length > 0 && (
          <div>
            <div className="flex items-center gap-1 text-xs font-semibold">
              Workspace pricing rules <InfoTooltip tooltipKey="pricing_rule_actions" />
            </div>
            <ul aria-label="Workspace pricing rules" className="divide-y divide-slate-200">
            {data.rules.map((rule) => (
              <li key={JSON.stringify([rule.agent_type, rule.model_pattern])} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
                <span className="break-all">
                  {getAgentLabel(rule.agent_type)} · <span className="font-mono">{rule.model_pattern}</span>
                  {rule.model_pattern.includes("%") && (
                    <span className="ml-1.5 inline-flex items-center rounded border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                      Wildcard
                    </span>
                  )}
                  {" · "}{rule.billing_mode === "subscription" ? "Subscription included" : "Metered API"}
                </span>
                <div className="flex gap-2">
                  <Button variant="secondary" disabled={busy} onClick={() => edit(rule.agent_type, rule.model_pattern, rule)}>Edit</Button>
                  <Button variant="secondary" disabled={busy} onClick={() => void mutate(async () => {
                    await api.deleteModelPricing(rule.agent_type, rule.model_pattern);
                    return "Pricing rule removed.";
                  })}>Remove</Button>
                </div>
              </li>
            ))}
            </ul>
          </div>
        )}
        {catalogRules.length > 0 && (
          <div className="space-y-3 border-t border-slate-200 pt-3">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                aria-expanded={catalogOpen}
                onClick={() => setCatalogOpen((prev) => !prev)}
                className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-800 hover:text-slate-950 focus-visible:outline-2 focus-visible:outline-indigo-600"
              >
                {catalogOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                <span>Built-in pricing catalog ({catalogRules.length})</span>
              </button>
              <InfoTooltip tooltipKey="pricing_builtin_catalog" />
            </div>
            {catalogOpen && (
              <DataTable
                rows={catalogRules}
                columns={catalogColumns}
                rowKey={(r) => `${r.agent_type ?? "all"}:${r.model_pattern}`}
                defaultSortKey="model_pattern"
                defaultSortDir="asc"
                defaultPageSize={10}
                pageSizeOptions={[10, 25, 50]}
                searchPlaceholder="Search built-in catalog…"
                emptyMessage="No built-in catalog rules available."
                itemLabel="catalog rules"
              />
            )}
          </div>
        )}
        {data.schema_observations.length > 0 && (
          <div className="flex items-start gap-1.5 text-xs">
            <details className="min-w-0">
              <summary className="cursor-pointer font-medium">
                Recent exporter signals
              </summary>
              <ul className="mt-2 space-y-1">
                {data.schema_observations.map((row) => (
                  <li key={JSON.stringify(row)} className="break-all">
                    {getAgentLabel(row.agent_type)} · {row.item_name} · {row.point_kind || "—"} · {row.unit || "—"}
                    {" · "}{row.temporality || "unspecified"} · {row.status.replaceAll("_", " ")}
                    {row.last_seen_at ? ` · ${formatDateTime(row.last_seen_at)}` : ""}
                  </li>
                ))}
              </ul>
            </details>
            <InfoTooltip tooltipKey="workspace_exporter_observations" />
          </div>
        )}
      </>}
      {status && <p role="status" className="text-xs text-emerald-700">{status}</p>}
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
      </SettingsSection>
    </div>
  );
}
