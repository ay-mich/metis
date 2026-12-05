import { useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  Check,
  CheckCheck,
  Info,
  Lightbulb,
  RotateCcw,
  Target,
  TrendingUp,
  Zap,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { localizeCopy } from "../i18n";
import { formatInsightMoney } from "../lib/money";
import { isPlainLeftClick } from "../lib/router";
import {
  getInsightReviewRevision, readReviewedInsights, subscribeInsightReview, updateReviewedInsights,
  type InsightGroup,
} from "../lib/insightReview";
import { InfoTooltip } from "./InfoTooltip";
import { getApiWorkspace, getApiWorkspaceSlug, type InsightCard, type InsightSeverity } from "../lib/api";

interface InsightPanelBase {
  title?: string;
  headline: string;
  onActionClick?: (card: InsightCard) => void;
  onSourceClick?: (href: string) => void;
  showAllByDefault?: boolean;
}
type InsightsPanelProps = InsightPanelBase & (
  | { storageKey: string; highlights: InsightCard[]; groups?: never }
  | { groups: readonly InsightGroup[]; storageKey?: never; highlights?: never }
);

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
    label: "Warning",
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
  { label: string; icon: typeof TrendingUp }
> = {
  forecast: { label: "Forecast", icon: TrendingUp },
  anomaly: { label: "Anomaly", icon: AlertTriangle },
  outlier: { label: "Outlier", icon: Zap },
  opportunity: { label: "Opportunity", icon: Lightbulb },
  trend: { label: "Trend", icon: TrendingUp },
  benchmark: { label: "Benchmark", icon: Target },
};

export function InsightsPanel({
  storageKey,
  title = "Insights & Outliers",
  headline,
  highlights,
  groups = storageKey ? [{ storageKey, highlights }] : [],
  onActionClick,
  onSourceClick,
  showAllByDefault = false,
}: InsightsPanelProps) {
  const { i18n } = useTranslation();
  const loc = (text: string) => localizeCopy(formatInsightMoney(text), i18n.language);
  const scope = { workspace: getApiWorkspace(), slug: getApiWorkspaceSlug() };
  useSyncExternalStore(subscribeInsightReview, getInsightReviewRevision);

  const titleId = useId();
  const tableId = useId();
  const [showAll, setShowAll] = useState(showAllByDefault);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [showDone, setShowDone] = useState(false);
  const selectAllRef = useRef<HTMLInputElement | null>(null);

  const findings = groups.flatMap(({ storageKey: report, highlights: cards, source }) => {
    const reviewed = readReviewedInsights(scope, report);
    return cards.map((card) => ({
      card, report, source, key: JSON.stringify([report, card.id]), isDone: reviewed.has(card.id),
    }));
  });
  const activeHighlights = findings.filter((row) => !row.isDone);
  const doneHighlights = findings.filter((row) => row.isDone);
  const showingDone = showDone && doneHighlights.length > 0;
  const rows = showingDone ? doneHighlights : activeHighlights;
  const visibleRows = showAll ? rows : rows.slice(0, 3);
  const selectableRows = showingDone ? [] : visibleRows;
  const activeSelected = selectableRows.filter((row) => selectedIds.has(row.key));

  const allActiveSelected =
    selectableRows.length > 0 && activeSelected.length === selectableRows.length;
  const someActiveSelected = activeSelected.length > 0 && !allActiveSelected;

  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = someActiveSelected;
  }, [someActiveSelected, visibleRows.length]);

  function setReviewed(items: typeof findings, reviewed: boolean) {
    const changes = new Map<string, string[]>();
    for (const { report, card } of items) {
      const ids = changes.get(report);
      if (ids) ids.push(card.id);
      else changes.set(report, [card.id]);
    }
    if (reviewed || items.length === doneHighlights.length) setShowDone(false);
    updateReviewedInsights(scope, changes, reviewed);
    setSelectedIds(new Set());
  }

  function toggleSelect(key: string) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  function toggleSelectAll() {
    setSelectedIds(new Set(allActiveSelected ? [] : selectableRows.map((row) => row.key)));
  }

  const hasHeaderActions =
    activeSelected.length > 0 ||
    doneHighlights.length > 0 ||
    (showAll && !showingDone && activeHighlights.length > (showAllByDefault ? 1 : 3));

  return (
    <section
      aria-labelledby={titleId}
      className="min-w-0 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs"
    >
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
        <div className="min-w-0">
          <h2
            id={titleId}
            className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900"
          >
            <span>{localizeCopy(title, i18n.language)}</span>
            <InfoTooltip tooltipKey="insights_panel" />
          </h2>
          <p className="mt-0.5 text-xs leading-relaxed text-slate-500">
            {loc(headline)}
          </p>
        </div>

        {hasHeaderActions && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {activeSelected.length > 0 && (
              <button
                type="button"
                onClick={() => setReviewed(activeSelected, true)}
                className="rounded-md px-2.5 py-1 font-medium text-indigo-700 hover:bg-indigo-50"
              >
                Mark {activeSelected.length} selected done
              </button>
            )}
            {doneHighlights.length > 0 && (
              <button
                type="button"
                aria-pressed={showingDone}
                onClick={() => {
                  setShowDone((previous) => !previous);
                  setShowAll(showAllByDefault);
                  setSelectedIds(new Set());
                }}
                className="rounded-md px-2.5 py-1 font-medium text-indigo-700 hover:bg-indigo-50"
              >
                {showingDone ? "Show open" : `Show reviewed (${doneHighlights.length})`}
              </button>
            )}
            {showingDone && doneHighlights.length > 1 && (
              <button
                type="button"
                onClick={() => setReviewed(doneHighlights, false)}
                className="rounded-md px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50"
              >
                Restore all
              </button>
            )}
            {!showingDone && showAll && activeHighlights.length > (showAllByDefault ? 1 : 3) && (
              <button
                type="button"
                onClick={() => setReviewed(activeHighlights, true)}
                className="inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50"
              >
                <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
                Mark all done
              </button>
            )}
          </div>
        )}
      </header>

      <div id={tableId}>
        {visibleRows.length === 0 ? (
          <p className="px-5 py-6 text-xs text-slate-500" role="status">
            {findings.length === 0
              ? "No findings for the current filters."
              : "All findings are marked as done."}
          </p>
        ) : (
          <table className="w-full table-fixed text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                <th scope="col" className="w-10 py-3 pl-5">
                  <input
                    ref={selectAllRef}
                    type="checkbox"
                    aria-label="Select visible insights"
                    disabled={selectableRows.length === 0}
                    checked={allActiveSelected}
                    onChange={toggleSelectAll}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600 disabled:opacity-40"
                  />
                </th>
                <th scope="col" className="py-3 pr-3 font-medium">
                  Finding {onSourceClick && <span className="font-normal">/ Report</span>}
                </th>
                <th scope="col" className="w-16 py-3 pr-5 text-center font-medium">Done</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {visibleRows.map((row) => {
                const { card, isDone, key, source } = row;
                const sev = SEVERITY_META[card.severity];
                const SevIcon = sev.icon;
                const kind = KIND_META[card.kind];
                const KindIcon = kind.icon;
                return (
                  <tr key={key} className="hover:bg-slate-50/70">
                    <td className="py-3.5 pl-5 align-top">
                      <input
                        type="checkbox"
                        aria-label={`Select ${card.title}`}
                        disabled={isDone}
                        checked={!isDone && selectedIds.has(key)}
                        onChange={() => toggleSelect(key)}
                        className="h-3.5 w-3.5 rounded border-slate-300 text-indigo-600 disabled:opacity-40"
                      />
                    </td>
                    <td className="break-words py-3.5 pr-3 align-top">
                      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                        <span className={`font-semibold text-slate-900 ${isDone ? "line-through" : ""}`}>
                          {localizeCopy(card.title, i18n.language)}
                        </span>
                        <span className={`font-bold tabular-nums ${sev.metricClass}`}>
                          {loc(card.metric)}
                        </span>
                      </div>
                      <p className="mt-1 max-w-4xl leading-relaxed text-slate-600">
                        {loc(card.detail)}
                      </p>
                      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${sev.indicatorClass}`}
                        >
                          <SevIcon className="h-3 w-3" aria-hidden="true" />
                          {sev.label}
                        </span>
                        <span className="inline-flex items-center gap-1 text-[10px] text-slate-500">
                          <KindIcon className="h-3 w-3" aria-hidden="true" />
                          {kind.label}
                        </span>
                      </div>
                      {source && (
                        <a
                          href={source.href}
                          className="mt-2 inline-flex items-center gap-1 rounded font-medium text-indigo-700 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                          onClick={(event) => {
                            if (!onSourceClick || !isPlainLeftClick(event)) return;
                            event.preventDefault();
                            onSourceClick(source.href);
                          }}
                        >
                          {source.label}
                          <ArrowRight className="h-3 w-3" aria-hidden="true" />
                        </a>
                      )}
                      {card.action &&
                        (onActionClick && card.action_target ? (
                          <button
                            type="button"
                            onClick={() => onActionClick(card)}
                            className="mt-2 inline-flex items-center gap-1 rounded font-medium text-indigo-700 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                          >
                            {loc(card.action)}
                            <ArrowRight className="h-3 w-3" aria-hidden="true" />
                          </button>
                        ) : (
                          <p className="mt-2 max-w-4xl font-medium text-slate-700">
                            {loc(card.action)}
                          </p>
                        ))}
                    </td>
                    <td className="py-3 pr-5 text-center align-top">
                      <button
                        type="button"
                        onClick={() => setReviewed([row], !isDone)}
                        title={isDone ? "Restore insight" : "Mark as done"}
                        aria-label={isDone ? `Restore ${card.title}` : `Mark ${card.title} as done`}
                        className="inline-flex h-8 w-8 items-center justify-center rounded-md text-slate-500 hover:bg-indigo-50 hover:text-indigo-700 focus-visible:outline-2 focus-visible:outline-indigo-600"
                      >
                        {isDone ? (
                          <RotateCcw className="h-4 w-4" aria-hidden="true" />
                        ) : (
                          <Check className="h-4 w-4" aria-hidden="true" />
                        )}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {!showAllByDefault && rows.length > 3 && (
        <div className="border-t border-slate-200 px-5 py-2.5">
          <button
            type="button"
            aria-expanded={showAll}
            aria-controls={tableId}
            onClick={() => {
              setShowAll((previous) => !previous);
              setSelectedIds(new Set());
            }}
            className="rounded px-2 py-1 text-xs font-semibold text-indigo-700 hover:bg-indigo-50 focus-visible:outline-2 focus-visible:outline-indigo-600"
          >
            {showAll
              ? "Show fewer findings"
              : `Show ${rows.length - 3} more ${rows.length === 4 ? "finding" : "findings"}`}
          </button>
        </div>
      )}
    </section>
  );
}
