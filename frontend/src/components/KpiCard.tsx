import type { ReactNode } from "react";

interface KpiCardProps {
  label: string;
  value: string;
  subtext?: string;
  accent?: "default" | "emerald" | "amber" | "indigo";
  icon?: ReactNode;
}

const ACCENT_STYLES: Record<NonNullable<KpiCardProps["accent"]>, string> = {
  default: "text-slate-900",
  emerald: "text-emerald-600",
  amber: "text-amber-600",
  indigo: "text-indigo-600",
};

export function KpiCard({ label, value, subtext, accent = "default", icon }: KpiCardProps) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</span>
        {icon && <span className="text-slate-400">{icon}</span>}
      </div>
      <div className={`mt-2 text-2xl font-semibold tabular-nums ${ACCENT_STYLES[accent]}`}>
        {value}
      </div>
      {subtext && <p className="mt-1 text-xs text-slate-500">{subtext}</p>}
    </div>
  );
}
