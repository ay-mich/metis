import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowLeft,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  Cpu,
  FlaskConical,
  Layers,
  ShieldCheck,
  Users,
  XCircle,
} from "lucide-react";
import { AnalyticsError } from "../components/AnalyticsError";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { AgentInstallCard } from "../components/AgentInstallCard";
import { AlertBanner, DataTable, KpiCard, type Column } from "../components/ui";
import { AGENT_BY_ID, isAgentId } from "../lib/agents";
import {
  api,
  formatNumber,
  formatRelativeTime,
  formatKnownCost,
  formatCostCoverage,
  type ProviderSignal,
  type ProviderTestResult,
  type SetupResponse,
} from "../lib/api";

interface Props {
  providerId: string;
  setup: SetupResponse | null;
  onBack: () => void;
  onOpenView: (tab: "seats" | "spend" | "cache" | "adoption", agentId: string) => void;
}

const SUPPORT_STYLES: Record<string, { label: string; cls: string }> = {
  native: { label: "Native OTLP", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  estimated: { label: "Estimated by Metis", cls: "bg-indigo-50 text-indigo-700 border-indigo-200" },
  via_hooks: { label: "Via Hooks / OTLP", cls: "bg-sky-50 text-sky-700 border-sky-200" },
  unsupported: { label: "Not Emitted", cls: "bg-slate-100 text-slate-500 border-slate-200" },
};

const CAPABILITY_LABELS: Array<{ key: string; label: string }> = [
  { key: "tokens", label: "Token Counts" },
  { key: "cost", label: "USD Cost" },
  { key: "prompt_cache", label: "Prompt Cache" },
  { key: "tools", label: "Tool Calls" },
  { key: "errors", label: "API Errors" },
  { key: "sessions", label: "Sessions" },
  { key: "active_time", label: "Active Time" },
  { key: "loc_commits", label: "LOC & Commits" },
];

export function ProviderDetail({ providerId, setup, onBack, onOpenView }: Props) {
  const load = useCallback(() => api.providerDetail(providerId), [providerId]);
  const { data, failed, retry } = useAnalyticsData(load);
  const [testFailed, setTestFailed] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ProviderTestResult | null>(null);

  useEffect(() => {
    setTestResult(null);
  }, [providerId]);

  const handleRunTest = async () => {
    setTesting(true);
    setTestFailed(false);
    try {
      const res = await api.testProvider(providerId);
      setTestResult(res);
    } catch {
      setTestFailed(true);
    } finally {
      setTesting(false);
    }
  };

  const columns = useMemo<Column<ProviderSignal>[]>(
    () => [
      {
        key: "signal_name",
        label: "OTLP Signal / Metric",
        sortValue: (s) => s.signal_name,
        searchValue: (s) => `${s.signal_name} ${s.description} ${s.category}`,
        render: (s) => (
          <div>
            <div className="font-mono text-xs font-medium text-slate-900">{s.signal_name}</div>
            <div className="mt-0.5 text-[11px] text-slate-500">{s.description}</div>
          </div>
        ),
      },
      {
        key: "endpoint",
        label: "Endpoint",
        sortValue: (s) => s.endpoint,
        render: (s) => (
          <span className="inline-flex rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
            POST {s.endpoint}
          </span>
        ),
      },
      {
        key: "category",
        label: "Category",
        sortValue: (s) => s.category,
        cellClassName: "text-slate-600 whitespace-nowrap",
        render: (s) => s.category,
      },
      {
        key: "support",
        label: "Provider Support",
        sortValue: (s) => s.support,
        render: (s) => {
          const meta = SUPPORT_STYLES[s.support] ?? SUPPORT_STYLES.unsupported;
          return (
            <span
              className={`inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 text-[10px] font-medium ${meta.cls}`}
            >
              {meta.label}
            </span>
          );
        },
      },
      {
        key: "status",
        label: "Live Capture Status",
        sortValue: (s) => (s.status === "capturing" ? s.observed_count : s.status === "not_seen" ? 0 : -1),
        searchValue: (s) => `${s.status} ${s.observed_count}`,
        render: (s) => {
          if (s.status === "unsupported") {
            return <span className="text-[11px] text-slate-400">Not emitted</span>;
          }
          if (s.status === "capturing") {
            return (
              <div>
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                  Capturing ({formatNumber(s.observed_count)})
                </span>
                {s.last_seen_at && (
                  <div className="mt-0.5 text-[10px] text-slate-400">
                    Last {formatRelativeTime(s.last_seen_at)}
                  </div>
                )}
              </div>
            );
          }
          return (
            <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-700">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
              Not yet seen
            </span>
          );
        },
      },
      {
        key: "metis_views",
        label: "Where in Metis",
        sortValue: (s) => s.metis_views.map((v) => v.label).join(", "),
        render: (s) => (
          <div className="flex flex-wrap gap-1">
            {s.metis_views.map((v) => (
              <button
                key={v.tab}
                type="button"
                onClick={() => onOpenView(v.tab, providerId)}
                className="inline-flex items-center gap-0.5 rounded-md border border-indigo-200 bg-indigo-50/60 px-2 py-0.5 text-[10px] font-medium text-indigo-700 hover:bg-indigo-100"
              >
                {v.label}
                <ArrowUpRight className="h-2.5 w-2.5" />
              </button>
            ))}
          </div>
        ),
      },
    ],
    [onOpenView, providerId]
  );

  if (failed) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-slate-900"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Settings &amp; Agent Setup
        </button>
        <AnalyticsError retry={retry}>Could not load provider details.</AnalyticsError>
      </div>
    );
  }

  if (!data) {
    return <div className="p-8 text-sm text-slate-500">Loading provider inspector…</div>;
  }

  const agentDef = isAgentId(providerId) ? AGENT_BY_ID[providerId] : null;
  const capturingCount = data.signals.filter((s) => s.status === "capturing").length;
  const supportedCount = data.signals.filter((s) => s.status !== "unsupported").length;

  return (
    <div className="space-y-6">
      {/* Top Bar */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Settings &amp; Agent Setup
          </button>
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <h1 className="text-xl font-semibold text-slate-900">{data.name}</h1>
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
              {data.vendor}
            </span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                data.enabled
                  ? "bg-emerald-50 text-emerald-700"
                  : "bg-slate-100 text-slate-500"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  data.enabled ? "bg-emerald-500" : "bg-slate-400"
                }`}
              />
              {data.enabled ? "Enabled" : "Not Enabled"}
            </span>
          </div>
          <p className="max-w-3xl text-xs text-slate-600">{data.summary}</p>
          <div className="flex flex-wrap items-center gap-4 pt-1 text-[11px] text-slate-500">
            <span>
              <strong>Transport:</strong> {data.transport}
            </span>
            <span>
              <strong>Enabled since:</strong>{" "}
              {data.enabled_since ? formatRelativeTime(data.enabled_since) : "—"}
            </span>
            <span>
              <strong>Last event:</strong>{" "}
              {data.last_seen_at ? formatRelativeTime(data.last_seen_at) : "Awaiting telemetry"}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleRunTest}
            disabled={testing}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
          >
            <FlaskConical className="h-3.5 w-3.5" />
            {testing ? "Running Dry-Run…" : "Dry-Run Parser & Privacy Test"}
          </button>
          <button
            type="button"
            onClick={() => onOpenView("spend", providerId)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Open Spend
            <ArrowUpRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Dry-Run Test Result Panel */}
      {testFailed && (
        <AnalyticsError retry={handleRunTest}>Could not run the provider test.</AnalyticsError>
      )}
      {testResult && (
        <AlertBanner
          variant={testResult.passed ? "emerald" : "rose"}
          icon={
            testResult.passed ? (
              <CheckCircle2 className="h-4 w-4" />
            ) : (
              <XCircle className="h-4 w-4" />
            )
          }
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="font-semibold">
              Dry-Run Test {testResult.passed ? "Passed" : "Failed"} · {testResult.parsed_count}{" "}
              items parsed from <code className="rounded bg-white/80 px-1">{testResult.endpoint}</code>
            </div>
            <span className="inline-flex items-center gap-1 rounded-full bg-white px-2.5 py-0.5 text-[11px] font-medium text-emerald-700 shadow-2xs">
              <ShieldCheck className="h-3.5 w-3.5" />
              Privacy Allowlist {testResult.privacy_verified ? "Verified (0 leaks)" : "FAILED"}
            </span>
          </div>
          <p className="mt-1 text-[11px] opacity-85">
            {testResult.scenario} — Canary secrets injected into{" "}
            <code className="rounded bg-white/80 px-1">
              {testResult.canary_stripped_fields.join(", ")}
            </code>{" "}
            were stripped in memory. No production data was modified.
          </p>
          <pre className="mt-3 max-h-56 overflow-auto rounded-lg bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
            {JSON.stringify(testResult.parsed_items, null, 2)}
          </pre>
        </AlertBanner>
      )}

      {/* KPI Strip */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Signals Capturing"
          value={`${capturingCount} / ${supportedCount}`}
          subtext={`Endpoints: ${data.endpoints.join(", ")}`}
          tooltipKey="provider_signals_capturing"
          accent={capturingCount > 0 ? "emerald" : "amber"}
          icon={<Activity className="h-4 w-4" />}
        />
        <KpiCard
          label="API Requests"
          value={formatNumber(data.stats.requests)}
          subtext={
            data.stats.errors > 0
              ? `${data.stats.errors.toLocaleString()} errors recorded`
              : "0 errors recorded"
          }
          tooltipKey="provider_api_requests"
          icon={<Cpu className="h-4 w-4" />}
        />
        <KpiCard
          label="Known API Spend"
          value={formatKnownCost(data.stats.total_cost_usd, data.stats.cost_coverage)}
          subtext={formatCostCoverage(data.stats.cost_coverage)}
          tooltipKey="estimated_spend"
          accent="indigo"
          icon={<Layers className="h-4 w-4" />}
        />
        <KpiCard
          label="Active Seats & Tools"
          value={data.stats.active_seats.toLocaleString()}
          subtext={`${formatNumber(data.stats.tool_calls)} tool calls captured`}
          tooltipKey="provider_active_seats_tools"
          icon={<Users className="h-4 w-4" />}
        />
      </div>

      {/* Capability Matrix Strip */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-900">Provider Capability Matrix</h2>
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
            {data.stats.models_seen.length > 0 && (
              <span>
                <strong>Models seen:</strong>{" "}
                {data.stats.models_seen
                  .slice(0, 3)
                  .map((m) => m.model)
                  .join(", ")}
              </span>
            )}
            {data.stats.surfaces_seen.length > 0 && (
              <span>
                <strong>Surfaces:</strong> {data.stats.surfaces_seen.join(", ")}
              </span>
            )}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          {CAPABILITY_LABELS.map(({ key, label }) => {
            const level = data.capabilities[key] ?? "unsupported";
            const style = SUPPORT_STYLES[level] ?? SUPPORT_STYLES.unsupported;
            return (
              <div
                key={key}
                className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2 text-xs"
              >
                <span className="font-medium text-slate-700">{label}</span>
                <span
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${style.cls}`}
                >
                  {style.label}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* OTLP Signals & Endpoints Discovery Table */}
      <DataTable
        title="OpenTelemetry Signals & Endpoints"
        rows={data.signals}
        columns={columns}
        rowKey={(s) => `${s.endpoint}-${s.signal_name}`}
        defaultSortKey="status"
        defaultSortDir="desc"
        searchPlaceholder="Search signals, endpoints, or views…"
      />

      {/* Setup / Install & Uninstall Card */}
      {agentDef && (
        <div className="space-y-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Clock className="h-4 w-4 text-indigo-600" />
            Install, MDM Rollout &amp; Uninstall for {data.name}
          </div>
          <AgentInstallCard
            agent={agentDef}
            publicUrl={setup?.public_url || window.location.origin}
            token="<YOUR_METIS_INGEST_KEY>"
          />
        </div>
      )}
    </div>
  );
}
