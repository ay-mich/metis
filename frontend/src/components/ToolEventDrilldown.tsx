import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Button, DataTable, type Column } from "./ui";
import { getAgentLabel } from "../lib/agents";
import { api, getApiWorkspace, getApiWorkspaceSlug, type ToolEventRow, type ToolEventSelection } from "../lib/api";
import { useLocalization } from "../lib/localization";
import { useAnalyticsData } from "../lib/useAnalyticsData";

type ToolMetric = Pick<ToolEventSelection, "tool_name" | "outcome" | "user_identifier" | "team_name" | "agent_type">;

export interface ToolEventReportFilters {
  days: number;
  startDate?: string;
  endDate?: string;
  team?: string;
  agent?: string;
}

const PAGE_SIZE = 25;
const MAX_OFFSET = 1_000_000;
const OUTCOME_TITLES: Record<ToolMetric["outcome"], string> = {
  all: "Tool calls",
  failed: "Failed tool executions",
  accepted: "Accepted tool calls",
  rejected: "Rejected tool calls",
};

export function ToolEventCount({ count, label, onOpen }: { count: number; label: string; onOpen: () => void }) {
  if (count === 0) return <>{count.toLocaleString()}</>;
  return (
    <button
      type="button"
      aria-label={label}
      aria-haspopup="dialog"
      className="rounded-sm text-indigo-700 underline decoration-indigo-300 underline-offset-2 hover:text-indigo-900 hover:decoration-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
      onClick={(event) => {
        event.stopPropagation();
        onOpen();
      }}
    >
      {count.toLocaleString()}
    </button>
  );
}

export function useToolEventDrilldown({ days, startDate, endDate, team, agent }: ToolEventReportFilters) {
  const scope = JSON.stringify([getApiWorkspace(), getApiWorkspaceSlug(), days, startDate, endDate, team, agent]);
  const [selection, setSelection] = useState<{ scope: string; tool: ToolMetric } | null>(null);
  if (selection && selection.scope !== scope) setSelection(null);
  const openToolEvents = useCallback((tool: ToolMetric) => setSelection({ scope, tool }), [scope]);
  const close = useCallback(() => setSelection(null), []);
  const query = useMemo(() => selection?.scope === scope
    ? { ...selection.tool, days, start_date: startDate, end_date: endDate, team, agent }
    : null,
  [selection, scope, days, startDate, endDate, team, agent]);
  const toolEventsDialog = query ? (
    <ToolEventsDialog
      key={JSON.stringify(selection)}
      query={query}
      onClose={close}
    />
  ) : null;
  return { openToolEvents, toolEventsDialog };
}

type ToolTableRow = ToolEventRow & { position: number };

function ToolEventsDialog({ query, onClose }: { query: ToolEventSelection; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  const descriptionId = useId();
  const [offset, setOffset] = useState(0);
  const { formatDateTime } = useLocalization();
  const load = useCallback(
    (signal: AbortSignal) => api.toolEvents({ ...query, limit: PAGE_SIZE, offset }, signal),
    [query, offset],
  );
  const { data, failed, loading, retry } = useAnalyticsData(load);
  const rows = data?.events.map((event, index) => ({ ...event, position: offset + index })) ?? [];
  const columns = useMemo<Column<ToolTableRow>[]>(() => [
    {
      key: "occurred_at", label: "Time", tooltipKey: "tool_event_time", cellClassName: "whitespace-nowrap tabular-nums",
      render: (row) => formatDateTime(row.occurred_at, undefined, true),
    },
    {
      key: "user_identifier", label: "Developer", tooltipKey: "tool_event_developer",
      render: (row) => row.user_identifier,
    },
    {
      key: "team_name", label: "Team", tooltipKey: "detail_team", render: (row) => row.team_name,
    },
    {
      key: "agent_type", label: "Provider", tooltipKey: "rel_agent", render: (row) => getAgentLabel(row.agent_type),
    },
    {
      key: "success", label: "Outcome", tooltipKey: "tool_event_outcome",
      render: (row) => row.success === null ? "Not reported" : row.success ? "Succeeded" : "Failed",
    },
    {
      key: "decision", label: "Decision", tooltipKey: "tool_event_decision",
      render: (row) => row.decision === "accept" ? "Accepted" : row.decision === "reject" ? "Rejected" : "Not reported",
    },
    {
      key: "duration_ms", label: "Duration", tooltipKey: "tool_event_duration", align: "right",
      cellClassName: "whitespace-nowrap tabular-nums",
      render: (row) => row.duration_ms > 0 ? `${row.duration_ms.toLocaleString()} ms` : "—",
    },
  ], [formatDateTime]);

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  const filters = [query.user_identifier, query.team_name, query.agent_type && getAgentLabel(query.agent_type)].filter(Boolean);
  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby={headingId}
      aria-describedby={descriptionId}
      className="m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-5xl overflow-y-auto rounded-xl border border-slate-200 bg-white p-4 text-slate-900 shadow-xl backdrop:bg-slate-950/50 sm:p-6"
    >
      <div className="mb-4 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={headingId} className="break-words text-lg font-semibold">{OUTCOME_TITLES[query.outcome]}</h2>
          <p id={descriptionId} className="break-words text-sm text-slate-600">{[query.tool_name, ...filters].join(" · ")}</p>
        </div>
        <form method="dialog"><Button type="submit">Close</Button></form>
      </div>
      <DataTable
        title="Tool events"
        titleTooltipKey="tool_event_rows"
        rows={rows}
        columns={columns}
        rowKey={(row) => String(row.position)}
        searchable={false}
        paginate={false}
        itemLabel="events"
        loading={loading}
        loadingMessage="Loading tool events…"
        emptyMessage="No matching tool events in the selected date range."
        error={failed ? "Could not load tool events." : null}
        onRetry={retry}
      />
      {(offset > 0 || data?.has_more) && (
        <nav aria-label="Tool events pages" className="mt-4 flex items-center justify-end gap-2">
          <Button type="button" disabled={offset === 0 || loading} onClick={() => setOffset(offset - PAGE_SIZE)}>
            Previous
          </Button>
          <span className="text-xs text-slate-600" aria-live="polite">Page {offset / PAGE_SIZE + 1}</span>
          <Button type="button" disabled={!data?.has_more || offset >= MAX_OFFSET || loading} onClick={() => setOffset(offset + PAGE_SIZE)}>
            Next
          </Button>
        </nav>
      )}
      {offset >= MAX_OFFSET && data?.has_more && (
        <p className="mt-2 text-xs text-slate-600">Narrow the report date range to inspect more events.</p>
      )}
    </dialog>
  );
}
