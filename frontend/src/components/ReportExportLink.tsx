import { Download } from "lucide-react";
import { isPlainLeftClick } from "../lib/router";
import { getTooltip } from "../lib/tooltips";

export function ReportExportLink({ href, onNavigate }: { href: string; onNavigate: () => void }) {
  return (
    <a
      href={href}
      aria-label="Export data"
      title={getTooltip("report_export_link").text}
      onClick={(event) => {
        if (isPlainLeftClick(event)) {
          event.preventDefault();
          onNavigate();
        }
      }}
      className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
    >
      <Download className="h-4 w-4" aria-hidden="true" />
    </a>
  );
}
