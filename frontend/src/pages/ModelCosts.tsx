import { useMemo } from "react";
import { Brain, Sparkles } from "lucide-react";
import { DataTable, KpiCard, type Column } from "../components/ui";
import { getAgentLabel } from "../lib/agents";
import { formatNumber, formatMoney, type DeepInsightSections, type ReasoningModelRow, type RightSizingCandidateRow } from "../lib/api";

export function ModelCosts({ reasoning, right_sizing: rightSizing }: DeepInsightSections["spend"]) {
  const reasoningColumns = useMemo<Column<ReasoningModelRow>[]>(
    () => [
      {
        key: "model",
        label: "Model",
        tooltipKey: "reasoning_model",
        sortValue: (r) => r.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.model,
      },
      {
        key: "agent_type",
        label: "Provider",
        tooltipKey: "reasoning_agent",
        sortValue: (r) => r.agent_type,
        searchValue: (r) => `${r.agent_type} ${getAgentLabel(r.agent_type)}`,
        cellClassName: "text-xs text-slate-600",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "reasoning_tokens",
        label: "Reasoning Tokens",
        tooltipKey: "reasoning_tokens",
        align: "right",
        sortValue: (r) => r.reasoning_tokens,
        cellClassName: "tabular-nums font-medium text-indigo-700",
        render: (r) => formatNumber(r.reasoning_tokens),
      },
      {
        key: "output_tokens",
        label: "Output Tokens",
        tooltipKey: "reasoning_output_tokens",
        align: "right",
        sortValue: (r) => r.output_tokens,
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => formatNumber(r.output_tokens),
      },
      {
        key: "reasoning_share_pct",
        label: "Thinking Share",
        tooltipKey: "reasoning_share_pct",
        align: "right",
        sortValue: (r) => r.reasoning_share_pct,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => `${r.reasoning_share_pct}%`,
      },
    ],
    []
  );

  const rightSizingColumns = useMemo<Column<RightSizingCandidateRow>[]>(
    () => [
      {
        key: "model",
        label: "Frontier Model",
        tooltipKey: "rightsize_model",
        sortValue: (r) => r.model,
        cellClassName: "font-mono text-xs font-medium text-slate-900",
        render: (r) => r.model,
      },
      {
        key: "agent_type",
        label: "Provider",
        tooltipKey: "reasoning_agent",
        sortValue: (r) => r.agent_type,
        searchValue: (r) => `${r.agent_type} ${getAgentLabel(r.agent_type)}`,
        cellClassName: "text-xs text-slate-600",
        render: (r) => getAgentLabel(r.agent_type),
      },
      {
        key: "short_sessions",
        label: "1–2 Turn Sessions",
        tooltipKey: "rightsize_short_sessions",
        align: "right",
        sortValue: (r) => r.short_sessions,
        cellClassName: "tabular-nums text-slate-800",
        render: (r) => `${r.short_sessions.toLocaleString()} / ${r.total_sessions.toLocaleString()}`,
      },
      {
        key: "short_cost_usd",
        label: "Short-Session Spend",
        tooltipKey: "rightsize_short_spend",
        align: "right",
        sortValue: (r) => (r.priced_short_sessions === 0 ? null : r.short_cost_usd),
        searchValue: (r) => (r.priced_short_sessions ? formatMoney(r.short_cost_usd) : "Unavailable"),
        cellClassName: "tabular-nums text-slate-700",
        render: (r) => r.priced_short_sessions ? formatMoney(r.short_cost_usd) : "Unavailable",
      },
      {
        key: "estimated_monthly_savings_usd",
        label: "Est. Monthly Savings",
        tooltipKey: "rightsize_est_savings",
        align: "right",
        sortValue: (r) => (r.priced_short_sessions === 0 ? null : r.estimated_monthly_savings_usd),
        searchValue: (r) => (r.priced_short_sessions ? formatMoney(r.estimated_monthly_savings_usd) : "Unavailable"),
        cellClassName: "tabular-nums",
        render: (r) =>
          r.priced_short_sessions ? (
            <span className="font-semibold text-emerald-700">
              {formatMoney(r.estimated_monthly_savings_usd)}
            </span>
          ) : (
            <span className="font-normal text-slate-400">Unavailable</span>
          ),
      },
    ],
    []
  );

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <KpiCard
          label="Reasoning Token Share"
          value={reasoning.summary.total_output_tokens > 0 ? `${reasoning.summary.reasoning_share_pct}%` : "—"}
          subtext={
            reasoning.summary.total_reasoning_tokens > 0
              ? `${formatNumber(reasoning.summary.total_reasoning_tokens)} thinking tokens across ${reasoning.summary.requests_with_reasoning.toLocaleString()} calls`
              : "No reasoning tokens emitted in this window"
          }
          accent="indigo"
          tooltipKey="reasoning_share"
          icon={<Brain className="h-4 w-4" />}
        />
        <KpiCard
          label="Model Right-Sizing Savings"
          value={
            rightSizing.summary.priced_short_sessions > 0
              ? `${formatMoney(rightSizing.summary.estimated_monthly_savings_usd)}/mo`
              : rightSizing.summary.frontier_short_sessions > 0 ? "Unavailable" : "—"
          }
          subtext={
            rightSizing.summary.frontier_short_sessions > 0
              ? `${rightSizing.summary.priced_short_sessions.toLocaleString()} of ${rightSizing.summary.frontier_short_sessions.toLocaleString()} short sessions fully priced`
              : "No 1–2 turn frontier sessions detected"
          }
          accent="emerald"
          tooltipKey="right_sizing_savings"
          icon={<Sparkles className="h-4 w-4" />}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <DataTable
          title="Reasoning / Thinking Token Split"
          titleTooltipKey="reasoning_table"
          rows={reasoning.by_model}
          columns={reasoningColumns}
          rowKey={(r) => `${r.agent_type}:${r.model}`}
          defaultSortKey="reasoning_tokens"
          defaultSortDir="desc"
          searchPlaceholder="Search models…"
          emptyMessage="No model output telemetry recorded in this window."
        />
        <DataTable
          title="Model Right-Sizing Candidates"
          titleTooltipKey="right_sizing_table"
          rows={rightSizing.candidates}
          columns={rightSizingColumns}
          rowKey={(r) => `${r.agent_type}:${r.model}`}
          defaultSortKey="estimated_monthly_savings_usd"
          defaultSortDir="desc"
          searchPlaceholder="Search frontier models…"
          emptyMessage="No short 1–2 turn frontier model sessions found in this window."
        />
      </div>
    </div>
  );
}
