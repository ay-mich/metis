import { getAgentLabel } from "../lib/agents";
import type { DeliveryOutcomeRow, ImportedProviderRow } from "../lib/api";
import { useLocalization } from "../lib/localization";
import { DataTable, type Column } from "./ui";

const sources: Record<string, string> = {
  openai_api: "OpenAI API", codex_workspace: "Codex workspace", copilot_billing: "Copilot billing",
  openrouter: "OpenRouter", google_cloud: "Google Cloud", copilot_usage: "Copilot usage",
  gemini_code_assist: "Gemini Code Assist",
};
const number = (n: number) => n.toLocaleString(undefined, { maximumFractionDigits: 6 });
const fraction = (n: number, total: number) => total ? `${number(n)} / ${number(total)} (${Math.round(100 * n / total)}%)` : "—";
const hours = (seconds: number | null) => seconds == null ? "—" : `${(seconds / 3600).toLocaleString(undefined, { maximumFractionDigits: 2 })} h`;

export function ImportedProviderReport({ rows, kind }: { rows: ImportedProviderRow[]; kind: "billing" | "adoption" }) {
  const { formatChartDate } = useLocalization();
  const columns: Column<ImportedProviderRow>[] = [
    { key: "source", label: "Source", tooltipKey: "imported_source", sortValue: (r) => sources[r.source] ?? r.source,
      render: (r) => sources[r.source] ?? r.source },
    { key: "team", label: "Team", tooltipKey: "imported_team", sortValue: (r) => r.team_name,
      render: (r) => r.team_name || "Workspace-wide" },
    { key: "measure", label: "Measure", tooltipKey: "imported_measure", sortValue: (r) => r.measure,
      render: (r) => <span className="capitalize">{r.measure.replaceAll("_", " ")}</span> },
    { key: "value", label: "Value", tooltipKey: "imported_value", align: "right", cellClassName: "tabular-nums",
      sortValue: (r) => r.amount, render: (r) => `${number(r.amount)}${r.unit === "count" ? "" : ` ${r.unit}`}` },
    { key: "latest", label: kind === "billing" ? "Latest date" : "Date", tooltipKey: "imported_date",
      sortValue: (r) => r.latest_day, render: (r) => formatChartDate(r.latest_day) },
  ];
  if (kind === "billing") columns.push({ key: "days", label: "Days covered", tooltipKey: "imported_days", align: "right",
    sortValue: (r) => r.covered_days, render: (r) => number(r.covered_days) });
  return <DataTable title={kind === "billing" ? "Imported Billing & Credits" : "Imported Provider Adoption"}
    titleTooltipKey={kind === "billing" ? "imported_billing" : "imported_adoption"}
    rows={rows} columns={columns} rowKey={(r) => JSON.stringify([r.source, r.team_name, r.day, r.measure, r.unit])}
    defaultSortKey="latest" defaultSortDir="desc" searchPlaceholder="Search sources and measures…"
    emptyMessage="No external reports in this selection. Workspace admins can import provider reports in Application Settings." />;
}

const deliveryAgent: Column<DeliveryOutcomeRow> = { key: "provider", label: "Attributed provider",
  tooltipKey: "delivery_attribution", sortValue: (r) => r.agent_type, render: (r) => r.agent_type ? getAgentLabel(r.agent_type) : "Unattributed" };

const pullRequestColumns: Column<DeliveryOutcomeRow>[] = [
  deliveryAgent,
  { key: "opened", label: "Opened", tooltipKey: "delivery_pr_count", align: "right",
    sortValue: (r) => r.pull_requests, render: (r) => number(r.pull_requests) },
  { key: "merged", label: "Merged", tooltipKey: "delivery_pr_merge", align: "right",
    sortValue: (r) => r.settled ? r.merged / r.settled : null, render: (r) => fraction(r.merged, r.settled) },
  { key: "review", label: "First Review", tooltipKey: "delivery_pr_review", align: "right",
    sortValue: (r) => r.median_review_seconds, render: (r) => hours(r.median_review_seconds) },
  { key: "ci", label: "First-Pass CI", tooltipKey: "delivery_pr_ci", align: "right",
    sortValue: (r) => r.ci_known ? r.ci_passed / r.ci_known : null, render: (r) => fraction(r.ci_passed, r.ci_known) },
];

const deploymentColumns: Column<DeliveryOutcomeRow>[] = [
  deliveryAgent,
  { key: "deployments", label: "Deployments", tooltipKey: "delivery_deploy_count", align: "right",
    sortValue: (r) => r.deployments, render: (r) => number(r.deployments) },
  { key: "lead", label: "Lead Time", tooltipKey: "delivery_deploy_lead", align: "right",
    sortValue: (r) => r.median_lead_seconds, render: (r) => hours(r.median_lead_seconds) },
  { key: "failed", label: "Change Failure", tooltipKey: "delivery_deploy_failure", align: "right",
    sortValue: (r) => r.failure_known ? r.failed / r.failure_known : null, render: (r) => fraction(r.failed, r.failure_known) },
  { key: "recovery", label: "Recovery Time", tooltipKey: "delivery_deploy_recovery", align: "right",
    sortValue: (r) => r.median_recovery_seconds, render: (r) => hours(r.median_recovery_seconds) },
  { key: "rework", label: "Rework", tooltipKey: "delivery_deploy_rework", align: "right",
    sortValue: (r) => r.rework_known ? r.rework / r.rework_known : null, render: (r) => fraction(r.rework, r.rework_known) },
];

export function DeliveryOutcomes({ rows }: { rows: DeliveryOutcomeRow[] }) {
  const pullRequests = rows.filter((r) => r.pull_requests > 0);
  const deployments = rows.filter((r) => r.deployments > 0);
  if (!rows.length) return <DataTable title="Imported Delivery Outcomes" titleTooltipKey="delivery_pr_count"
    rows={rows} columns={pullRequestColumns} rowKey={(r) => r.agent_type} defaultSortKey="opened"
    emptyMessage="No delivery reports in this selection. Workspace admins can import PR and deployment reports in Application Settings." />;
  return <>
    {!!pullRequests.length && <DataTable title="Imported Pull Request Outcomes" titleTooltipKey="delivery_pr_count"
      rows={pullRequests} columns={pullRequestColumns} rowKey={(r) => r.agent_type} defaultSortKey="opened" />}
    {!!deployments.length && <DataTable title="Imported Production Deployment Outcomes" titleTooltipKey="delivery_deploy_count"
      rows={deployments} columns={deploymentColumns} rowKey={(r) => r.agent_type} defaultSortKey="deployments" />}
  </>;
}
