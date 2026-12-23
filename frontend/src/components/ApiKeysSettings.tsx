import { useReportRefresh } from "../lib/useAnalyticsData";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Calendar,
  Check,
  Clock,
  Copy,
  Database,
  Download,
  Gauge,
  History,
  KeyRound,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";
import { AlertBanner, DataTable, InfoTooltip, KpiCard, type Column } from "./ui";
import { ChartCard } from "./ui/ChartCard";
import { useChartTheme } from "../lib/chartTheme";
import {
  api,
  formatBytes,
  formatNumber,
  formatRelativeTime,
  type IngestKeyDetailResponse,
  type IngestKeysOverviewResponse,
  type IngestKeyStats,
} from "../lib/api";
import { downloadCsv } from "../lib/csv";
import { isPlainLeftClick } from "../lib/router";
import { getTooltip } from "../lib/tooltips";

import { formatDate, formatDateTime, useLocalization } from "../lib/localization";

interface Props {
  days?: number;
  selectedKeyId?: string | null;
  onSelectKey?: (keyId: string | null) => void;
  onSelectedKeyNameChange?: (name: string | null) => void;
  getHistoryHref?: (keyPrefix: string) => string;
  onViewHistory?: (keyPrefix: string) => void;
  onKeyCreated?: (rawKey: string) => void;
  onKeysChanged?: () => void;
}

const STATUS_BADGE: Record<IngestKeyStats["status"], { label: string; className: string }> = {
  active: {
    label: "Active",
    className: "border-emerald-200 bg-emerald-50 text-emerald-700",
  },
  unused: {
    label: "Never used",
    className: "border-slate-200 bg-slate-100 text-slate-600",
  },
  stale: {
    label: "Stale (14d+)",
    className: "border-amber-200 bg-amber-50 text-amber-700",
  },
  expired: {
    label: "Expired",
    className: "border-rose-200 bg-rose-50 text-rose-700",
  },
  revoked: {
    label: "Revoked",
    className: "border-rose-200 bg-rose-50 text-rose-700",
  },
};

function attachLightDismissFallback(dialog: HTMLDialogElement | null): (() => void) | undefined {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype) return undefined;
  const isOutside = (e: PointerEvent) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  let pressedOutside = false;
  const onDown = (e: PointerEvent) => {
    pressedOutside = isOutside(e);
  };
  const onUp = (e: PointerEvent) => {
    if (pressedOutside && isOutside(e)) {
      dialog.close("");
    }
    pressedOutside = false;
  };
  dialog.addEventListener("pointerdown", onDown);
  dialog.addEventListener("pointerup", onUp);
  return () => {
    dialog.removeEventListener("pointerdown", onDown);
    dialog.removeEventListener("pointerup", onUp);
  };
}

