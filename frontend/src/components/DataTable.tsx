import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, Download, Search, X } from "lucide-react";
import { InfoTooltip } from "./InfoTooltip";
import { DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS, TablePagination } from "./TablePagination";
import { downloadCsv, resolveTableCsvData, type CsvCell, type CsvExportData } from "../lib/csv";
import type { TooltipKey } from "../lib/tooltips";

export { resolveTableCsvData };

export interface Column<T> {
  key: string;
  label: string;
  tooltipKey?: TooltipKey;
  align?: "left" | "right";
  defaultSortDir?: "asc" | "desc";
  /** Value used for sorting AND default full-row search. */
  sortValue?: (row: T) => string | number | null | undefined;
  /** Optional extra search text (if omitted, sortValue is searched). */
  searchValue?: (row: T) => string;
  /** Optional value used for CSV export when `exportRows` is omitted. */
  exportValue?: (row: T) => CsvCell;
  /** Set to false to omit an action/decorative column from automatic CSV exports. */
  exportable?: boolean;
  render: (row: T) => ReactNode;
  headerClassName?: string;
  cellClassName?: string;
}

interface RowSelection<T> {
  selected: ReadonlySet<string>;
  onChange: (selected: Set<string>) => void;
  getLabel: (row: T) => string;
  isSelectable?: (row: T) => boolean;
  selectAllLabel?: string;
}

interface ServerPagination {
  total: number;
  offset: number;
  pageSize: number;
  onOffsetChange: (nextOffset: number) => void;
  onPageSizeChange: (nextSize: number) => void;
  loading?: boolean;
  hideIfSinglePage?: boolean;
}

interface DataTableProps<T> {
  title?: string;
  titleTooltipKey?: TooltipKey;
  headerBadge?: ReactNode;
  subHeader?: ReactNode;
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  defaultSortKey?: string;
  defaultSortDir?: "asc" | "desc";
  searchPlaceholder?: string;
  searchable?: boolean;
  emptyMessage?: string;
  toolbarLeft?: ReactNode;
  toolbarRight?: ReactNode;
  onRowClick?: (row: T) => void;
  selection?: RowSelection<T>;
  selectAllLabel?: string;
  defaultPageSize?: number;
  pageSizeOptions?: readonly number[];
  paginate?: boolean;
  itemLabel?: string;
  searchValue?: string;
  onSearchChange?: (value: string) => void;
  sortState?: { key: string; dir: "asc" | "desc" };
  onSortChange?: (key: string, dir: "asc" | "desc") => void;
  serverPagination?: ServerPagination;
  loading?: boolean;
  loadingMessage?: string;
  error?: string | null;
  onRetry?: () => void;
  tableClassName?: string;
  caption?: string;
  exportFilename?: string;
  exportRows?: (rows: T[]) => CsvExportData;
}

