import { useId, type ReactNode } from "react";
import { InfoTooltip } from "../InfoTooltip";
import type { TooltipKey } from "../../lib/tooltips";
import { chartLegendItems } from "../../lib/chartLegend";
import { ChartLegend } from "./ChartLegend";

export interface ChartCardProps {
  id?: string;
  title: string;
  tooltipKey?: TooltipKey;
  subtitle?: ReactNode;
  headerRight?: ReactNode;
  footer?: ReactNode;
  plotClassName?: string;
  isEmpty?: boolean;
  emptyMessage?: string;
  children: ReactNode;
  className?: string;
}

export function ChartCard({
  id,
  title,
  tooltipKey,
  subtitle,
  headerRight,
  footer,
  plotClassName,
  isEmpty = false,
  emptyMessage = "No data available for this selection.",
  children,
  className = "",
}: ChartCardProps) {
  const titleId = useId();
  const legend = isEmpty ? [] : chartLegendItems(children);
  const plot = isEmpty
    ? <p className="py-12 text-center text-xs text-slate-400">{emptyMessage}</p>
    : children;
  return (
    <section
      id={id}
      aria-labelledby={titleId}
      className={`rounded-xl border border-slate-200 bg-white p-5 shadow-xs ${className}`.trim()}
    >
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5">
            <h2 id={titleId} className="text-sm font-semibold text-slate-900">{title}</h2>
            {tooltipKey && <InfoTooltip tooltipKey={tooltipKey} />}
          </div>
          {subtitle && <p className="mt-0.5 text-xs text-slate-500">{subtitle}</p>}
        </div>
        {headerRight && <div className="shrink-0">{headerRight}</div>}
      </div>

      {plotClassName ? (
        <div className={`${plotClassName}${isEmpty ? " grid place-items-center" : ""}`}>{plot}</div>
      ) : plot}
      {(legend.length > 0 || footer) && (
        <div className="mt-3 space-y-2">
          {legend.length > 0 && <ChartLegend items={legend} />}
          {footer}
        </div>
      )}
    </section>
  );
}
