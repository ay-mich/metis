import { useId } from "react";
import { Check, ChevronDown, Users } from "lucide-react";

interface TeamMultiSelectProps {
  teams: string[];
  selected: string[];
  onChange: (next: string[]) => void;
}

/**
 * Multi-select Teams popover dropdown using native Popover API + CSS Anchor Positioning.
 */
export function TeamMultiSelect({ teams, selected, onChange }: TeamMultiSelectProps) {
  const popoverId = useId();
  const selectedSet = new Set(selected);

  const toggleTeam = (teamName: string) => {
    if (selectedSet.has(teamName)) {
      onChange(selected.filter((t) => t !== teamName));
    } else {
      const next = [...selected, teamName];
      onChange(next.length === teams.length ? [] : next);
    }
  };

  const label =
    selected.length === 0
      ? "All Teams"
      : selected.length === 1
        ? selected[0]
        : `${selected.length} Teams`;

  return (
    <div className="relative inline-flex items-center">
      <button
        type="button"
        aria-label={`Filter by team: ${label}`}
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
        <Users className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden="true" />
        <span className="max-w-[140px] truncate">{label}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-60" aria-hidden="true" />
      </button>

      <div
        id={popoverId}
        {...({ popover: "auto" } as Record<string, string>)}
        className="metis-filter-popover w-60 rounded-xl border border-slate-200 bg-white p-2 text-xs text-slate-700 shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-slate-100 px-2 pb-1.5">
          <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Teams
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

        <div className="mt-1.5 max-h-60 space-y-0.5 overflow-y-auto">
          <button
            type="button"
            onClick={() => onChange([])}
            className={`flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left transition ${
              selected.length === 0
                ? "bg-indigo-50 font-semibold text-indigo-700"
                : "text-slate-700 hover:bg-slate-50"
            }`}
          >
            <span>All Teams</span>
            {selected.length === 0 && <Check className="h-3.5 w-3.5 text-indigo-600" aria-hidden="true" />}
          </button>

          {teams.length === 0 ? (
            <div className="px-2 py-2 text-[11px] text-slate-400">No teams found yet.</div>
          ) : (
            teams.map((t) => {
              const checked = selectedSet.has(t);
              return (
                <label
                  key={t}
                  className={`flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 transition ${
                    checked ? "bg-indigo-50/70 font-medium text-indigo-900" : "hover:bg-slate-50"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleTeam(t)}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                  />
                  <span className="truncate">{t}</span>
                </label>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
