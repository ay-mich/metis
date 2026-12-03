import { useEffect, useRef, useState, type ReactNode } from "react";
import { Check, ChevronDown, ChevronRight, Code2, Copy, Search, X } from "lucide-react";
import { DeveloperLink } from "./DeveloperLink";
import { InfoTooltip } from "./InfoTooltip";
import { PAGE_SIZE_OPTIONS, TablePagination } from "./TablePagination";
import { getAgentLabel } from "../lib/agents";
import { formatBytes, formatMoney, formatNumber, formatRelativeTime, type ContentCaptureRow } from "../lib/api";
import { formatDateTime, useAppSettings } from "../lib/localization";
import type { TooltipKey } from "../lib/tooltips";

export type CaptureTypeFilter = "" | ContentCaptureRow["capture_type"];

const CAPTURE_TYPE_FILTERS: Array<{ id: CaptureTypeFilter; label: string }> = [
  { id: "", label: "All" },
  { id: "prompt", label: "Prompt" },
  { id: "response", label: "Response" },
  { id: "exchange", label: "Exchange" },
  { id: "tool_call", label: "Tool Call" },
];

const CAPTURE_TYPE_STYLES: Record<ContentCaptureRow["capture_type"], string> = {
  prompt: "bg-indigo-50 text-indigo-700",
  response: "bg-emerald-50 text-emerald-700",
  exchange: "bg-violet-50 text-violet-700",
  tool_call: "bg-amber-50 text-amber-800",
};

function shortSessionId(sessionId: string): string {
  if (sessionId.length <= 14) return sessionId;
  return `${sessionId.slice(0, 8)}…${sessionId.slice(-4)}`;
}

interface CaptureFeedCardProps {
  title: string;
  titleTooltipKey: TooltipKey;
  icon?: ReactNode;
  captures: ContentCaptureRow[];
  totalCount: number;
  offset: number;
  pageSize: number;
  onOffsetChange: (offset: number) => void;
  onPageSizeChange: (size: number) => void;
  loading?: boolean;
  search: string;
  onSearchChange: (value: string) => void;
  searchPlaceholder?: string;
  captureType: CaptureTypeFilter;
  onCaptureTypeChange: (value: CaptureTypeFilter) => void;
  typeCounts?: Record<string, number>;
  headerStats?: ReactNode;
  subHeader?: ReactNode;
  selectedSessionId?: string | null;
  onClearSession?: () => void;
  showUserLink?: boolean;
  onSelectUser?: (userIdentifier: string) => void;
  getUserHref?: (userIdentifier: string) => string;
  emptyMessage?: string;
}

