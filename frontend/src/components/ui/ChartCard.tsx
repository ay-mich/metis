import type { ReactNode } from "react";
import { InfoTooltip } from "../InfoTooltip";
import type { TooltipKey } from "../../lib/tooltips";

export interface ChartCardProps {
  title: string;
  tooltipKey?: TooltipKey;
  icon?: ReactNode;
  subtitle?: ReactNode;
  headerRight?: ReactNode;
  isEmpty?: boolean;
  emptyMessage?: string;
  children: ReactNode;
  className?: string;
}

export function ChartCard({
  title,
  tooltipKey,
  icon,
  subtitle,
  headerRight,
  isEmpty = false,
  emptyMessage = "No data available for this selection.",
  children,
  className = "",
}: ChartCardProps) {
  return (
    <section
      className={`rounded-xl border border-slate-200 bg-white p-5 shadow-xs ${className}`.trim()}
    >
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5">
            {icon && <span className="shrink-0 text-indigo-600">{icon}</span>}
            <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
            {tooltipKey && <InfoTooltip tooltipKey={tooltipKey} />}
          </div>
          {subtitle && <p className="mt-0.5 text-xs text-slate-500">{subtitle}</p>}
        </div>
        {headerRight && <div className="shrink-0">{headerRight}</div>}
      </div>

      {isEmpty ? (
        <p className="py-12 text-center text-xs text-slate-400">{emptyMessage}</p>
      ) : (
        children
      )}
    </section>
  );
}