export function ApiKeysSettings({
  days: externalDays,
  selectedKeyId: controlledKeyId,
  onSelectKey,
  onSelectedKeyNameChange,
  getHistoryHref,
  onViewHistory,
  onKeyCreated,
  onKeysChanged,
}: Props) {
  const chartTheme = useChartTheme();
  const { formatChartDate } = useLocalization();
  const [days, setDays] = useState(externalDays ?? 30);
  const [includeRevoked, setIncludeRevoked] = useState(true);
  const [overview, setOverview] = useState<IngestKeysOverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [internalKeyId, setInternalKeyId] = useState<string | null>(null);
  const selectedKeyId = controlledKeyId !== undefined ? controlledKeyId : internalKeyId;
  const setSelectedKeyId = (next: string | null) => {
    if (onSelectKey) {
      onSelectKey(next);
    } else {
      setInternalKeyId(next);
    }
  };
  const [detail, setDetail] = useState<IngestKeyDetailResponse | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const resolvedSelectedKeyName = useMemo(() => {
    if (!selectedKeyId) return null;
    if (detail?.key.id === selectedKeyId) return detail.key.name;
    return overview?.keys.find((item) => item.id === selectedKeyId)?.name ?? null;
  }, [selectedKeyId, detail, overview]);

  useEffect(() => {
    onSelectedKeyNameChange?.(resolvedSelectedKeyName);
  }, [onSelectedKeyNameChange, resolvedSelectedKeyName]);

  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyTeam, setNewKeyTeam] = useState("");
  const [creating, setCreating] = useState(false);
  const [createdKey, setCreatedKey] = useState<{ key: string; expires_at: string } | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  // Native <dialog> state for Revoke Confirmation
  const [revokeTarget, setRevokeTarget] = useState<{ id: string; name: string; prefix: string } | null>(null);
  const revokeDialogRef = useRef<HTMLDialogElement | null>(null);
  const revokeTitleId = useId();

  // Native <dialog> state for Edit Key
  const [editTarget, setEditTarget] = useState<{ id: string; name: string; default_team: string | null } | null>(null);
  const [editName, setEditName] = useState("");
  const [editTeam, setEditTeam] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const editDialogRef = useRef<HTMLDialogElement | null>(null);
  const editDialogVersion = useRef(0);
  const editTitleId = useId();

  const reportRefresh = useReportRefresh();
  const overviewRequest = useRef(0);
  const detailRequest = useRef(0);
  const prevSelectedKeyId = useRef<string | null>(selectedKeyId);

  useEffect(() => {
    if (externalDays !== undefined) {
      setDays(externalDays);
    }
  }, [externalDays]);

  const loadOverview = () => {
    const req = ++overviewRequest.current;
    setLoading(true);
    setError(null);
    api
      .keys(days, includeRevoked)
      .then((res) => {
        if (req !== overviewRequest.current) return;
        setOverview(res);
        setLoading(false);
      })
      .catch((err) => {
        if (req !== overviewRequest.current) return;
        setError(err instanceof Error ? err.message : "Failed to load ingest API keys.");
        setLoading(false);
      });
  };

  const loadDetail = (keyId: string) => {
    const req = ++detailRequest.current;
    setDetailError(null);
    setError(null);
    api
      .keyDetail(keyId, days)
      .then((res) => {
        if (req !== detailRequest.current) return;
        setDetail(res);
        setDetailError(null);
      })
      .catch((err) => {
        if (req !== detailRequest.current) return;
        const msg = err instanceof Error ? err.message : "Failed to load key details.";
        setDetailError(msg);
        setError(msg);
      });
  };

  useEffect(() => {
    loadOverview();
  }, [days, includeRevoked, reportRefresh]);

  useEffect(() => {
    if (selectedKeyId !== prevSelectedKeyId.current) {
      prevSelectedKeyId.current = selectedKeyId;
      setDetail(null);
      setDetailError(null);
    }
    if (selectedKeyId) {
      loadDetail(selectedKeyId);
    } else {
      ++detailRequest.current;
      setDetail(null);
      setDetailError(null);
    }
  }, [selectedKeyId, days, reportRefresh]);

  // Open/close native revoke <dialog>
  useEffect(() => {
    const dialog = revokeDialogRef.current;
    if (!dialog) return;
    const cleanupFallback = attachLightDismissFallback(dialog);
    if (revokeTarget && !dialog.open) {
      dialog.returnValue = "";
      dialog.showModal();
    } else if (!revokeTarget && dialog.open) {
      dialog.close("");
    }
    return cleanupFallback;
  }, [revokeTarget]);

  // Open/close native edit <dialog>
  useEffect(() => {
    const dialog = editDialogRef.current;
    if (!dialog) return;
    const cleanupFallback = attachLightDismissFallback(dialog);
    if (editTarget && !dialog.open) {
      dialog.returnValue = "";
      dialog.showModal();
    } else if (!editTarget && dialog.open) {
      dialog.close("");
    }
    return cleanupFallback;
  }, [editTarget]);

  const handleRevokeDialogClose = async () => {
    const dialog = revokeDialogRef.current;
    const result = dialog?.returnValue ?? "";
    if (dialog) dialog.returnValue = "";
    const target = revokeTarget;
    setRevokeTarget(null);
    if (result === "revoke" && target) {
      setError(null);
      try {
        await api.revokeKey(target.id);
        loadOverview();
        if (selectedKeyId === target.id) {
          loadDetail(target.id);
        }
        onKeysChanged?.();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to revoke API key.");
      }
    }
  };

  const openEditDialog = (key: { id: string; name: string; default_team: string | null }) => {
    editDialogVersion.current += 1;
    setEditName(key.name);
    setEditTeam(key.default_team ?? "");
    setEditError(null);
    setEditTarget(key);
  };

  const handleEditDialogClose = () => {
    const dialog = editDialogRef.current;
    if (dialog?.open) return;
    if (dialog) dialog.returnValue = "";
    editDialogVersion.current += 1;
    setEditError(null);
    setEditTarget(null);
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editTarget || !editName.trim() || savingEdit) return;
    const version = editDialogVersion.current;
    setSavingEdit(true);
    setEditError(null);
    setError(null);
    try {
      await api.updateKey(editTarget.id, {
        name: editName.trim(),
        default_team: editTeam.trim() || null,
      });
      if (editDialogVersion.current === version) {
        editDialogRef.current?.close("save");
      }
      loadOverview();
      if (selectedKeyId === editTarget.id) {
        loadDetail(editTarget.id);
      }
      onKeysChanged?.();
    } catch (err) {
      if (editDialogVersion.current === version && editDialogRef.current?.open) {
        setEditError(err instanceof Error ? err.message : "Failed to update API key.");
      }
    } finally {
      setSavingEdit(false);
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    setError(null);
    try {
      const res = await api.createKey(newKeyName || "Team Key", newKeyTeam || undefined);
      setCreatedKey({ key: res.key, expires_at: res.expires_at });
      setNewKeyName("");
      setNewKeyTeam("");
      onKeyCreated?.(res.key);
      onKeysChanged?.();
      loadOverview();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create API key.");
    } finally {
      setCreating(false);
    }
  };

  const copyText = (id: string, text: string) => {
    navigator.clipboard
      ?.writeText(text)
      .then(() => {
        setCopiedId(id);
        setTimeout(() => setCopiedId(null), 1500);
      })
      .catch(() => {
        setError("Could not copy to clipboard.");
      });
  };

  const renderDialogs = () => (
    <>
      {/* Native modal <dialog> for destructive Revoke confirmation */}
      <dialog
        ref={revokeDialogRef}
        aria-labelledby={revokeTitleId}
        onClose={handleRevokeDialogClose}
        {...({ closedby: "any" } as Record<string, string>)}
        className="m-auto w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 text-slate-900 shadow-2xl"
      >
        <h2 id={revokeTitleId} className="text-base font-semibold text-slate-900">
          Revoke ingest API key?
        </h2>
        {revokeTarget && (
          <p className="mt-2 text-xs leading-relaxed text-slate-600">
            Revoking <span className="font-semibold text-slate-900">{revokeTarget.name}</span> (
            <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px]">
              {revokeTarget.prefix}…
            </code>
            ) immediately blocks all future OTLP telemetry using this key. Historical metrics and
            usage statistics remain preserved.
          </p>
        )}
        <form method="dialog" className="mt-5 flex items-center justify-end gap-2">
          <button
            type="submit"
            value="cancel"
            autoFocus
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            value="revoke"
            className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-rose-700"
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            Revoke Key
          </button>
        </form>
      </dialog>

      {/* Native modal <dialog> for editing Key metadata */}
      <dialog
        ref={editDialogRef}
        aria-labelledby={editTitleId}
        onClose={handleEditDialogClose}
        {...({ closedby: "any" } as Record<string, string>)}
        className="m-auto w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 text-slate-900 shadow-2xl"
      >
        <h2 id={editTitleId} className="text-base font-semibold text-slate-900">
          Edit API Key Settings
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          Update the display name or default team attribution for incoming OTLP telemetry.
        </p>
        <form onSubmit={handleSaveEdit} className="mt-4 space-y-3">
          <div>
            <label htmlFor="edit-key-name" className="block text-xs font-medium text-slate-700">
              Key Name
            </label>
            <input
              id="edit-key-name"
              type="text"
              required
              autoFocus
              value={editName}
              onChange={(e) => setEditName(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="edit-key-team" className="block text-xs font-medium text-slate-700">
              Default Team (optional)
            </label>
            <input
              id="edit-key-team"
              type="text"
              placeholder="e.g. Platform"
              value={editTeam}
              onChange={(e) => setEditTeam(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>
          {editError && (
            <AlertBanner variant="rose" className="px-3 py-2">
              <span role="alert">{editError}</span>
            </AlertBanner>
          )}
          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => editDialogRef.current?.close("cancel")}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={savingEdit || !editName.trim()}
              className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              {savingEdit ? "Saving…" : "Save Changes"}
            </button>
          </div>
        </form>
      </dialog>
    </>
  );

  // ── Per-Key Deep-Dive View ──────────────────────────────────────────────
  if (selectedKeyId) {
    const detailMatchesKey = detail?.key.id === selectedKeyId;
    if (!detailMatchesKey && !detailError) {
      return (
        <div className="space-y-4">
          <button
            type="button"
            onClick={() => setSelectedKeyId(null)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Back to API Keys
          </button>
          <div className="p-8 text-sm text-slate-500">Loading key performance telemetry…</div>
          {renderDialogs()}
        </div>
      );
    }

    if (!detail || !detailMatchesKey) {
      return (
        <div className="space-y-4">
          <button
            type="button"
            onClick={() => setSelectedKeyId(null)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Back to API Keys
          </button>
          <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
            {detailError ?? error ?? "Ingest key not found."}
          </div>
          {renderDialogs()}
        </div>
      );
    }

    const { key: k, window_summary: ws } = detail;
    const badge = STATUS_BADGE[k.status];

    const exportKeyCsv = () => {
      const safe = k.name.replace(/[^a-zA-Z0-9._-]/g, "_").toLowerCase();
      downloadCsv(
        `metis-key-${safe}-${days}d.csv`,
        [
          "day",
          "requests",
          "errors",
          "error_rate_pct",
          "events_ingested",
          "bytes_ingested",
          "avg_latency_ms",
          "max_latency_ms",
          "logs_requests",
          "metrics_requests",
          "traces_requests",
        ],
        detail.daily.map((d) => [
          d.day,
          d.requests,
          d.errors,
          d.error_rate_pct,
          d.events_ingested,
          d.bytes_ingested,
          d.avg_latency_ms,
          d.max_latency_ms,
          d.logs_requests,
          d.metrics_requests,
          d.traces_requests,
        ])
      );
    };

    return (
      <div className="space-y-6">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-2">
            <button
              type="button"
              onClick={() => setSelectedKeyId(null)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Back to API Keys
            </button>
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-lg font-semibold text-slate-900">{k.name}</h2>
              <span
                className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${badge.className}`}
              >
                {badge.label}
              </span>
              {k.default_team && (
                <span className="rounded-md bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
                  Team: {k.default_team}
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
              <span className="font-mono text-slate-700">{k.key_prefix}…</span>
              <span>First used: {k.first_used_at ? formatDateTime(k.first_used_at) : "Never"}</span>
              <span>Last used: {k.last_used_at ? formatDateTime(k.last_used_at) : "Never"}</span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Key telemetry date range"
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
            >
              <option value={7}>Last 7 days</option>
              <option value={14}>Last 14 days</option>
              <option value={30}>Last 30 days</option>
              <option value={90}>Last 90 days</option>
            </select>
            <button
              type="button"
              onClick={exportKeyCsv}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Export CSV
            </button>
            {getHistoryHref && onViewHistory && (
              <a
                href={getHistoryHref(k.key_prefix)}
                title={getTooltip("changes_view_history").text}
                onClick={(e) => {
                  if (isPlainLeftClick(e)) {
                    e.preventDefault();
                    onViewHistory(k.key_prefix);
                  }
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              >
                <History className="h-3.5 w-3.5" aria-hidden="true" />
                View history
              </a>
            )}
            {k.status !== "revoked" && (
              <>
                <button
                  type="button"
                  onClick={() => openEditDialog({ id: k.id, name: k.name, default_team: k.default_team })}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => setRevokeTarget({ id: k.id, name: k.name, prefix: k.key_prefix })}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Revoke
                </button>
              </>
            )}
          </div>
        </div>

        {/* KPI Cards */}
        {error && (
          <AlertBanner variant="rose" className="px-4 py-3">
            <span role="alert">{error}</span>
          </AlertBanner>
        )}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <KpiCard
            label={`Requests (${days}d)`}
            tooltipKey="key_requests"
            value={formatNumber(ws.requests)}
            subtext={`${formatNumber(k.request_count)} lifetime total`}
            accent="indigo"
            icon={<Activity className="h-4 w-4" />}
          />
          <KpiCard
            label="Usage Frequency"
            tooltipKey="key_frequency"
            value={`${ws.avg_daily_requests} / day`}
            subtext={`Active on ${ws.active_days} of ${days} days`}
            accent="emerald"
            icon={<Calendar className="h-4 w-4" />}
          />
          <KpiCard
            label={`Events & Payload (${days}d)`}
            tooltipKey="key_events_payload"
            value={formatNumber(ws.events_ingested)}
            subtext={`${formatBytes(ws.bytes_ingested)} · ${ws.events_per_request} events/req`}
            icon={<Database className="h-4 w-4" />}
          />
          <KpiCard
            label="Ingest Performance"
            tooltipKey="key_ingest_performance"
            value={`${ws.avg_latency_ms} ms`}
            subtext={`Peak ${ws.max_latency_ms} ms · ${ws.error_rate_pct}% errors (${ws.errors})`}
            accent={ws.error_rate_pct >= 5 ? "amber" : "default"}
            icon={<Gauge className="h-4 w-4" />}
          />
        </div>

        {/* Charts */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <ChartCard
            title="Daily Requests & Errors"
            tooltipKey="key_requests"
            subtitle="OTLP HTTP requests authenticated with this key"
            isEmpty={detail.daily.length === 0}
            emptyMessage={`No requests recorded in the last ${days} days.`}
          >
            <ResponsiveContainer width="100%" height={230}>
              <ComposedChart data={detail.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(d) => formatChartDate(String(d))}
                />
                <YAxis
                  yAxisId="left"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(String(label))}
                  cursor={{ fill: chartTheme.cursorFill }}
                />
                <Bar
                  yAxisId="left"
                  dataKey="logs_requests"
                  stackId="sig"
                  name="Logs"
                  fill={chartTheme.series.indigo}
                  radius={[0, 0, 0, 0]}
                />
                <Bar
                  yAxisId="left"
                  dataKey="metrics_requests"
                  stackId="sig"
                  name="Metrics"
                  fill={chartTheme.series.sky}
                />
                <Bar
                  yAxisId="left"
                  dataKey="traces_requests"
                  stackId="sig"
                  name="Traces"
                  fill={chartTheme.series.emerald}
                  radius={[3, 3, 0, 0]}
                />
                <Line
                  yAxisId="right"
                  type="monotone"
                  dataKey="errors"
                  name="Errors"
                  stroke={chartTheme.series.rose}
                  strokeWidth={2}
                  dot={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard
            title="Ingest Latency (ms)"
            tooltipKey="key_ingest_performance"
            subtitle="Daily average and peak server-side processing latency"
            isEmpty={detail.daily.length === 0}
            emptyMessage={`No latency samples in the last ${days} days.`}
          >
            <ResponsiveContainer width="100%" height={230}>
              <AreaChart data={detail.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke={chartTheme.gridStroke} />
                <XAxis
                  dataKey="day"
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  tickFormatter={(d) => formatChartDate(String(d))}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: chartTheme.tickFill }}
                  stroke={chartTheme.axisStroke}
                  unit="ms"
                />
                <Tooltip
                  contentStyle={chartTheme.tooltipContentStyle}
                  labelStyle={chartTheme.tooltipLabelStyle}
                  itemStyle={chartTheme.tooltipItemStyle}
                  labelFormatter={(label) => formatChartDate(String(label))}
                />
                <Area
                  type="monotone"
                  dataKey="max_latency_ms"
                  name="Peak Latency (ms)"
                  stroke={chartTheme.series.amber}
                  fill={chartTheme.areaFill.amber}
                  strokeWidth={1.5}
                />
                <Area
                  type="monotone"
                  dataKey="avg_latency_ms"
                  name="Avg Latency (ms)"
                  stroke={chartTheme.series.indigo}
                  fill={chartTheme.areaFill.indigo}
                  strokeWidth={2}
                />
              </AreaChart>
            </ResponsiveContainer>
          </ChartCard>
        </div>

        {/* Signal breakdown + Lifecycle metadata */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
            <div>
              <h3 className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                <span>Signal Breakdown ({days}d)</span>
                <InfoTooltip tooltipKey="key_signal_breakdown" />
              </h3>
              <p className="text-xs text-slate-500">Distribution across OTLP endpoints</p>
            </div>
            <div className="space-y-3 text-xs">
              {detail.signals.map((sig) => {
                const color =
                  sig.signal === "logs"
                    ? "bg-indigo-600"
                    : sig.signal === "metrics"
                      ? "bg-sky-500"
                      : "bg-emerald-500";
                return (
                  <div key={sig.signal} className="space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-medium capitalize text-slate-800">/v1/{sig.signal}</span>
                      <span className="tabular-nums text-slate-600">
                        {formatNumber(sig.requests)} reqs ({sig.share_pct}%)
                      </span>
                    </div>
                    <div className="h-2 overflow-hidden rounded-full bg-slate-100">
                      <div
                        className={`h-full rounded-full ${color}`}
                        style={{ width: `${Math.min(100, sig.share_pct)}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h3 className="text-sm font-semibold text-slate-900">Key Details &amp; Lifecycle</h3>
            <dl className="mt-3 divide-y divide-slate-100 text-xs">
              <div className="flex items-center justify-between py-2">
                <dt className="text-slate-500">Key Prefix</dt>
                <dd className="font-mono text-slate-900">{k.key_prefix}…</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-slate-500">Default Team</dt>
                <dd className="text-slate-900">{k.default_team || "Unassigned"}</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-slate-500">Created</dt>
                <dd className="tabular-nums text-slate-900">{formatDateTime(k.created_at)}</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="flex items-center gap-1 text-slate-500">Expires <InfoTooltip tooltipKey="key_expiry" /></dt>
                <dd className="tabular-nums text-slate-900">{k.expires_at ? formatDateTime(k.expires_at) : "Legacy key without expiry"}</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-slate-500">First Used</dt>
                <dd className="tabular-nums text-slate-900">
                  {k.first_used_at ? formatDateTime(k.first_used_at) : "Never"}
                </dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-slate-500">Last Used</dt>
                <dd className="tabular-nums text-slate-900">
                  {k.last_used_at
                    ? `${formatRelativeTime(k.last_used_at)} (${formatDateTime(k.last_used_at)})`
                    : "Never"}
                </dd>
              </div>
              {k.revoked_at && (
                <div className="flex items-center justify-between py-2">
                  <dt className="text-slate-500">Revoked At</dt>
                  <dd className="tabular-nums text-rose-700">{formatDateTime(k.revoked_at)}</dd>
                </div>
              )}
              <div className="flex items-center justify-between py-2">
                <dt className="text-slate-500">Last Signal / HTTP Status</dt>
                <dd className="font-mono text-slate-900">
                  {k.last_signal ? `/v1/${k.last_signal}` : "—"} · {k.last_status_code ?? "—"}
                </dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-slate-500">Lifetime Volume</dt>
                <dd className="tabular-nums text-slate-900">
                  {formatNumber(k.request_count)} reqs · {formatNumber(k.events_ingested)} events ·{" "}
                  {formatBytes(k.bytes_ingested)}
                </dd>
              </div>
            </dl>
          </div>
        </div>

        {renderDialogs()}
      </div>
    );
  }

  // ── Overview & Management Table View ────────────────────────────────────
  const columns: Column<IngestKeyStats>[] = [
    {
      key: "name",
      label: "API Key",
      tooltipKey: "key_table",
      sortValue: (k) => k.name,
      searchValue: (k) => `${k.name} ${k.key_prefix} ${k.default_team ?? ""} ${k.status}`,
      render: (k) => {
        const badge = STATUS_BADGE[k.status];
        return (
          <div className="space-y-0.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setSelectedKeyId(k.id);
                }}
                className="rounded text-left font-medium text-slate-900 hover:text-indigo-700 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
              >
                {k.name}
              </button>
              <span
                className={`inline-flex items-center rounded-full border px-1.5 py-0.5 text-[10px] font-medium ${badge.className}`}
              >
                {badge.label}
              </span>
            </div>
            <div className="flex items-center gap-2 font-mono text-[11px] text-slate-500">
              <span>{k.key_prefix}…</span>
              {k.default_team && (
                <span className="font-sans text-slate-600">· {k.default_team}</span>
              )}
            </div>
          </div>
        );
      },
    },
    {
      key: "first_used_at",
      label: "First Used",
      tooltipKey: "key_first_used",
      sortValue: (k) => k.first_used_at ?? "",
      render: (k) => (
        <span
          title={k.first_used_at ? formatDateTime(k.first_used_at) : "Never used"}
          className="whitespace-nowrap text-slate-700"
        >
          {k.first_used_at ? formatDate(k.first_used_at) : "Never"}
        </span>
      ),
    },
    {
      key: "last_used_at",
      label: "Last Used",
      tooltipKey: "key_last_used",
      sortValue: (k) => k.last_used_at ?? "",
      render: (k) => (
        <div
          title={k.last_used_at ? formatDateTime(k.last_used_at) : "Never used"}
          className="whitespace-nowrap"
        >
          <div className="text-slate-900">{formatRelativeTime(k.last_used_at)}</div>
          {k.last_signal && (
            <div className="font-mono text-[10px] text-slate-400">
              /v1/{k.last_signal} · {k.last_status_code ?? "—"}
            </div>
          )}
        </div>
      ),
    },
    {
      key: "expires_at",
      label: "Expires",
      tooltipKey: "key_expiry",
      headerClassName: "hidden lg:table-cell",
      cellClassName: "hidden tabular-nums lg:table-cell",
      sortValue: (k) => k.expires_at ?? "",
      render: (k) => k.expires_at ? formatDate(k.expires_at) : "No expiry",
    },
    {
      key: "avg_daily_requests",
      label: "Frequency",
      tooltipKey: "key_frequency",
      align: "right",
      sortValue: (k) => k.avg_daily_requests,
      render: (k) => (
        <div className="tabular-nums whitespace-nowrap">
          <div className="font-medium text-slate-900">{k.avg_daily_requests} / day</div>
          <div className="text-[10px] text-slate-400">
            24h: {formatNumber(k.requests_24h)} · 7d: {formatNumber(k.requests_7d)}
          </div>
        </div>
      ),
    },
    {
      key: "window_requests",
      label: `Requests (${days}d)`,
      tooltipKey: "key_requests",
      align: "right",
      sortValue: (k) => k.window_requests,
      render: (k) => (
        <div className="tabular-nums whitespace-nowrap">
          <div className="font-medium text-slate-900">{formatNumber(k.window_requests)}</div>
          <div className="text-[10px] text-slate-400">
            {formatNumber(k.window_events)} events · {formatBytes(k.window_bytes)}
          </div>
        </div>
      ),
    },
    {
      key: "window_avg_latency_ms",
      label: "Performance",
      tooltipKey: "key_ingest_performance",
      align: "right",
      sortValue: (k) => k.window_avg_latency_ms,
      render: (k) => (
        <div className="tabular-nums whitespace-nowrap">
          <div className="font-medium text-slate-900">
            {k.window_requests > 0 ? `${k.window_avg_latency_ms} ms` : "—"}
          </div>
          <div
            className={`text-[10px] ${
              k.window_error_rate_pct >= 5 ? "font-medium text-rose-600" : "text-slate-400"
            }`}
          >
            {k.window_error_rate_pct}% err ({k.window_errors})
          </div>
        </div>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      tooltipKey: "key_actions",
      align: "right",
      render: (k) => (
        <div
          className="inline-flex items-center justify-end gap-1"
          onClick={(e) => e.stopPropagation()}
        >
          {k.status !== "revoked" && (
            <>
              <button
                type="button"
                onClick={() => openEditDialog({ id: k.id, name: k.name, default_team: k.default_team })}
                title="Edit key settings"
                aria-label={`Edit ${k.name}`}
                className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              >
                <Pencil className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => setRevokeTarget({ id: k.id, name: k.name, prefix: k.key_prefix })}
                title="Revoke key"
                aria-label={`Revoke ${k.name}`}
                className="rounded-md p-1.5 text-rose-600 hover:bg-rose-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </>
          )}
        </div>
      ),
    },
  ];

  const summary = overview?.summary;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-900">
            <KeyRound className="h-5 w-5 text-indigo-600" aria-hidden="true" />
            Ingest API Keys &amp; Telemetry
          </h1>
          <p className="text-sm text-slate-500">
            Monitor key usage frequency, ingest latency, error rates, and lifecycle across all
            write-only OTLP keys. Click any key for daily performance charts.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
            <input
              type="checkbox"
              checked={includeRevoked}
              onChange={(e) => setIncludeRevoked(e.target.checked)}
              className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            Show revoked
          </label>
          <select
            aria-label="API keys date range"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
          >
            <option value={7}>Last 7 days</option>
            <option value={14}>Last 14 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </select>
        </div>
      </div>

      {/* Summary KPIs */}
      {summary && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <KpiCard
            label="Active Keys"
            tooltipKey="key_overview_active"
            value={String(summary.active_keys)}
            subtext={`${summary.total_keys} total · ${summary.unused_keys} unused · ${summary.expired_keys} expired · ${summary.revoked_keys} revoked`}
            accent="emerald"
            icon={<KeyRound className="h-4 w-4" />}
          />
          <KpiCard
            label={`Ingest Requests (${days}d)`}
            tooltipKey="key_overview_requests"
            value={formatNumber(summary.window_requests)}
            subtext={`${formatNumber(summary.total_requests)} lifetime across all keys`}
            accent="indigo"
            icon={<Activity className="h-4 w-4" />}
          />
          <KpiCard
            label={`Events Ingested (${days}d)`}
            tooltipKey="key_overview_total"
            value={formatNumber(summary.window_events)}
            subtext={`${formatBytes(summary.window_bytes)} total OTLP payload`}
            icon={<Database className="h-4 w-4" />}
          />
          <KpiCard
            label="Avg Ingest Latency"
            tooltipKey="key_overview_errors"
            value={`${summary.avg_latency_ms} ms`}
            subtext={`${summary.error_rate_pct}% error rate (${summary.window_errors} errors)`}
            accent={summary.error_rate_pct >= 5 ? "amber" : "default"}
            icon={summary.error_rate_pct >= 5 ? <AlertTriangle className="h-4 w-4" /> : <Clock className="h-4 w-4" />}
          />
        </div>
      )}

      {/* Create Key Form */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-900">Create New Ingest Key</h2>
          <span className="text-[11px] text-slate-400">
            Write-only · valid strictly on /v1/logs, /v1/metrics, /v1/traces
          </span>
        </div>
        <form onSubmit={handleCreate} className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            placeholder="Key name (e.g. MDM Rollout)"
            aria-label="New key name"
            value={newKeyName}
            onChange={(e) => setNewKeyName(e.target.value)}
            className="min-w-52 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
          />
          <input
            type="text"
            placeholder="Default team (optional)"
            aria-label="Default team"
            value={newKeyTeam}
            onChange={(e) => setNewKeyTeam(e.target.value)}
            className="min-w-44 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={creating}
            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            {creating ? "Creating…" : "Create Key"}
          </button>
        </form>

        {createdKey && (
          <AlertBanner variant="amber" className="p-3">
            <div className="flex items-center justify-between gap-2 font-medium">
              <span>Copy this key now. It expires on {formatDateTime(createdKey.expires_at)}.</span>
              <button type="button" onClick={() => setCreatedKey(null)} className="underline">Hide key</button>
            </div>
            <div className="mt-1.5 flex items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5 font-mono text-slate-900">
              <span className="truncate">{createdKey.key}</span>
              <button
                type="button"
                onClick={() => copyText("new-key", createdKey.key)}
                aria-label="Copy new API key"
                className="text-indigo-600 hover:text-indigo-800"
              >
                {copiedId === "new-key" ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
              </button>
            </div>
          </AlertBanner>
        )}
      </div>

      {error && (
        <AlertBanner variant="rose" className="px-4 py-3">
          {error}
        </AlertBanner>
      )}

      {/* Keys Performance Table */}
      {loading && !overview ? (
        <div className="p-8 text-sm text-slate-500">Loading ingest API keys…</div>
      ) : (
        <DataTable
          title="Ingest API Keys"
          titleTooltipKey="key_table"
          rows={overview?.keys ?? []}
          columns={columns}
          rowKey={(k) => k.id}
          defaultSortKey="window_requests"
          defaultSortDir="desc"
          searchPlaceholder="Filter by name, prefix, team, status…"
          emptyMessage="No ingest API keys found."
          onRowClick={(k) => setSelectedKeyId(k.id)}
        />
      )}

      {renderDialogs()}
    </div>
  );
}
