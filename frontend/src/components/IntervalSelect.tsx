import { useId, useRef } from "react";
import { CalendarRange, Check, ChevronDown } from "lucide-react";
import type { AdoptionInterval } from "../lib/api";

interface IntervalSelectProps {
  value: AdoptionInterval;
  onChange: (next: AdoptionInterval) => void;
}

const OPTIONS: readonly AdoptionInterval[] = ["day", "week", "month"];
const LABELS: Record<AdoptionInterval, string> = {
  day: "Daily",
  week: "Weekly",
  month: "Monthly",
};

/**
 * Header popover dropdown for selecting the Adoption time-bucket interval.
 */
export function IntervalSelect({ value, onChange }: IntervalSelectProps) {
  const popoverId = useId();
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const closePopover = () => {
    const el = popoverRef.current as (HTMLDivElement & { hidePopover?: () => void }) | null;
    if (el?.hidePopover) {
      try {
        el.hidePopover();
      } catch {
        // Ignore if already closed
      }
    }
  };

  return (
    <div className="relative inline-flex items-center">
      <button
        type="button"
        aria-label={`Group by interval: ${LABELS[value]}`}
        {...({
          popovertarget: popoverId,
          popovertargetaction: "toggle",
        } as Record<string, string>)}
        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
          value !== "week"
            ? "border-indigo-300 bg-indigo-50 text-indigo-700"
            : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
        }`}
      >
        <CalendarRange className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden="true" />
        <span className="truncate">Group: {LABELS[value]}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-60" aria-hidden="true" />
      </button>

      <div
        ref={popoverRef}
        id={popoverId}
        {...({ popover: "auto" } as Record<string, string>)}
        className="metis-filter-popover w-44 rounded-xl border border-slate-200 bg-white p-2 text-xs text-slate-700 shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-slate-100 px-2 pb-1.5">
          <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Group by
          </span>
          {value !== "week" && (
            <button
              type="button"
              onClick={() => {
                onChange("week");
                closePopover();
              }}
              className="text-[11px] font-medium text-indigo-600 hover:text-indigo-800"
            >
              Reset
            </button>
          )}
        </div>

        <div className="mt-1.5 space-y-0.5">
          {OPTIONS.map((item) => {
            const active = value === item;
            return (
              <button
                key={item}
                type="button"
                onClick={() => {
                  onChange(item);
                  closePopover();
                }}
                className={`flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left transition ${
                  active
                    ? "bg-indigo-50 font-semibold text-indigo-700"
                    : "text-slate-700 hover:bg-slate-50"
                }`}
              >
                <span>{LABELS[item]}</span>
                {active && <Check className="h-3.5 w-3.5 text-indigo-600" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
