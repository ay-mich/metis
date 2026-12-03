import { useId } from "react";
import { Check, ChevronDown, Layers } from "lucide-react";

export interface ProviderOption {
  id: string;
  label: string;
  observed: boolean;
}

interface ProviderMultiSelectProps {
  options: ProviderOption[];
  selected: string[];
  onChange: (next: string[]) => void;
}

/**
 * Multi-select Providers popover dropdown for the header filter group.
 * An empty selection means "All Providers"; checking every provider collapses back to All.
 */
export function ProviderMultiSelect({ options, selected, onChange }: ProviderMultiSelectProps) {
  const popoverId = useId();
  const selectedSet = new Set(selected);

  const toggleProvider = (id: string) => {
    if (selectedSet.has(id)) {
      onChange(selected.filter((item) => item !== id));
    } else {
      const next = [...selected, id];
      onChange(next.length === options.length ? [] : next);
    }
  };

  const labelFor = (id: string) => options.find((o) => o.id === id)?.label ?? id;
  const label =
    selected.length === 0
      ? "All Providers"
      : selected.length === 1
        ? labelFor(selected[0])
        : `${selected.length} Providers`;

  return (
    <div className="relative inline-flex items-center">
      <button
        type="button"
        aria-label={`Filter by provider: ${label}`}
        {...({
          popovertarget: popoverId,
          popovertargetaction: "toggle",
        } as Record<string, string>)}
        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
          selected.length > 0
            ? "border-indigo-300 bg-indigo-50 text-indigo-700"
            : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
        }`}
      >
        <Layers className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden="true" />
        <span className="max-w-[140px] truncate">{label}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-60" aria-hidden="true" />
      </button>

      <div
        id={popoverId}
        {...({ popover: "auto" } as Record<string, string>)}
        className="metis-filter-popover w-64 rounded-xl border border-slate-200 bg-white p-2 text-xs text-slate-700 shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-slate-100 px-2 pb-1.5">
          <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Providers
          </span>
          {selected.length > 0 && (
            <button
              type="button"
              onClick={() => onChange([])}
              className="text-[11px] font-medium text-indigo-600 hover:text-indigo-800"
            >
              Reset
            </button>
          )}
        </div>

        <div className="mt-1.5 max-h-72 space-y-0.5 overflow-y-auto">
          <button
            type="button"
            onClick={() => onChange([])}
            className={`flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left transition ${
              selected.length === 0
                ? "bg-indigo-50 font-semibold text-indigo-700"
                : "text-slate-700 hover:bg-slate-50"
            }`}
          >
            <span>All Providers</span>
            {selected.length === 0 && <Check className="h-3.5 w-3.5 text-indigo-600" aria-hidden="true" />}
          </button>

          {options.length === 0 ? (
            <div className="px-2 py-2 text-[11px] text-slate-400">No providers configured yet.</div>
          ) : (
            options.map((opt) => {
              const checked = selectedSet.has(opt.id);
              return (
                <label
                  key={opt.id}
                  className={`flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 transition ${
                    checked ? "bg-indigo-50/70 font-medium text-indigo-900" : "hover:bg-slate-50"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleProvider(opt.id)}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                  />
                  <span className="min-w-0 flex-1 truncate">{opt.label}</span>
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${opt.observed ? "bg-emerald-500" : "bg-amber-400"}`}
                    title={opt.observed ? "Telemetry received" : "Enabled · no telemetry yet"}
                    aria-label={opt.observed ? "Telemetry received" : "Enabled, no telemetry yet"}
                  />
                </label>
              );
            })
          )}
        </div>

        {options.length > 0 && (
          <div className="mt-1.5 flex items-center gap-3 border-t border-slate-100 px-2 pt-1.5 text-[10px] text-slate-500">
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" />
              Receiving data
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
              No data yet
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
