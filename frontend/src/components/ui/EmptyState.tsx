import type { ReactNode } from "react";
import { FilterX, Settings2 } from "lucide-react";
import { InfoTooltip } from "../InfoTooltip";
import { Button } from "./Button";

export interface EmptyStateProps {
  title: string;
  description: string;
  hasActiveFilters?: boolean;
  onClearFilters?: () => void;
  onOpenSetup?: () => void;
  canConfigure?: boolean;
  icon?: ReactNode;
  actions?: ReactNode;
}

export function EmptyState({
  title,
  description,
  hasActiveFilters = false,
  onClearFilters,
  onOpenSetup,
  canConfigure = true,
  icon,
  actions,
}: EmptyStateProps) {
  const showClear = hasActiveFilters && Boolean(onClearFilters);
  const showSetup = !hasActiveFilters && canConfigure && Boolean(onOpenSetup);
  const hasAnyAction = showClear || showSetup || Boolean(actions);

  return (
    <section className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center shadow-xs">
      {icon && (
        <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-slate-100 text-slate-500">
          {icon}
        </div>
      )}
      <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
      <p className="mx-auto mt-1 max-w-md text-xs text-slate-500">{description}</p>
      {hasAnyAction && (
        <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
          {actions}
          {showClear && onClearFilters && (
            <span className="inline-flex items-center gap-1">
              <Button variant="primary" onClick={onClearFilters}>
                <FilterX className="h-3.5 w-3.5" aria-hidden="true" />
                Clear active filters
              </Button>
              <InfoTooltip tooltipKey="empty_state_clear_filters" />
            </span>
          )}
          {showSetup && onOpenSetup && (
            <span className="inline-flex items-center gap-1">
              <Button variant="secondary" onClick={onOpenSetup}>
                <Settings2 className="h-3.5 w-3.5" aria-hidden="true" />
                Open Agent Setup
              </Button>
              <InfoTooltip tooltipKey="empty_state_open_setup" />
            </span>
          )}
        </div>
      )}
    </section>
  );
}
