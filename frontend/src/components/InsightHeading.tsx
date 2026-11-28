import type { ReactNode } from "react";
import { ArrowDown } from "lucide-react";
import { INSIGHT_PAGES, type InsightTab } from "../lib/insightPages";
import { PageHeading } from "./ui";
import { ReportExportLink } from "./ReportExportLink";
import { InfoTooltip } from "./InfoTooltip";

interface Props {
  page: InsightTab;
  actions?: ReactNode;
  sections?: Array<{ id: string; label: string }>;
}

export function InsightHeading({ page, actions, sections }: Props) {
  const { label, description } = INSIGHT_PAGES.find((item) => item.id === page)!;
  return (
    <div className="space-y-3">
      <PageHeading title={label} description={description} actions={<>{actions}<ReportExportLink /></>} />
      {sections && (
        <nav aria-label="On this page" className="flex flex-wrap items-center gap-2">
          {sections.map(({ id, label }) => (
            <a
              key={id}
              href={`#${id}`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-indigo-700 hover:bg-indigo-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              {label}
              <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          ))}
          <InfoTooltip tooltipKey="insight_section_links" />
        </nav>
      )}
    </div>
  );
}
