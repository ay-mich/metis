import type { ReactNode } from "react";
import { InfoTooltip } from "./InfoTooltip";
import type { TooltipKey } from "../lib/tooltips";

interface KpiCardProps {
  label: string;
  value: string;
  subtext?: ReactNode;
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

export function KpiCard({
  label,
  value,
  subtext,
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
      {subtext && <p className="mt-1 text-xs text-slate-500">{subtext}</p>}
    </div>
  );
}
