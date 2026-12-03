import { Button, InfoTooltip } from "./ui";

export const EXPORTER_CHART_PAGE_SIZE = 8;

export function ChartPagination({ page, total, onChange }: {
  page: number; total: number; onChange: (page: number) => void;
}) {
  const pages = Math.ceil(total / EXPORTER_CHART_PAGE_SIZE);
  if (pages <= 1) return null;
  return <nav aria-label="Chart results" className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
    <Button disabled={page === 0} onClick={() => onChange(page - 1)}>Previous</Button>
    <span aria-live="polite">{page + 1} of {pages}</span>
    <Button disabled={page + 1 >= pages} onClick={() => onChange(page + 1)}>Next</Button>
    <InfoTooltip tooltipKey="exporter_chart_results" />
  </nav>;
}
