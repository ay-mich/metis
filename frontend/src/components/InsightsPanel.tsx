import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  Check,
  CheckCheck,
  ChevronDown,
  ChevronRight,
  HelpCircle,
  Info,
  Lightbulb,
  RotateCcw,
  Sparkles,
  Target,
  TrendingUp,
  Zap,
} from "lucide-react";
import { InfoTooltip } from "./InfoTooltip";
import type { InsightCard, InsightSeverity } from "../lib/api";

interface InsightsPanelProps {
  storageKey: string;
  title?: string;
  headline: string;
  highlights: InsightCard[];
  defaultOpen?: boolean;
  onActionClick?: (card: InsightCard) => void;
}

const SEVERITY_META: Record<
  InsightSeverity,
  {
    label: string;
    indicatorClass: string;
    metricClass: string;
    icon: typeof ArrowUpRight;
  }
> = {
  positive: {
    label: "Positive",
    indicatorClass: "bg-emerald-100 text-emerald-800",
    metricClass: "text-emerald-700",
    icon: ArrowUpRight,
  },
  info: {
    label: "Info",
    indicatorClass: "bg-indigo-100 text-indigo-800",
    metricClass: "text-indigo-700",
    icon: Info,
  },
  warning: {
    label: "Negative",
    indicatorClass: "bg-amber-100 text-amber-800",
    metricClass: "text-amber-700",
    icon: ArrowDownRight,
  },
  critical: {
    label: "Critical",
    indicatorClass: "bg-rose-100 text-rose-800",
    metricClass: "text-rose-700",
    icon: AlertTriangle,
  },
};

const KIND_META: Record<
  InsightCard["kind"],
  { label: string; icon: typeof Sparkles }
> = {
  forecast: { label: "Forecast", icon: TrendingUp },
  anomaly: { label: "Anomaly", icon: AlertTriangle },
  outlier: { label: "Outlier", icon: Zap },
  opportunity: { label: "Opportunity", icon: Lightbulb },
  trend: { label: "Trend", icon: TrendingUp },
  benchmark: { label: "Benchmark", icon: Target },
};

function loadDoneIds(doneKey: string): Set<string> {
  try {
    const raw = window.localStorage.getItem(doneKey);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return new Set(parsed.filter((v): v is string => typeof v === "string"));
    }
  } catch {
    // Ignore storage parse/access errors
  }
  return new Set();
}

function saveDoneIds(doneKey: string, ids: Set<string>): void {
  try {
    window.localStorage.setItem(doneKey, JSON.stringify(Array.from(ids)));
  } catch {
    // Ignore storage access errors
  }
}

