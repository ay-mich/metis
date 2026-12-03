import { ChevronLeft, ChevronRight } from "lucide-react";
import { InfoTooltip } from "./InfoTooltip";

export const DEFAULT_PAGE_SIZE = 25;
export const PAGE_SIZE_OPTIONS = [25, 50, 100] as const;

interface TablePaginationProps {
  total: number;
  offset: number;
  pageSize: number;
  itemCount: number;
  onOffsetChange: (nextOffset: number) => void;
  onPageSizeChange: (nextSize: number) => void;
  pageSizeOptions?: readonly number[];
  itemLabel?: string;
  loading?: boolean;
  hideIfSinglePage?: boolean;
}

export function TablePagination({
  total,
  offset,
  pageSize,
  itemCount,
  onOffsetChange,
  onPageSizeChange,
  pageSizeOptions = PAGE_SIZE_OPTIONS,
  itemLabel = "rows",
  loading = false,
  hideIfSinglePage = true,
}: TablePaginationProps) {
  const safePageSize = Math.max(1, pageSize);
  const safeTotal = Math.max(0, total);
  const safeOffset = Math.max(0, offset);
  const minSize = pageSizeOptions.length > 0 ? Math.min(...pageSizeOptions) : safePageSize;
  if (hideIfSinglePage && !loading && safeOffset === 0 && safeTotal <= minSize) {
    return null;
  }

  const totalPages = safeTotal === 0 ? 1 : Math.ceil(safeTotal / safePageSize);
  const maxValidOffset = safeTotal === 0 ? 0 : (totalPages - 1) * safePageSize;
  const currentPage =
    safeTotal === 0 ? 1 : Math.min(totalPages, Math.floor(safeOffset / safePageSize) + 1);
  const visibleCount =
    safeOffset >= safeTotal
      ? 0
      : Math.min(Math.max(0, itemCount), safePageSize, safeTotal - safeOffset);
  const startRow = safeTotal === 0 || visibleCount === 0 ? 0 : safeOffset + 1;
  const endRow =
    safeTotal === 0 || visibleCount === 0 ? 0 : Math.min(safeOffset + visibleCount, safeTotal);
  const canPrev = !loading && safeOffset > 0;
  const canNext = !loading && safeOffset + safePageSize < safeTotal;

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-xs text-slate-600">
      <div className="flex items-center gap-2 tabular-nums">
        <span>
          {safeTotal === 0
            ? `0 ${itemLabel}`
            : visibleCount === 0
              ? `Showing 0 of ${safeTotal.toLocaleString()} ${itemLabel}`
              : `Showing ${startRow.toLocaleString()}–${endRow.toLocaleString()} of ${safeTotal.toLocaleString()} ${itemLabel}`}
        </span>
        {loading && itemCount > 0 && (
          <span className="text-[11px] text-slate-400" role="status">
            Updating…
          </span>
        )}
      </div>

      <div className="flex items-center gap-3">
        <div className="inline-flex items-center gap-1.5 text-xs text-slate-500">
          <label className="inline-flex items-center gap-1.5">
            <span>Rows</span>
            <select
              aria-label="Rows per page"
              value={safePageSize}
              onChange={(e) => onPageSizeChange(Number(e.target.value))}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              {pageSizeOptions.map((size) => (
                <option key={size} value={size}>
                  {size}
                </option>
              ))}
            </select>
          </label>
          <InfoTooltip tooltipKey="table_rows_per_page" />
        </div>

        <div className="inline-flex items-center gap-1.5">
          <button
            type="button"
            onClick={() =>
              onOffsetChange(Math.min(Math.max(0, safeOffset - safePageSize), maxValidOffset))
            }
            disabled={!canPrev}
            aria-label="Previous page"
            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Prev
          </button>
          <span className="px-1 text-xs tabular-nums text-slate-500">
            Page {currentPage.toLocaleString()} of {totalPages.toLocaleString()}
          </span>
          <button
            type="button"
            onClick={() => onOffsetChange(safeOffset + safePageSize)}
            disabled={!canNext}
            aria-label="Next page"
            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
          >
            Next
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  );
}