export function DataTable<T>({
  title,
  titleTooltipKey,
  headerBadge,
  subHeader,
  rows,
  columns,
  rowKey,
  defaultSortKey,
  defaultSortDir = "desc",
  searchPlaceholder = "Search all columns…",
  searchable = true,
  emptyMessage = "No matching records.",
  toolbarLeft,
  toolbarRight,
  onRowClick,
  selection,
  selectAllLabel,
  defaultPageSize = DEFAULT_PAGE_SIZE,
  pageSizeOptions = PAGE_SIZE_OPTIONS,
  paginate = true,
  itemLabel = "rows",
  searchValue,
  onSearchChange,
  sortState,
  onSortChange,
  serverPagination,
  loading = false,
  loadingMessage = "Loading…",
  error = null,
  onRetry,
  tableClassName,
  caption,
  exportFilename,
  exportRows,
}: DataTableProps<T>) {
  const [internalSearch, setInternalSearch] = useState("");
  const [internalSortKey, setInternalSortKey] = useState<string | null>(defaultSortKey ?? null);
  const [internalSortDir, setInternalSortDir] = useState<"asc" | "desc">(defaultSortDir);
  const [clientPageSize, setClientPageSize] = useState(defaultPageSize);
  const [clientOffset, setClientOffset] = useState(0);
  const [sortAnnouncement, setSortAnnouncement] = useState("");

  const isControlledSearch = searchValue !== undefined && onSearchChange !== undefined;
  const isControlledSort = sortState !== undefined && onSortChange !== undefined;

  const activeSearch = isControlledSearch ? searchValue : internalSearch;
  const activeSortKey = isControlledSort ? sortState.key : internalSortKey;
  const activeSortDir = isControlledSort ? sortState.dir : internalSortDir;

  const updateSearch = (nextValue: string) => {
    if (isControlledSearch) {
      onSearchChange(nextValue);
    } else {
      setInternalSearch(nextValue);
      setClientOffset(0);
    }
  };

  const handleSort = (col: Column<T>) => {
    const sortable = isControlledSort ? Boolean(col.sortValue || onSortChange) : Boolean(col.sortValue);
    if (!sortable) return;
    const defaultDir = col.defaultSortDir ?? (col.align === "right" ? "desc" : "asc");
    const nextDir: "asc" | "desc" =
      activeSortKey === col.key ? (activeSortDir === "asc" ? "desc" : "asc") : defaultDir;

    if (isControlledSort) {
      onSortChange(col.key, nextDir);
    } else {
      setInternalSortKey(col.key);
      setInternalSortDir(nextDir);
      setClientOffset(0);
    }
    setSortAnnouncement(`Sorted by ${col.label}, ${nextDir === "asc" ? "ascending" : "descending"}`);
  };

  const processedRows = useMemo(() => {
    const q = isControlledSearch ? "" : activeSearch.trim().toLowerCase();
    let list = rows;

    if (q) {
      list = rows.filter((row) =>
        columns.some((col) => {
          const text = col.searchValue
            ? col.searchValue(row)
            : col.sortValue
              ? String(col.sortValue(row) ?? "")
              : "";
          return text.toLowerCase().includes(q);
        })
      );
    }

    if (!isControlledSort && activeSortKey) {
      const activeCol = columns.find((c) => c.key === activeSortKey);
      if (activeCol?.sortValue) {
        const getter = activeCol.sortValue;
        const mult = activeSortDir === "asc" ? 1 : -1;
        list = [...list].sort((a, b) => {
          const av = getter(a);
          const bv = getter(b);
          if (av == null && bv == null) return 0;
          if (av == null) return 1;
          if (bv == null) return -1;
          if (typeof av === "number" && typeof bv === "number") {
            return (av - bv) * mult;
          }
          return (
            String(av).localeCompare(String(bv), undefined, {
              numeric: true,
              sensitivity: "base",
            }) * mult
          );
        });
      }
    }

    return list;
  }, [rows, columns, activeSearch, activeSortKey, activeSortDir, isControlledSearch, isControlledSort]);

  const useClientPagination = paginate && !serverPagination;
  const maxClientOffset =
    processedRows.length === 0
      ? 0
      : Math.floor((processedRows.length - 1) / clientPageSize) * clientPageSize;
  const effectiveClientOffset = Math.min(clientOffset, maxClientOffset);

  const visibleRows = useMemo(() => {
    if (!useClientPagination) return processedRows;
    return processedRows.slice(effectiveClientOffset, effectiveClientOffset + clientPageSize);
  }, [useClientPagination, processedRows, effectiveClientOffset, clientPageSize]);

  const selectVisible = useRef<HTMLInputElement>(null);
  const selectable = selection
    ? visibleRows.filter((row) => selection.isSelectable?.(row) ?? true)
    : [];
  const selectedVisible = selectable.filter((row) => selection?.selected.has(rowKey(row))).length;
  const allVisibleSelected = selectable.length > 0 && selectedVisible === selectable.length;
  useEffect(() => {
    if (selectVisible.current) {
      selectVisible.current.indeterminate = selectedVisible > 0 && !allVisibleSelected;
    }
  }, [selectedVisible, allVisibleSelected]);

  const selectRows = (items: T[], checked: boolean) => {
    if (!selection) return;
    const next = new Set(selection.selected);
    for (const row of items) {
      const key = rowKey(row);
      if (checked) next.add(key);
      else next.delete(key);
    }
    selection.onChange(next);
  };

  const handleExportCsv = () => {
    if (!exportFilename || processedRows.length === 0) return;
    const { headers, rows: csvRows } = resolveTableCsvData(columns, processedRows, exportRows);
    downloadCsv(exportFilename, headers, csvRows);
  };

  const colSpan = columns.length + (selection ? 1 : 0);

  return (
    <div className="min-w-0 rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-2.5">
          {title && (
            <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>{title}</span>
              {titleTooltipKey && <InfoTooltip tooltipKey={titleTooltipKey} />}
            </h2>
          )}
          {headerBadge}
          {toolbarLeft}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {toolbarRight}
          {exportFilename && (
            <span className="inline-flex items-center gap-1">
              <button
                type="button"
                onClick={handleExportCsv}
                disabled={loading || processedRows.length === 0}
                aria-label={`Export ${title ?? "table"} as CSV`}
                title="Export current table rows as CSV"
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Download className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>CSV</span>
              </button>
              <InfoTooltip tooltipKey="table_export_csv" />
            </span>
          )}
          {searchable && <div className="relative">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <input
              type="text"
              value={activeSearch}
              onChange={(e) => updateSearch(e.target.value)}
              placeholder={searchPlaceholder}
              aria-label={searchPlaceholder}
              className="w-52 rounded-md border border-slate-300 bg-white py-1.5 pl-8 pr-7 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
            />
            {activeSearch && (
              <button
                type="button"
                onClick={() => updateSearch("")}
                aria-label="Clear search"
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded text-slate-400 hover:text-slate-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>}
          <span className="text-[11px] tabular-nums text-slate-400">
            {serverPagination
              ? `${serverPagination.total.toLocaleString()} ${itemLabel}`
              : processedRows.length === rows.length
                ? `${rows.length.toLocaleString()} ${itemLabel}`
                : `${processedRows.length.toLocaleString()} of ${rows.length.toLocaleString()}`}
          </span>
        </div>
      </div>

      {subHeader}

      <div role="status" className="sr-only">
        {sortAnnouncement}
      </div>

      {error ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 px-5 py-6 text-xs text-rose-700"
        >
          <span>{error}</span>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 font-medium text-rose-700 hover:bg-rose-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-rose-600"
            >
              Retry
            </button>
          )}
        </div>
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-label={title ? `${title} table` : "Data table"}
          className="overflow-x-auto focus-visible:outline-2 focus-visible:outline-indigo-600"
        >
          <table className={`w-full text-left text-xs ${tableClassName ?? ""}`}>
            {caption && <caption className="sr-only">{caption}</caption>}
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                {selection && (
                  <th scope="col" className="w-9 py-3 pl-3 pr-1">
                    <input
                      ref={selectVisible}
                      type="checkbox"
                      aria-label={selection.selectAllLabel ?? selectAllLabel ?? "Select all visible rows"}
                      checked={allVisibleSelected}
                      disabled={selectable.length === 0}
                      onChange={(event) => selectRows(selectable, event.target.checked)}
                      className="h-4 w-4 accent-indigo-600"
                    />
                  </th>
                )}
                {columns.map((col, idx) => {
                  const isSorted = activeSortKey === col.key;
                  const sortable = Boolean(col.sortValue);
                  const pad = selection
                    ? "px-2 sm:px-4"
                    : idx === 0 || idx === columns.length - 1
                      ? "px-5"
                      : "px-4";
                  return (
                    <th
                      key={col.key}
                      scope="col"
                      aria-sort={
                        sortable
                          ? isSorted
                            ? activeSortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                          : undefined
                      }
                      className={`${pad} py-3 font-medium ${
                        col.align === "right" ? "text-right" : "text-left"
                      } ${col.headerClassName ?? ""}`}
                    >
                      <div
                        className={`inline-flex items-center gap-1 ${
                          col.align === "right" ? "justify-end" : ""
                        }`}
                      >
                        {sortable ? (
                          <button
                            type="button"
                            onClick={() => handleSort(col)}
                            className={`inline-flex items-center gap-1 rounded font-medium transition hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
                              isSorted ? "text-indigo-700" : "text-slate-500"
                            } ${col.align === "right" ? "flex-row-reverse" : ""}`}
                          >
                            <span>{col.label}</span>
                            {isSorted ? (
                              activeSortDir === "asc" ? (
                                <ArrowUp className="h-3 w-3 shrink-0" aria-hidden="true" />
                              ) : (
                                <ArrowDown className="h-3 w-3 shrink-0" aria-hidden="true" />
                              )
                            ) : (
                              <ArrowUpDown className="h-3 w-3 shrink-0 opacity-60" aria-hidden="true" />
                            )}
                          </button>
                        ) : (
                          <span>{col.label}</span>
                        )}
                        {col.tooltipKey && <InfoTooltip tooltipKey={col.tooltipKey} />}
                      </div>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody
              className={`divide-y divide-slate-100 transition-opacity ${
                loading && visibleRows.length > 0 ? "opacity-55" : ""
              }`}
            >
              {loading && visibleRows.length === 0 ? (
                <tr>
                  <td colSpan={colSpan} className="px-5 py-8 text-center text-slate-400">
                    {loadingMessage}
                  </td>
                </tr>
              ) : visibleRows.length === 0 ? (
                <tr>
                  <td colSpan={colSpan} className="px-5 py-8 text-center text-slate-400">
                    {emptyMessage}
                  </td>
                </tr>
              ) : (
                visibleRows.map((row) => (
                  <tr
                    key={rowKey(row)}
                    tabIndex={onRowClick ? 0 : undefined}
                    onClick={
                      onRowClick
                        ? () => {
                            if (!window.getSelection()?.toString()) {
                              onRowClick(row);
                            }
                          }
                        : undefined
                    }
                    onKeyDown={
                      onRowClick
                        ? (e) => {
                            if (e.target !== e.currentTarget) return;
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              onRowClick(row);
                            }
                          }
                        : undefined
                    }
                    className={
                      onRowClick
                        ? "group cursor-pointer hover:bg-indigo-50/40 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-indigo-600"
                        : "hover:bg-slate-50/70"
                    }
                  >
                    {selection && (
                      <td className="py-3 pl-3 pr-1" onClick={(event) => event.stopPropagation()}>
                        <input
                          type="checkbox"
                          aria-label={`Select ${selection.getLabel(row)}`}
                          checked={selection.selected.has(rowKey(row))}
                          disabled={selection.isSelectable?.(row) === false}
                          onChange={(event) => selectRows([row], event.target.checked)}
                          className="h-4 w-4 accent-indigo-600 disabled:opacity-40"
                        />
                      </td>
                    )}
                    {columns.map((col, idx) => {
                      const pad = selection
                        ? "px-2 sm:px-4"
                        : idx === 0 || idx === columns.length - 1
                          ? "px-5"
                          : "px-4";
                      return (
                        <td
                          key={col.key}
                          className={`${pad} py-3 ${
                            col.align === "right" ? "text-right" : "text-left"
                          } ${col.cellClassName ?? ""}`}
                        >
                          {col.render(row)}
                        </td>
                      );
                    })}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}

      {serverPagination ? (
        <TablePagination
          total={serverPagination.total}
          offset={serverPagination.offset}
          pageSize={serverPagination.pageSize}
          itemCount={visibleRows.length}
          onOffsetChange={serverPagination.onOffsetChange}
          onPageSizeChange={serverPagination.onPageSizeChange}
          pageSizeOptions={pageSizeOptions}
          itemLabel={itemLabel}
          loading={serverPagination.loading ?? loading}
          hideIfSinglePage={serverPagination.hideIfSinglePage ?? true}
        />
      ) : useClientPagination ? (
        <TablePagination
          total={processedRows.length}
          offset={effectiveClientOffset}
          pageSize={clientPageSize}
          itemCount={visibleRows.length}
          onOffsetChange={setClientOffset}
          onPageSizeChange={(nextSize) => {
            setClientPageSize(nextSize);
            setClientOffset(0);
          }}
          pageSizeOptions={pageSizeOptions}
          itemLabel={itemLabel}
          hideIfSinglePage={true}
        />
      ) : null}
    </div>
  );
}