export function CaptureFeedCard({
  title,
  titleTooltipKey,
  icon,
  captures,
  totalCount,
  offset,
  pageSize,
  onOffsetChange,
  onPageSizeChange,
  loading = false,
  search,
  onSearchChange,
  searchPlaceholder = "Search prompts, responses, models…",
  captureType,
  onCaptureTypeChange,
  typeCounts,
  headerStats,
  subHeader,
  selectedSessionId,
  onClearSession,
  showUserLink = false,
  onSelectUser,
  getUserHref,
  emptyMessage = "No captured prompts, responses, or tool calls match the current filters.",
}: CaptureFeedCardProps) {
  const appSettings = useAppSettings();
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const copyPayload = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(key);
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => {
        setCopiedId((cur) => (cur === key ? null : cur));
        copyTimerRef.current = null;
      }, 1500);
    } catch {
      setCopiedId(null);
    }
  };

  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            {icon}
            <span>{title}</span>
            <InfoTooltip tooltipKey={titleTooltipKey} />
          </h2>
          {selectedSessionId && onClearSession && (
            <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-700 ring-1 ring-inset ring-indigo-200">
              Session: <span className="font-mono">{shortSessionId(selectedSessionId)}</span>
              <button
                type="button"
                onClick={onClearSession}
                aria-label="Clear session filter"
                className="ml-0.5 rounded-full p-0.5 hover:bg-indigo-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="Filter by capture type"
            className="flex flex-wrap items-center gap-1.5"
          >
            <InfoTooltip tooltipKey="captures_filter_type" />
            {CAPTURE_TYPE_FILTERS.map((opt) => {
              const active = captureType === opt.id;
              const count = opt.id && typeCounts ? (typeCounts[opt.id] ?? 0) : undefined;
              return (
                <button
                  key={opt.id || "all"}
                  type="button"
                  aria-pressed={active}
                  onClick={() => onCaptureTypeChange(opt.id)}
                  className={`rounded-lg px-2.5 py-1 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
                    active
                      ? "bg-slate-900 text-white"
                      : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                  }`}
                >
                  {opt.label}
                  {count !== undefined && count > 0 ? ` (${count})` : ""}
                </button>
              );
            })}
          </div>

          <div className="relative flex items-center">
            <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
            <input
              type="search"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder={searchPlaceholder}
              aria-label={searchPlaceholder}
              className="w-56 rounded-lg border border-slate-300 bg-white py-1 pl-8 pr-7 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none sm:w-64"
            />
            {search && (
              <button
                type="button"
                onClick={() => onSearchChange("")}
                aria-label="Clear search"
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded text-slate-400 hover:text-slate-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
          <InfoTooltip tooltipKey="captures_search" />
          <span className="text-[11px] tabular-nums text-slate-400">
            {totalCount.toLocaleString()} payloads
          </span>
        </div>
      </div>

      {(headerStats || subHeader) && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 bg-slate-50/50 px-5 py-2.5">
          {subHeader}
          {headerStats}
        </div>
      )}

      {loading && captures.length === 0 ? (
        <div className="p-8 text-center text-xs text-slate-400">Loading captured payloads…</div>
      ) : captures.length === 0 ? (
        <div className="p-8 text-center text-xs text-slate-500">{emptyMessage}</div>
      ) : (
        <ul className={`divide-y divide-slate-100 transition-opacity ${loading ? "opacity-55" : ""}`}>
          {captures.map((row) => {
            const expanded = expandedIds.has(row.id);
            const previewText =
              row.prompt_text ?? row.response_text ?? row.tool_arguments ?? "";
            return (
              <li key={row.id} className="px-5 py-3.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="flex min-w-0 flex-1 items-start gap-2">
                    <button
                      type="button"
                      onClick={() => toggleExpand(row.id)}
                      aria-expanded={expanded}
                      aria-label={expanded ? "Collapse captured payload" : "Expand captured payload"}
                      className="mt-0.5 shrink-0 rounded text-slate-400 hover:text-slate-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                    >
                      {expanded ? (
                        <ChevronDown className="h-4 w-4" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-4 w-4" aria-hidden="true" />
                      )}
                    </button>
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ${
                            CAPTURE_TYPE_STYLES[row.capture_type]
                          }`}
                        >
                          {row.capture_type.replace("_", " ")}
                        </span>
                        <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                          {row.intent_label}
                        </span>
                        {row.has_code_context && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700">
                            <Code2 className="h-3 w-3" aria-hidden="true" />
                            Code context
                          </span>
                        )}
                        <span className="font-medium text-slate-900">
                          {getAgentLabel(row.agent_type)}
                        </span>
                        <span className="font-mono text-[11px] text-slate-500">{row.model}</span>
                        {row.tool_name && (
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                            {row.tool_name}
                          </span>
                        )}
                        {showUserLink && onSelectUser && getUserHref && (
                          <>
                            <DeveloperLink
                              developer={{
                                user_identifier: row.user_identifier,
                                display_name: row.display_name,
                              }}
                              onSelectUser={onSelectUser}
                              getUserHref={getUserHref}
                            />
                            <span className="text-slate-500">· {row.team_name}</span>
                          </>
                        )}
                      </div>
                      {!expanded && previewText && (
                        <button
                          type="button"
                          onClick={() => toggleExpand(row.id)}
                          className="block w-full truncate rounded text-left text-xs text-slate-600 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                        >
                          {previewText}
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-3 text-xs tabular-nums text-slate-500">
                    {row.session_cost_usd > 0 && (
                      <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700">
                        {formatMoney(row.session_cost_usd)} session
                      </span>
                    )}
                    {row.session_tokens > 0 && row.session_cost_usd === 0 && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">
                        {formatNumber(row.session_tokens)} tok
                      </span>
                    )}
                    <span>{formatBytes(row.content_bytes)}</span>
                    <span title={formatDateTime(row.occurred_at, appSettings)}>
                      {formatRelativeTime(row.occurred_at)}
                    </span>
                  </div>
                </div>

                {expanded && (
                  <div className="mt-3 space-y-3 pl-6">
                    {[
                      { label: "Prompt", key: `p-${row.id}`, text: row.prompt_text },
                      { label: "Assistant Response", key: `r-${row.id}`, text: row.response_text },
                      { label: "Tool Arguments", key: `t-${row.id}`, text: row.tool_arguments },
                    ]
                      .filter((block) => Boolean(block.text))
                      .map((block) => (
                        <div
                          key={block.key}
                          className="rounded-lg border border-slate-200 bg-slate-50 p-3"
                        >
                          <div className="mb-1.5 flex items-center justify-between text-xs">
                            <span className="font-semibold text-slate-700">{block.label}</span>
                            <button
                              type="button"
                              onClick={() => void copyPayload(block.key, block.text!)}
                              className="inline-flex items-center gap-1 rounded font-medium text-indigo-600 hover:text-indigo-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                            >
                              {copiedId === block.key ? (
                                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                              ) : (
                                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                              )}
                              {copiedId === block.key ? "Copied" : "Copy"}
                            </button>
                          </div>
                          <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100">
                            {block.text}
                          </pre>
                        </div>
                      ))}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <TablePagination
        total={totalCount}
        offset={offset}
        pageSize={pageSize}
        itemCount={captures.length}
        onOffsetChange={onOffsetChange}
        onPageSizeChange={onPageSizeChange}
        pageSizeOptions={PAGE_SIZE_OPTIONS}
        itemLabel="captured payloads"
        loading={loading}
        hideIfSinglePage={true}
      />
    </section>
  );
}
