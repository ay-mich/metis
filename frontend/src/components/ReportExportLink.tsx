import { createContext, useContext } from "react";
import { Download } from "lucide-react";
import type { AdoptionInterval } from "../lib/api";
import { isPlainLeftClick } from "../lib/router";
import { InfoTooltip } from "./InfoTooltip";

export interface ReportExportDestination {
  href: string;
  open: (adoptionInterval?: AdoptionInterval) => void;
  buildHref?: (adoptionInterval?: AdoptionInterval) => string;
}

export const ReportExportContext = createContext<ReportExportDestination | null>(null);

export function ReportExportLink({ adoptionInterval }: { adoptionInterval?: AdoptionInterval } = {}) {
  const destination = useContext(ReportExportContext);
  if (!destination) return null;

  const href = adoptionInterval && destination.buildHref
    ? destination.buildHref(adoptionInterval)
    : destination.href;

  return (
    <div className="inline-flex items-center gap-1">
      <a href={href}
        onClick={(event) => {
          if (isPlainLeftClick(event)) {
            event.preventDefault();
            destination.open(adoptionInterval);
          }
        }}
        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
        <Download className="h-3.5 w-3.5" aria-hidden="true" />
        Export data
      </a>
      <InfoTooltip tooltipKey="report_export_link" />
    </div>
  );
}
