import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, Search, X } from "lucide-react";
import { InfoTooltip } from "./InfoTooltip";
import type { TooltipKey } from "../lib/tooltips";

export interface Column<T> {
  key: string;
  label: string;
  tooltipKey?: TooltipKey;
  align?: "left" | "right";
  /** Value used for sorting AND default full-row search. */
  sortValue?: (row: T) => string | number | null | undefined;
  /** Optional extra search text (if omitted, sortValue is searched). */
  searchValue?: (row: T) => string;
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

interface DataTableProps<T> {
  title?: string;
  titleTooltipKey?: TooltipKey;
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string;
  defaultSortKey?: string;
  defaultSortDir?: "asc" | "desc";
  searchPlaceholder?: string;
  emptyMessage?: string;
  toolbarLeft?: ReactNode;
  toolbarRight?: ReactNode;
  onRowClick?: (row: T) => void;
  selection?: RowSelection<T>;
  selectAllLabel?: string;
}

export function DataTable<T>({
  title,
  titleTooltipKey,
  rows,
  columns,
  rowKey,
  defaultSortKey,
  defaultSortDir = "desc",
  searchPlaceholder = "Search all columns…",
  emptyMessage = "No matching records.",
  toolbarLeft,
  toolbarRight,
  onRowClick,
  selection,
  selectAllLabel,
}: DataTableProps<T>) {
  const [search, setSearch] = useState("");
  const [sortKey, setSortKey] = useState<string | null>(defaultSortKey ?? null);
  const [sortDir, setSortDir] = useState<"asc" | "desc">(defaultSortDir);

  const handleSort = (col: Column<T>) => {
    if (!col.sortValue) return;
    if (sortKey === col.key) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(col.key);
      setSortDir(col.align === "right" ? "desc" : "asc");
    }
  };

  const processedRows = useMemo(() => {
    const q = search.trim().toLowerCase();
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

    if (sortKey) {
      const activeCol = columns.find((c) => c.key === sortKey);
      if (activeCol?.sortValue) {
        const getter = activeCol.sortValue;
        const mult = sortDir === "asc" ? 1 : -1;
        list = [...list].sort((a, b) => {
          const av = getter(a);
          const bv = getter(b);
          if (av == null && bv == null) return 0;
          if (av == null) return 1;
          if (bv == null) return -1;
          if (typeof av === "number" && typeof bv === "number") {
            return (av - bv) * mult;
          }
          return String(av).localeCompare(String(bv), undefined, {
            numeric: true,
            sensitivity: "base",
          }) * mult;
        });
      }
    }

    return list;
  }, [rows, columns, search, sortKey, sortDir]);

  const selectVisible = useRef<HTMLInputElement>(null);
  const selectable = selection
    ? processedRows.filter((row) => selection.isSelectable?.(row) ?? true)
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

  return (
    <div className="min-w-0 rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-3">
          {title && (
            <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
              <span>{title}</span>
              {titleTooltipKey && <InfoTooltip tooltipKey={titleTooltipKey} />}
            </h2>
          )}
          {toolbarLeft}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {toolbarRight}
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={searchPlaceholder}
              aria-label={searchPlaceholder}
              className="w-52 rounded-md border border-slate-300 bg-white py-1.5 pl-8 pr-7 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none"
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch("")}
                aria-label="Clear search"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
          <span className="text-[11px] tabular-nums text-slate-400">
            {processedRows.length === rows.length
              ? `${rows.length} rows`
              : `${processedRows.length} of ${rows.length}`}
          </span>
        </div>
      </div>

      <div
        tabIndex={0}
        role="region"
        aria-label={title ? `${title} table` : "Data table"}
        className="overflow-x-auto focus-visible:outline-2 focus-visible:outline-indigo-600"
      >
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
            <tr>
              {selection && (
                <th scope="col" className="w-9 py-3 pl-3 pr-1">
                  <input ref={selectVisible} type="checkbox" aria-label={selection.selectAllLabel ?? selectAllLabel ?? "Select all visible rows"}
                    checked={allVisibleSelected} disabled={selectable.length === 0}
                    onChange={(event) => selectRows(selectable, event.target.checked)}
                    className="h-4 w-4 accent-indigo-600" />
                </th>
              )}
              {columns.map((col, idx) => {
                const isSorted = sortKey === col.key;
                const sortable = Boolean(col.sortValue);
                const pad = selection ? "px-2 sm:px-4" :
                  idx === 0
                    ? "px-5"
                    : idx === columns.length - 1
                      ? "px-5"
                      : "px-4";
                return (
                  <th
                    key={col.key}
                    scope="col"
                    aria-sort={
                      sortable
                        ? isSorted
                          ? sortDir === "asc"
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
                          className={`inline-flex items-center gap-1 font-medium transition hover:text-slate-900 ${
                            isSorted ? "text-indigo-700" : "text-slate-500"
                          } ${col.align === "right" ? "flex-row-reverse" : ""}`}
                        >
                          <span>{col.label}</span>
                          {isSorted ? (
                            sortDir === "asc" ? (
                              <ArrowUp className="h-3 w-3 shrink-0" />
                            ) : (
                              <ArrowDown className="h-3 w-3 shrink-0" />
                            )
                          ) : (
                            <ArrowUpDown className="h-3 w-3 shrink-0 opacity-60" />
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
          <tbody className="divide-y divide-slate-100">
            {processedRows.length === 0 ? (
              <tr>
                <td colSpan={columns.length + (selection ? 1 : 0)} className="px-5 py-8 text-center text-slate-400">
                  {emptyMessage}
                </td>
              </tr>
            ) : (
              processedRows.map((row) => (
                <tr
                  key={rowKey(row)}
                  onClick={
                    onRowClick
                      ? () => {
                          if (!window.getSelection()?.toString()) {
                            onRowClick(row);
                          }
                        }
                      : undefined
                  }
                  className={
                    onRowClick
                      ? "group cursor-pointer hover:bg-indigo-50/40"
                      : "hover:bg-slate-50/70"
                  }
                >
                  {selection && (
                    <td className="py-3 pl-3 pr-1" onClick={(event) => event.stopPropagation()}>
                      <input type="checkbox" aria-label={`Select ${selection.getLabel(row)}`}
                        checked={selection.selected.has(rowKey(row))}
                        disabled={selection.isSelectable?.(row) === false}
                        onChange={(event) => selectRows([row], event.target.checked)}
                        className="h-4 w-4 accent-indigo-600 disabled:opacity-40" />
                    </td>
                  )}
                  {columns.map((col, idx) => {
                    const pad = selection ? "px-2 sm:px-4" :
                      idx === 0
                        ? "px-5"
                        : idx === columns.length - 1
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
    </div>
  );
}
