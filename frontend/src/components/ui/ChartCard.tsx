import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ChevronDown, Download, FileSpreadsheet, Image as ImageIcon } from "lucide-react";
import { InfoTooltip } from "../InfoTooltip";
import type { TooltipKey } from "../../lib/tooltips";
import { chartLegendItems } from "../../lib/chartLegend";
import { downloadCsv, type CsvExportData } from "../../lib/csv";
import { exportChartToPng, findChartSvg, slugifyExportFilename } from "../../lib/chartExport";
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
  exportFilename?: string;
  exportCsv?: () => CsvExportData;
  exportable?: boolean;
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
  exportFilename,
  exportCsv,
  exportable = true,
  children,
  className = "",
}: ChartCardProps) {
  const titleId = useId();
  const menuId = useId();
  const cardRef = useRef<HTMLElement>(null);
  const plotRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [hasSvg, setHasSvg] = useState(false);
  const [exportingPng, setExportingPng] = useState(false);

  const legend = isEmpty ? [] : chartLegendItems(children);
  const plot = isEmpty
    ? <p className="py-12 text-center text-xs text-slate-400">{emptyMessage}</p>
    : children;

  useEffect(() => {
    if (isEmpty || !exportable) {
      setHasSvg(false);
      return;
    }
    const el = plotRef.current;
    if (!el) return;
    const check = () => setHasSvg(Boolean(findChartSvg(el)));
    check();
    if (typeof MutationObserver === "undefined") return;
    const observer = new MutationObserver(check);
    observer.observe(el, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [isEmpty, exportable, children]);

  useEffect(() => {
    if (!menuOpen) return;
    const handlePointerDown = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [menuOpen]);

  const showExportMenu = !isEmpty && exportable && (hasSvg || Boolean(exportCsv));
  const baseFilename = exportFilename || slugifyExportFilename(title);

  const handleDownloadPng = async () => {
    setMenuOpen(false);
    setExportingPng(true);
    try {
      await exportChartToPng({
        container: plotRef.current,
        cardElement: cardRef.current,
        title,
        subtitle: typeof subtitle === "string" ? subtitle : undefined,
        legend,
        filename: baseFilename,
      });
    } finally {
      setExportingPng(false);
    }
  };

  const handleDownloadCsv = () => {
    if (!exportCsv) return;
    setMenuOpen(false);
    const { headers, rows } = exportCsv();
    downloadCsv(`${baseFilename}.csv`, headers, rows);
  };

  return (
    <section
      ref={cardRef}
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
        {(headerRight || showExportMenu) && (
          <div className="flex shrink-0 items-center gap-2">
            {headerRight}
            {showExportMenu && (
              <div ref={menuRef} className="relative inline-flex items-center gap-1">
                <button
                  type="button"
                  aria-label={`Export ${title}`}
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                  aria-controls={menuOpen ? menuId : undefined}
                  disabled={exportingPng}
                  onClick={() => setMenuOpen((open) => !open)}
                  className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-50"
                >
                  <Download className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{exportingPng ? "Exporting…" : "Export"}</span>
                  <ChevronDown className="h-3 w-3 shrink-0 opacity-70" aria-hidden="true" />
                </button>
                <InfoTooltip tooltipKey="chart_export" />
                {menuOpen && (
                  <div
                    id={menuId}
                    role="menu"
                    aria-label={`${title} export options`}
                    className="absolute right-0 top-full z-20 mt-1.5 min-w-40 rounded-lg border border-slate-200 bg-white py-1 shadow-lg"
                  >
                    {hasSvg && (
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => void handleDownloadPng()}
                        className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:bg-slate-50 focus-visible:outline-none"
                      >
                        <ImageIcon className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
                        <span>Download PNG</span>
                      </button>
                    )}
                    {exportCsv && (
                      <button
                        type="button"
                        role="menuitem"
                        onClick={handleDownloadCsv}
                        className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:bg-slate-50 focus-visible:outline-none"
                      >
                        <FileSpreadsheet className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
                        <span>Download CSV</span>
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      <div ref={plotRef} className={plotClassName ? `${plotClassName}${isEmpty ? " grid place-items-center" : ""}` : undefined}>
        {plot}
      </div>
      {(legend.length > 0 || footer) && (
        <div className="mt-3 space-y-2">
          {legend.length > 0 && <ChartLegend items={legend} />}
          {footer}
        </div>
      )}
    </section>
  );
}
