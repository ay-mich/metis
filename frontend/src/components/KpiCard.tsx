import type { ReactNode } from "react";
import { InfoTooltip } from "./InfoTooltip";
import type { KpiDelta, KpiDeltaTone } from "../lib/periodDelta";
import type { TooltipKey } from "../lib/tooltips";

interface KpiCardProps {
  label: string;
  value: string;
  subtext?: ReactNode;
  delta?: KpiDelta;
  accent?: "default" | "emerald" | "amber" | "indigo";
  icon?: ReactNode;
  tooltipKey?: TooltipKey;
}

const ACCENT_STYLES: Record<NonNullable<KpiCardProps["accent"]>, string> = {
  default: "text-slate-900",
  emerald: "text-emerald-600",
  amber: "text-amber-600",
  indigo: "text-indigo-600",
};

const DELTA_TONE_STYLES: Record<KpiDeltaTone, string> = {
  positive: "bg-emerald-50 text-emerald-700",
  negative: "bg-rose-50 text-rose-700",
  neutral: "bg-slate-100 text-slate-700",
  muted: "bg-slate-100 text-slate-500",
};

export function KpiCard({
  label,
  value,
  subtext,
  delta,
  accent = "default",
  icon,
  tooltipKey,
}: KpiCardProps) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-medium uppercase tracking-wide text-slate-500">
          <span>{label}</span>
          {tooltipKey && <InfoTooltip tooltipKey={tooltipKey} />}
        </span>
        {icon && <span className="text-slate-400">{icon}</span>}
      </div>
      <div className={`mt-2 text-2xl font-semibold tabular-nums ${ACCENT_STYLES[accent]}`}>
        {value}
      </div>
      {delta && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
          <span
            aria-label={delta.ariaLabel}
            title={delta.ariaLabel}
            className={`inline-flex items-center rounded-full px-2 py-0.5 font-medium tabular-nums ${DELTA_TONE_STYLES[delta.tone]}`}
          >
            {delta.label}
          </span>
          {delta.context && <span className="text-slate-500">{delta.context}</span>}
        </div>
      )}
      {subtext && <p className="mt-1 text-xs text-slate-500">{subtext}</p>}
    </div>
  );
}
