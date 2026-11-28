import { useId, type ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import { InfoTooltip } from "../InfoTooltip";
import type { TooltipKey } from "../../lib/tooltips";

export function SettingsSection({ title, description, icon: Icon, tooltipKey, children }: {
  title: string;
  description?: string;
  icon?: LucideIcon;
  tooltipKey?: TooltipKey;
  children: ReactNode;
}) {
  const titleId = useId();
  return (
    <section aria-labelledby={titleId} className="space-y-4 rounded-xl border border-slate-200 bg-white p-4 shadow-xs sm:p-5">
      <header>
        <div className="flex items-center gap-2">
          {Icon && <Icon className="h-4 w-4 text-indigo-600" aria-hidden="true" />}
          <h2 id={titleId} className="text-sm font-semibold text-slate-900">{title}</h2>
          {tooltipKey && <InfoTooltip tooltipKey={tooltipKey} />}
        </div>
        {description && <p className="mt-1 text-xs text-slate-500">{description}</p>}
      </header>
      {children}
    </section>
  );
}

export function SettingsRow({ label, htmlFor, description, tooltipKey, children }: {
  label: string;
  htmlFor: string;
  description?: string;
  tooltipKey?: TooltipKey;
  children: ReactNode;
}) {
  return (
    <div className="grid gap-2 py-3 first:pt-0 last:pb-0 sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:items-start sm:gap-5">
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 text-xs font-medium text-slate-800">
          <label htmlFor={htmlFor}>{label}</label>
          {tooltipKey && <InfoTooltip tooltipKey={tooltipKey} />}
        </div>
        {description && <p className="mt-1 text-xs text-slate-500">{description}</p>}
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

export const settingsControlClass = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus-visible:outline-2 focus-visible:outline-indigo-600";
