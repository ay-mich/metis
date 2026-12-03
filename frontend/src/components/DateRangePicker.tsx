import { useEffect, useId, useRef, useState } from "react";
import { Calendar, Check, ChevronDown } from "lucide-react";
import { formatDate, useAppSettings } from "../lib/localization";
import { reportRange, reportSpanDays } from "../lib/reportDates";

export interface DateRangeValue {
  days: number;
  startDate: string; // YYYY-MM-DD or ""
  endDate: string; // YYYY-MM-DD or ""
}

interface DateRangePickerProps {
  value: DateRangeValue;
  onChange: (next: DateRangeValue) => void;
  defaultDays?: number;
  today: string;
}

const RELATIVE_PRESETS: Array<{ days: number; label: string }> = [
  { days: 7, label: "Last 7 days" },
  { days: 14, label: "Last 14 days" },
  { days: 30, label: "Last 30 days" },
  { days: 90, label: "Last 90 days" },
];

export function formatDateRangeLabel(value: DateRangeValue): string {
  if (value.startDate && value.endDate) {
    return `${formatDate(value.startDate)} – ${formatDate(value.endDate)}`;
  }
  const preset = RELATIVE_PRESETS.find((p) => p.days === value.days);
  return preset ? preset.label : `Last ${value.days} days`;
}

/**
 * Date range picker supporting both relative presets (7d / 14d / 30d / 90d)
 * and custom Start Date / End Date selection via a native Popover panel.
 */
export function DateRangePicker({ value, onChange, today, defaultDays = 30 }: DateRangePickerProps) {
  const { timezone } = useAppSettings();
  const popoverId = useId();
  const startId = useId();
  const endId = useId();
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const presetRange = reportRange(value.days, today);
  const [draftStart, setDraftStart] = useState(
    value.startDate || presetRange.start
  );
  const [draftEnd, setDraftEnd] = useState(value.endDate || presetRange.end);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setDraftStart(value.startDate || presetRange.start);
    setDraftEnd(value.endDate || presetRange.end);
    setError(null);
  }, [presetRange.start, presetRange.end, value.startDate, value.endDate]);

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

  const selectRelative = (days: number) => {
    setError(null);
    onChange({ days, startDate: "", endDate: "" });
    closePopover();
  };

  const applyCustom = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draftStart || !draftEnd) {
      setError("Choose both a start and end date.");
      return;
    }
    if (draftStart > draftEnd) {
      setError("Start date must be on or before end date.");
      return;
    }
    const spanDays = reportSpanDays(draftStart, draftEnd);
    if (spanDays === null) {
      setError("Choose valid calendar dates.");
      return;
    }
    if (spanDays > 365) {
      setError("Select a range of 365 days or fewer.");
      return;
    }
    setError(null);
    onChange({ days: spanDays, startDate: draftStart, endDate: draftEnd });
    closePopover();
  };

  const isCustom = Boolean(value.startDate && value.endDate);
  const label = formatDateRangeLabel(value);
  const maxDate = presetRange.end;

  return (
    <div className="relative inline-flex items-center">
      <button
        type="button"
        aria-label={`Select date range: ${label}`}
        {...({
          popovertarget: popoverId,
          popovertargetaction: "toggle",
        } as Record<string, string>)}
        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
          isCustom
            ? "border-indigo-300 bg-indigo-50 text-indigo-700"
            : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
        }`}
      >
        <Calendar className="h-3.5 w-3.5 shrink-0 opacity-70" aria-hidden="true" />
        <span className="whitespace-nowrap">{label}</span>
        <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-60" aria-hidden="true" />
      </button>

      <div
        ref={popoverRef}
        id={popoverId}
        {...({ popover: "auto" } as Record<string, string>)}
        className="metis-filter-popover w-72 rounded-xl border border-slate-200 bg-white p-3 text-xs text-slate-700 shadow-xl"
      >
        <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
          Relative Range
        </div>
        <p className="mt-0.5 text-slate-500">{timezone}</p>
        <div className="mt-1.5 grid grid-cols-2 gap-1.5">
          {RELATIVE_PRESETS.map((preset) => {
            const active = !isCustom && value.days === preset.days;
            return (
              <button
                key={preset.days}
                type="button"
                onClick={() => selectRelative(preset.days)}
                className={`inline-flex items-center justify-between rounded-lg border px-2.5 py-1.5 text-left font-medium transition ${
                  active
                    ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                }`}
              >
                <span>{preset.label}</span>
                {active && <Check className="h-3 w-3 text-indigo-600" aria-hidden="true" />}
              </button>
            );
          })}
        </div>

        <form onSubmit={applyCustom} className="mt-3 border-t border-slate-100 pt-3">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Custom Range
          </div>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <div>
              <label htmlFor={startId} className="block text-[11px] font-medium text-slate-600">
                Start date
              </label>
              <input
                id={startId}
                type="date"
                max={draftEnd || maxDate}
                value={draftStart}
                onChange={(e) => setDraftStart(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
              />
            </div>
            <div>
              <label htmlFor={endId} className="block text-[11px] font-medium text-slate-600">
                End date
              </label>
              <input
                id={endId}
                type="date"
                min={draftStart || undefined}
                max={maxDate}
                value={draftEnd}
                onChange={(e) => setDraftEnd(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>
          {error && (
            <p role="alert" className="mt-1.5 text-[11px] text-rose-600">
              {error}
            </p>
          )}
          <div className="mt-2.5 flex items-center justify-end gap-2">
            {isCustom && (
              <button
                type="button"
                onClick={() => selectRelative(defaultDays)}
                className="rounded-lg px-2.5 py-1 text-[11px] font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-700"
              >
                Reset to {defaultDays}d
              </button>
            )}
            <button
              type="submit"
              className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              Apply Range
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