export function InsightsPanel({
  storageKey,
  title = "Insights & Outliers",
  headline,
  highlights,
  defaultOpen = true,
  onActionClick,
}: InsightsPanelProps) {
  const openKey = `metis_insights_open_${storageKey}`;
  const doneKey = `metis_insights_done_${storageKey}`;

  const [isOpen, setIsOpen] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem(openKey);
      if (saved === "0") return false;
      if (saved === "1") return true;
    } catch {
      // Ignore storage access errors
    }
    return defaultOpen;
  });

  const [doneIds, setDoneIds] = useState<Set<string>>(() => loadDoneIds(doneKey));
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [showDone, setShowDone] = useState(false);

  const selectAllRef = useRef<HTMLInputElement | null>(null);

  const activeHighlights = useMemo(
    () => highlights.filter((h) => !doneIds.has(h.id)),
    [highlights, doneIds]
  );
  const doneHighlights = useMemo(
    () => highlights.filter((h) => doneIds.has(h.id)),
    [highlights, doneIds]
  );
  const visibleRows = showDone ? highlights : activeHighlights;

  // Keep selectedIds scoped to currently visible active rows
  const activeSelectedIds = useMemo(
    () => activeHighlights.filter((h) => selectedIds.has(h.id)).map((h) => h.id),
    [activeHighlights, selectedIds]
  );

  const allActiveSelected =
    activeHighlights.length > 0 && activeSelectedIds.length === activeHighlights.length;
  const someActiveSelected =
    activeSelectedIds.length > 0 && activeSelectedIds.length < activeHighlights.length;

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someActiveSelected;
    }
  }, [someActiveSelected]);

  const handleToggleOpen = (e: React.SyntheticEvent<HTMLDetailsElement>) => {
    const next = e.currentTarget.open;
    setIsOpen(next);
    try {
      window.localStorage.setItem(openKey, next ? "1" : "0");
    } catch {
      // Ignore storage access errors
    }
  };

  const updateDone = (updater: (prev: Set<string>) => Set<string>) => {
    setDoneIds((prev) => {
      const next = updater(new Set(prev));
      saveDoneIds(doneKey, next);
      return next;
    });
  };

  const markDone = (ids: string[]) => {
    if (ids.length === 0) return;
    updateDone((next) => {
      for (const id of ids) next.add(id);
      return next;
    });
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of ids) next.delete(id);
      return next;
    });
  };

  const restoreDone = (ids: string[]) => {
    if (ids.length === 0) return;
    updateDone((next) => {
      for (const id of ids) next.delete(id);
      return next;
    });
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (allActiveSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(activeHighlights.map((h) => h.id)));
    }
  };

  const toggleExpanded = (id: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const anomalyCount = activeHighlights.filter(
    (h) => h.kind === "anomaly" || h.severity === "critical" || h.severity === "warning"
  ).length;
  const positiveCount = activeHighlights.filter(
    (h) => h.severity === "positive" || h.kind === "opportunity"
  ).length;

  return (
    <section
      aria-label={title}
      className="metis-insights-panel rounded-xl border shadow-xs"
    >
      <details className="insights-disclosure" open={isOpen} onToggle={handleToggleOpen}>
        <summary className="metis-insights-summary flex cursor-pointer flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-3 text-left select-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <ChevronDown
              className="insights-chevron h-4 w-4 shrink-0 text-indigo-600"
              aria-hidden="true"
            />
            <span className="inline-flex shrink-0 items-center gap-1.5 text-xs font-semibold text-slate-900">
              <Sparkles className="h-3.5 w-3.5 text-indigo-600" aria-hidden="true" />
              {title}
            </span>
            <span
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
              }}
              className="inline-flex"
            >
              <InfoTooltip tooltipKey="insights_panel" />
            </span>
            <span className="hidden truncate text-xs text-slate-600 md:inline">
              — {headline}
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {activeHighlights.length > 0 ? (
              <span className="inline-flex items-center rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium tabular-nums text-slate-700">
                {activeHighlights.length} {activeHighlights.length === 1 ? "insight" : "insights"}
              </span>
            ) : (
              highlights.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                  <Check className="h-3 w-3" aria-hidden="true" />
                  All done
                </span>
              )
            )}
            {anomalyCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium tabular-nums text-amber-800">
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                {anomalyCount}
              </span>
            )}
            {positiveCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-medium tabular-nums text-emerald-800">
                <Lightbulb className="h-3 w-3" aria-hidden="true" />
                {positiveCount}
              </span>
            )}
            <span className="text-[11px] font-medium text-indigo-600">
              {isOpen ? "Hide" : "Show"}
            </span>
          </div>
        </summary>

        <div className="metis-insights-body border-t">
          {/* Toolbar: bulk selection, mark all as done, and show/restore done */}
          {highlights.length > 0 && (
            <div className="metis-insights-toolbar flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs">
              <div className="flex flex-wrap items-center gap-2.5">
                {activeSelectedIds.length > 0 ? (
                  <>
                    <span className="font-medium tabular-nums text-slate-700">
                      {activeSelectedIds.length} selected
                    </span>
                    <button
                      type="button"
                      onClick={() => markDone(activeSelectedIds)}
                      className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-indigo-700"
                    >
                      <Check className="h-3 w-3" aria-hidden="true" />
                      Mark selected done
                    </button>
                    <button
                      type="button"
                      onClick={() => setSelectedIds(new Set())}
                      className="text-[11px] font-medium text-slate-500 hover:text-slate-800"
                    >
                      Clear
                    </button>
                  </>
                ) : (
                  <p className="text-[11px] text-slate-600 md:hidden">{headline}</p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {doneHighlights.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setShowDone((v) => !v)}
                    aria-pressed={showDone}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
                  >
                    {showDone ? "Hide done" : `Show done (${doneHighlights.length})`}
                  </button>
                )}
                {doneHighlights.length > 0 && showDone && (
                  <button
                    type="button"
                    onClick={() => restoreDone(doneHighlights.map((h) => h.id))}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-indigo-600 hover:bg-slate-50"
                  >
                    <RotateCcw className="h-3 w-3" aria-hidden="true" />
                    Restore all
                  </button>
                )}
                {activeHighlights.length > 0 && (
                  <button
                    type="button"
                    onClick={() => markDone(activeHighlights.map((h) => h.id))}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <CheckCheck className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                    Mark all as done
                  </button>
                )}
              </div>
            </div>
          )}

          {highlights.length === 0 ? (
            <p className="px-4 py-4 text-xs text-slate-500">{headline}</p>
          ) : visibleRows.length === 0 ? (
            <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-4 text-xs text-slate-500">
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-4 w-4 text-emerald-600" aria-hidden="true" />
                All {highlights.length} insights marked as done.
              </span>
              <button
                type="button"
                onClick={() => restoreDone(doneHighlights.map((h) => h.id))}
                className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:text-indigo-800"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                Restore all
              </button>
            </div>
          ) : (
            <div
              tabIndex={0}
              role="region"
              aria-label={`${title} table`}
              className="overflow-x-auto focus-visible:outline-2 focus-visible:outline-indigo-600"
            >
              <table className="metis-insights-table w-full text-left text-xs">
                <thead className="metis-insights-thead border-b text-[11px] text-slate-500">
                  <tr>
                    <th scope="col" className="w-10 py-2 pl-4 pr-2">
                      <input
                        ref={selectAllRef}
                        type="checkbox"
                        aria-label="Select all active insights"
                        disabled={activeHighlights.length === 0}
                        checked={allActiveSelected}
                        onChange={toggleSelectAll}
                        className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 disabled:opacity-40"
                      />
                    </th>
                    <th scope="col" className="w-36 px-2 py-2 font-medium">
                      Signal
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      Insight
                    </th>
                    <th scope="col" className="w-32 px-3 py-2 text-right font-medium">
                      Metric
                    </th>
                    <th scope="col" className="w-24 px-2 py-2 text-right font-medium">
                      Details
                    </th>
                    <th scope="col" className="w-16 py-2 pl-2 pr-4 text-right font-medium">
                      Done
                    </th>
                  </tr>
                </thead>
                <tbody className="metis-insights-tbody divide-y">
                  {visibleRows.map((card) => {
                    const sev = SEVERITY_META[card.severity] ?? SEVERITY_META.info;
                    const SevIcon = sev.icon;
                    const kindMeta = KIND_META[card.kind] ?? KIND_META.benchmark;
                    const KindIcon = kindMeta.icon;
                    const isDone = doneIds.has(card.id);
                    const isSelected = selectedIds.has(card.id);
                    const isExpanded = expandedIds.has(card.id);

                    return (
                      <Fragment key={card.id}>
                        <tr
                          className={`metis-insight-row transition-colors ${
                            isDone ? "opacity-55" : ""
                          }`}
                        >
                          <td className="py-2.5 pl-4 pr-2 align-middle">
                            <input
                              type="checkbox"
                              aria-label={`Select ${card.title}`}
                              disabled={isDone}
                              checked={!isDone && isSelected}
                              onChange={() => toggleSelect(card.id)}
                              className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 disabled:opacity-40"
                            />
                          </td>

                          <td className="px-2 py-2.5 align-middle whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              <span
                                className={`inline-flex items-center gap-0.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${sev.indicatorClass}`}
                              >
                                <SevIcon className="h-3 w-3" aria-hidden="true" />
                                {sev.label}
                              </span>
                              <span className="inline-flex items-center gap-0.5 text-[10px] font-medium text-slate-500">
                                <KindIcon className="h-3 w-3" aria-hidden="true" />
                                {kindMeta.label}
                              </span>
                            </div>
                          </td>

                          <td className="px-3 py-2.5 align-middle">
                            <button
                              type="button"
                              onClick={() => toggleExpanded(card.id)}
                              aria-expanded={isExpanded}
                              className="group flex flex-col text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                            >
                              <span
                                className={`font-semibold text-slate-900 group-hover:text-indigo-600 ${
                                  isDone ? "line-through" : ""
                                }`}
                              >
                                {card.title}
                              </span>
                              <span className="mt-0.5 line-clamp-1 text-[11px] text-slate-500">
                                {card.detail}
                              </span>
                            </button>
                          </td>

                          <td className="px-3 py-2.5 text-right align-middle whitespace-nowrap">
                            <span className={`font-bold tabular-nums ${sev.metricClass}`}>
                              {card.metric}
                            </span>
                          </td>

                          <td className="px-2 py-2.5 text-right align-middle whitespace-nowrap">
                            <button
                              type="button"
                              onClick={() => toggleExpanded(card.id)}
                              aria-expanded={isExpanded}
                              aria-label={`${isExpanded ? "Hide" : "Show"} explanation for ${card.title}`}
                              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-indigo-600 hover:bg-indigo-50/70"
                            >
                              {isExpanded ? (
                                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                              )}
                              <span>Why?</span>
                            </button>
                          </td>

                          <td className="py-2.5 pl-2 pr-4 text-right align-middle whitespace-nowrap">
                            {isDone ? (
                              <button
                                type="button"
                                onClick={() => restoreDone([card.id])}
                                title="Restore insight"
                                aria-label={`Restore ${card.title}`}
                                className="inline-flex items-center justify-center rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-indigo-600"
                              >
                                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                            ) : (
                              <button
                                type="button"
                                onClick={() => markDone([card.id])}
                                title="Mark as done"
                                aria-label={`Mark ${card.title} as done`}
                                className="inline-flex items-center justify-center rounded-md p-1 text-slate-400 hover:bg-emerald-50 hover:text-emerald-700"
                              >
                                <Check className="h-4 w-4" aria-hidden="true" />
                              </button>
                            )}
                          </td>
                        </tr>

                        {isExpanded && (
                          <tr className="metis-insight-why-row">
                            <td colSpan={6} className="px-4 py-3">
                              <div className="flex flex-wrap items-start justify-between gap-3 pl-8">
                                <div className="max-w-3xl space-y-1.5">
                                  <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                                    <HelpCircle className="h-3.5 w-3.5 text-indigo-500" aria-hidden="true" />
                                    Why this matters
                                  </div>
                                  <p className="text-xs leading-relaxed text-slate-700">
                                    {card.detail}
                                  </p>
                                  {card.action && !(onActionClick && card.action_target) && (
                                    <p className="text-[11px] font-medium text-indigo-700">
                                      Suggested next step: {card.action}
                                    </p>
                                  )}
                                </div>

                                <div className="flex shrink-0 items-center gap-2">
                                  {onActionClick && card.action_target && card.action && (
                                    <button
                                      type="button"
                                      onClick={() => onActionClick(card)}
                                      className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-indigo-700"
                                    >
                                      {card.action}
                                      <ArrowRight className="h-3 w-3" aria-hidden="true" />
                                    </button>
                                  )}
                                  {!isDone && (
                                    <button
                                      type="button"
                                      onClick={() => markDone([card.id])}
                                      className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                                    >
                                      <Check className="h-3 w-3 text-emerald-600" aria-hidden="true" />
                                      Mark done
                                    </button>
                                  )}
                                </div>
                              </div>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </details>
    </section>
  );
}
