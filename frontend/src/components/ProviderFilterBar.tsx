import { Check, Layers, X } from "lucide-react";
import { InfoTooltip } from "./InfoTooltip";

export interface ProviderOption {
  id: string;
  label: string;
  observed: boolean;
}

interface ProviderFilterBarProps {
  options: ProviderOption[];
  selected: string[];
  onChange: (next: string[]) => void;
}

/**
 * Prominent multi-select Provider filter bar displayed at the top of reporting views.
 * Clicking a provider toggles it in the active selection; empty array means "All Providers".
 */
export function ProviderFilterBar({ options, selected, onChange }: ProviderFilterBarProps) {
  if (options.length === 0) return null;

  const allSelected = selected.length === 0;
  const selectedSet = new Set(selected);

  const toggleProvider = (id: string) => {
    if (selectedSet.has(id)) {
      onChange(selected.filter((item) => item !== id));
    } else {
      const next = [...selected, id];
      // If every available provider is checked, collapse to "All Providers" (empty array)
      onChange(next.length === options.length ? [] : next);
    }
  };

  return (
    <div
      className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-slate-50/80 px-4 py-2.5 sm:px-6"
      role="group"
      aria-label="Filter by coding agent provider"
    >
      <div className="mr-1 inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
        <Layers className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
        <span>Providers</span>
        <InfoTooltip tooltipKey="provider_filter" />
      </div>

      <button
        type="button"
        aria-pressed={allSelected}
        onClick={() => onChange([])}
        className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
          allSelected
            ? "border-indigo-600 bg-indigo-600 text-white shadow-xs"
            : "border-slate-300 bg-white text-slate-700 hover:border-slate-400 hover:bg-slate-50"
        }`}
      >
        {allSelected && <Check className="h-3 w-3" aria-hidden="true" />}
        All Providers
      </button>

      {options.map((opt) => {
        const isSelected = selectedSet.has(opt.id);
        return (
          <button
            key={opt.id}
            type="button"
            aria-pressed={isSelected}
            onClick={() => toggleProvider(opt.id)}
            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
              isSelected
                ? "border-indigo-600 bg-indigo-50 text-indigo-700 ring-1 ring-indigo-600"
                : "border-slate-200 bg-white text-slate-700 hover:border-indigo-300 hover:bg-indigo-50/40"
            }`}
          >
            {isSelected ? (
              <Check className="h-3 w-3 text-indigo-600" aria-hidden="true" />
            ) : (
              <span
                className={`h-2 w-2 rounded-full ${
                  opt.observed ? "bg-emerald-500" : "bg-amber-400"
                }`}
                aria-hidden="true"
              />
            )}
            <span>{opt.label}</span>
          </button>
        );
      })}

      {!allSelected && (
        <button
          type="button"
          onClick={() => onChange([])}
          className="ml-auto inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-slate-500 hover:bg-slate-200/70 hover:text-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
        >
          <X className="h-3 w-3" aria-hidden="true" />
          Clear ({selected.length})
        </button>
      )}
    </div>
  );
}
