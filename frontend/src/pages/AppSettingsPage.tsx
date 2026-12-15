import { useReportRefresh } from "../lib/useAnalyticsData";
import { useEffect, useState, type FormEvent } from "react";
import { RotateCcw, Save, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  AlertBanner, Button, SettingsRow, SettingsSection, settingsControlClass,
} from "../components/ui";
import { WorkspaceAccessSettings } from "../components/WorkspaceAccessSettings";
import { ModelPricingSettings } from "../components/ModelPricingSettings";
import { ReportImportSettings } from "../components/ReportImportSettings";
import { UsageTelemetrySettings } from "../components/UsageTelemetrySettings";
import { resolveLocale } from "../i18n";
import {
  api,
  type AppSettings,
  type AppSettingsResponse,
  type AuthUser,
  type PrivacyMode,
  type SetupResponse,
  type UsageTelemetryStatus,
  type WorkspaceSummary,
} from "../lib/api";
import {
  DEFAULT_APP_SETTINGS, formatDate, formatDateTime, getAllIanaTimezones, getBrowserTimezone,
} from "../lib/localization";
import { getMoneyDisplay } from "../lib/money";
import type { SettingsTab } from "../lib/router";

interface Props {
  section: SettingsTab;
  initial: AppSettingsResponse;
  onSettingsSaved: (result: AppSettingsResponse) => void;
  authUser?: AuthUser | null;
  billingEnabled?: boolean;
  isDemo?: boolean;
  activeWorkspace?: WorkspaceSummary | null;
  billingBanner?: "success" | "canceled" | null;
  billingWorkspaceId?: string | null;
  onDismissBillingBanner?: () => void;
  onWorkspacesChanged?: (workspaces: WorkspaceSummary[], selectSlug?: string) => void;
  onWorkspaceDeleted?: (id: string) => void;
  onCurrentUserAccessChanged?: () => Promise<void> | void;
  onPrivacyChanged?: () => void;
  onUsageTelemetryChanged?: (status: UsageTelemetryStatus) => void;
}

const TIMEZONES = getAllIanaTimezones().sort();

const PREFERENCE_FIELDS = ["timezone", "locale", "date_format", "time_format", "week_starts_on", "display_currency"] as const;
const ANALYTICS_FIELDS = ["default_date_range_days", "default_dormant_days", "cache_hit_target_pct", "default_seat_cost_usd"] as const;

export function AppSettingsPage({
  section,
  initial,
  onSettingsSaved,
  authUser = null,
  billingEnabled = false,
  isDemo = false,
  activeWorkspace = null,
  billingBanner = null,
  billingWorkspaceId,
  onDismissBillingBanner,
  onWorkspacesChanged,
  onWorkspaceDeleted,
  onCurrentUserAccessChanged,
  onPrivacyChanged,
  onUsageTelemetryChanged,
}: Props) {
  const { t } = useTranslation();
  const { requestedCurrency, quote, usingFallback } = getMoneyDisplay();
  const [editedName, setEditedName] = useState<string | null>(null);
  const [edits, setEdits] = useState<Partial<AppSettings>>({});
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<{ section: SettingsTab; status: "saved" | "error" } | null>(null);
  const orgName = editedName ?? initial.org_name;
  const draft = { ...initial.settings, ...edits };
  const autoLocale = resolveLocale("auto", draft.timezone);
  const fields: readonly (keyof AppSettings)[] = section === "preferences" ? PREFERENCE_FIELDS
    : section === "analytics" ? ANALYTICS_FIELDS : [];
  const changedFields = fields.filter((field) => !Object.is(draft[field], initial.settings[field]));
  const hasInvalidAnalytics =
    section === "analytics" &&
    (!Number.isFinite(draft.default_dormant_days) ||
      draft.default_dormant_days < 1 ||
      draft.default_dormant_days > 365 ||
      !Number.isFinite(draft.cache_hit_target_pct) ||
      draft.cache_hit_target_pct < 10 ||
      draft.cache_hit_target_pct > 95 ||
      !Number.isFinite(draft.default_seat_cost_usd) ||
      draft.default_seat_cost_usd < 0 ||
      draft.default_seat_cost_usd > 10000);
  const hasChanges = section === "workspace" ? orgName.trim() !== initial.org_name : changedFields.length > 0;

  function clearNotice() {
    setNotice((previous) => previous?.section === section ? null : previous);
  }

  const update = <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => {
    setEdits((previous) => ({ ...previous, [key]: value }));
    clearNotice();
  };

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!hasChanges || hasInvalidAnalytics || saving) return;
    const payload = section === "workspace" ? { org_name: orgName.trim() }
      : Object.fromEntries(changedFields.map((field) => [field, draft[field]]));
    setSaving(true);
    clearNotice();
    try {
      const result = await api.updateSettings(payload);
      if (section === "workspace") {
        setEditedName((previous) => previous === editedName ? null : previous);
      } else {
        setEdits((previous) => {
          const remaining = { ...previous };
          for (const field of changedFields) {
            if (previous[field] === draft[field]) delete remaining[field];
          }
          return remaining;
        });
      }
      setNotice({ section, status: "saved" });
      onSettingsSaved(result);
    } catch {
      setNotice({ section, status: "error" });
    } finally {
      setSaving(false);
    }
  }

  if (section === "exports") return null;
  if (section === "imports") {
    return (
      <div className="space-y-5">
        {!isDemo && <ReportImportSettings />}
        <SettingsSection title="Storage and privacy">
          <dl className="divide-y divide-slate-200 text-xs">
            {[
              ["Database timestamps", `${initial.storage_timezone} (TIMESTAMPTZ)`],
              ["Telemetry ingestion", "Zero-proxy OTLP/HTTP"],
              ["Privacy allowlist", "Enforced server-side"],
            ].map(([term, description]) => (
              <div key={term} className="grid gap-1 py-2 first:pt-0 last:pb-0 sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
                <dt className="text-slate-500">{term}</dt>
                <dd className="font-medium text-slate-900">{description}</dd>
              </div>
            ))}
          </dl>
        </SettingsSection>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <form onSubmit={save} className="space-y-5">
        {section === "preferences" && (
          <SettingsSection title={t("settings.localization")} tooltipKey="app_settings_localization">
            <div className="divide-y divide-slate-200">
              <SettingsRow label={t("settings.displayTimezone")} htmlFor="settings-timezone" tooltipKey="app_settings_timezone">
                <div className="space-y-2">
                  <input id="settings-timezone" list="settings-timezones" value={draft.timezone} required
                    maxLength={64} placeholder="Search IANA timezones" className={settingsControlClass}
                    onChange={(event) => update("timezone", event.target.value)} />
                  <datalist id="settings-timezones">
                    {TIMEZONES.map((zone) => <option key={zone} value={zone} />)}
                  </datalist>
                  <button type="button" className="rounded text-xs font-medium text-indigo-700 hover:underline"
                    onClick={() => update("timezone", getBrowserTimezone())}>{t("settings.useBrowserTimezone")}</button>
                  <DisplayClock settings={draft} />
                </div>
              </SettingsRow>
              <SettingsRow label={t("settings.languageLocale")} htmlFor="settings-locale" tooltipKey="app_settings_locale">
                <select id="settings-locale" value={draft.locale} className={settingsControlClass}
                  onChange={(event) => update("locale", event.target.value as AppSettings["locale"])}>
                  <option value="auto">{t("settings.localeAuto", { resolved: autoLocale })}</option>
                  <option value="en-AU">{t("settings.localeEnAU")}</option>
                  <option value="en-GB">{t("settings.localeEnGB")}</option>
                  <option value="en-US">{t("settings.localeEnUS")}</option>
                </select>
              </SettingsRow>
              <SettingsRow label="Date Format" htmlFor="settings-date-format" tooltipKey="app_settings_date_format">
                <select id="settings-date-format" value={draft.date_format} className={settingsControlClass}
                  onChange={(event) => update("date_format", event.target.value as AppSettings["date_format"])}>
                  <option value="iso">ISO (YYYY-MM-DD)</option>
                  <option value="dmy">Day/Month/Year (DD/MM/YYYY)</option>
                  <option value="mdy">Month/Day/Year (MM/DD/YYYY)</option>
                  <option value="medium">Medium (29 Nov 2026)</option>
                </select>
              </SettingsRow>
              <SettingsRow label="Time Format" htmlFor="settings-time-format" tooltipKey="app_settings_time_format">
                <select id="settings-time-format" value={draft.time_format} className={settingsControlClass}
                  onChange={(event) => update("time_format", event.target.value as AppSettings["time_format"])}>
                  <option value="24h">24-hour (14:30)</option>
                  <option value="12h">12-hour (2:30 PM)</option>
                </select>
              </SettingsRow>
              <SettingsRow label="Week Starts On" htmlFor="settings-week-start" tooltipKey="app_settings_week_start">
                <select id="settings-week-start" value={draft.week_starts_on} className={settingsControlClass}
                  onChange={(event) => update("week_starts_on", event.target.value as AppSettings["week_starts_on"])}>
                  <option value="monday">Monday</option>
                  <option value="sunday">Sunday</option>
                </select>
              </SettingsRow>
              <SettingsRow label="Display Currency" htmlFor="settings-display-currency" tooltipKey="display_currency">
                <div>
                  <select id="settings-display-currency" value={draft.display_currency} className={settingsControlClass}
                    onChange={(event) => update("display_currency", event.target.value as AppSettings["display_currency"])}>
                    <option value="auto">Automatic from timezone</option>
                    <option value="USD">USD (US dollar)</option>
                    <option value="AUD">AUD (Australian dollar)</option>
                    <option value="EUR">EUR (Euro)</option>
                    <option value="GBP">GBP (British pound)</option>
                    <option value="CAD">CAD (Canadian dollar)</option>
                    <option value="NZD">NZD (New Zealand dollar)</option>
                    <option value="SGD">SGD (Singapore dollar)</option>
                    <option value="JPY">JPY (Japanese yen)</option>
                  </select>
                  {(quote || usingFallback) && (
                    <p className="mt-1.5 text-[11px] text-slate-500">
                      {quote
                        ? `Approximate ${quote.currency} · ECB rate from ${formatDate(quote.as_of, draft)}`
                        : `${requestedCurrency} reference rate unavailable · showing USD`}
                    </p>
                  )}
                </div>
              </SettingsRow>
            </div>
          </SettingsSection>
        )}
        {section === "analytics" && (
          <SettingsSection title="Reporting Defaults" tooltipKey="app_settings_defaults">
            <div className="divide-y divide-slate-200">
              <SettingsRow label="Default Date Range" htmlFor="settings-default-range" tooltipKey="app_settings_default_range">
                <select id="settings-default-range" value={draft.default_date_range_days} className={settingsControlClass}
                  onChange={(event) => update("default_date_range_days", Number(event.target.value) as AppSettings["default_date_range_days"])}>
                  {[7, 14, 30, 90].map((days) => <option key={days} value={days}>Last {days} days</option>)}
                </select>
              </SettingsRow>
              <SettingsRow label="Seat Dormancy Threshold (days)" htmlFor="settings-dormant-days" tooltipKey="app_settings_dormant_days">
                <input id="settings-dormant-days" type="number" required min={1} max={365} className={settingsControlClass}
                  value={Number.isNaN(draft.default_dormant_days) ? "" : draft.default_dormant_days}
                  onChange={(event) => update("default_dormant_days", event.target.value === "" ? Number.NaN : Number(event.target.value))} />
              </SettingsRow>
              <SettingsRow label="Cache Hit Ratio Target (%)" htmlFor="settings-cache-target" tooltipKey="app_settings_cache_target">
                <input id="settings-cache-target" type="number" required min={10} max={95} className={settingsControlClass}
                  value={Number.isNaN(draft.cache_hit_target_pct) ? "" : draft.cache_hit_target_pct}
                  onChange={(event) => update("cache_hit_target_pct", event.target.value === "" ? Number.NaN : Number(event.target.value))} />
              </SettingsRow>
              <SettingsRow label="Fallback Monthly Seat Cost (USD)" htmlFor="settings-seat-cost" tooltipKey="app_settings_seat_cost">
                <input id="settings-seat-cost" type="number" required min={0} max={10000} step={0.01}
                  className={settingsControlClass}
                  value={Number.isNaN(draft.default_seat_cost_usd) ? "" : draft.default_seat_cost_usd}
                  onChange={(event) => update("default_seat_cost_usd", event.target.value === "" ? Number.NaN : Number(event.target.value))} />
              </SettingsRow>
            </div>
          </SettingsSection>
        )}
        {section === "workspace" && (
          <SettingsSection title="Workspace Details">
            <SettingsRow label={t("settings.orgName")} htmlFor="settings-org-name" tooltipKey="app_settings_org_name">
              <input id="settings-org-name" value={orgName} maxLength={120} required className={settingsControlClass}
                onChange={(event) => { setEditedName(event.target.value); clearNotice(); }} />
            </SettingsRow>
          </SettingsSection>
        )}

        {notice?.section === section && notice.status === "error" && (
          <AlertBanner variant="rose"><span role="alert">Could not save settings. Check your entries and try again.</span></AlertBanner>
        )}
        {notice?.section === section && notice.status === "saved" && (
          <p role="status" className="text-xs font-medium text-emerald-700">Settings saved.</p>
        )}
        <footer className="flex flex-wrap justify-end gap-2">
          {fields.length > 0 && (
            <Button onClick={() => {
              setEdits((previous) => ({
                ...previous,
                ...Object.fromEntries(fields.map((field) => [field, DEFAULT_APP_SETTINGS[field]])),
              }));
              clearNotice();
            }} disabled={saving}>
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> Reset Defaults
            </Button>
          )}
          <Button variant="primary" type="submit" disabled={saving || !hasChanges || hasInvalidAnalytics}>
            <Save className="h-3.5 w-3.5" aria-hidden="true" /> {saving ? "Saving…" : "Save Settings"}
          </Button>
        </footer>
      </form>
      {section === "analytics" && !isDemo && <ModelPricingSettings />}
      {section === "workspace" && !isDemo && (
        <PrivacyCaptureSettings
          workspaceKey={activeWorkspace?.id ?? "default"}
          onPrivacyChanged={onPrivacyChanged}
        />
      )}
      {section === "workspace" && !isDemo && (
        <UsageTelemetrySettings onTelemetryChanged={onUsageTelemetryChanged} />
      )}
      {section === "workspace" && (
        <WorkspaceAccessSettings
          key={activeWorkspace?.id ?? "live"}
          authUser={authUser}
          billingEnabled={billingEnabled}
          isDemo={isDemo}
          activeWorkspace={activeWorkspace}
          billingBanner={billingBanner}
          billingWorkspaceId={billingWorkspaceId}
          onDismissBillingBanner={onDismissBillingBanner}
          onWorkspacesChanged={onWorkspacesChanged}
          onWorkspaceDeleted={onWorkspaceDeleted}
          onCurrentUserAccessChanged={onCurrentUserAccessChanged}
        />
      )}
    </div>
  );
}

function DisplayClock({ settings }: { settings: AppSettings }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <dl className="space-y-1 rounded-lg bg-slate-50 p-2.5 text-xs">
      <div className="flex flex-wrap justify-between gap-x-3 gap-y-1">
        <dt className="text-slate-500">Workspace time</dt>
        <dd className="font-mono tabular-nums text-indigo-700">{formatDateTime(now, settings, true)}</dd>
      </div>
      <div className="flex flex-wrap justify-between gap-x-3 gap-y-1">
        <dt className="text-slate-500">UTC reference</dt>
        <dd className="font-mono tabular-nums text-slate-700">
          {formatDateTime(now, { timezone: "UTC", time_format: "24h", date_format: "iso" }, true)}
        </dd>
      </div>
    </dl>
  );
}

function PrivacyCaptureSettings({
  workspaceKey,
  onPrivacyChanged,
}: {
  workspaceKey: string;
  onPrivacyChanged?: () => void;
}) {
  const [setup, setSetup] = useState<SetupResponse | null>(null);
  const [privacyMode, setPrivacyMode] = useState<PrivacyMode>("privacy_first");
  const [retentionDays, setRetentionDays] = useState<number | "">(14);
  const reportRefresh = useReportRefresh();
  const [captureCount, setCaptureCount] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [purging, setPurging] = useState(false);
  const [confirmPurge, setConfirmPurge] = useState(false);
  const [status, setStatus] = useState<{ kind: "saved" | "purged" | "error"; message: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setStatus(null);
    setConfirmPurge(false);
    Promise.all([
      api.setup(controller.signal),
      api.contentCaptures({ days: 90, limit: 1 }, controller.signal).catch(() => null),
    ])
      .then(([setupRes, capturesRes]) => {
        if (controller.signal.aborted) return;
        setSetup(setupRes);
        setPrivacyMode((value) => !setup || value === setup.privacy_mode ? setupRes.privacy_mode : value);
        setRetentionDays((value) => !setup || value === setup.content_retention_days ? setupRes.content_retention_days : value);
        setCaptureCount(capturesRes ? capturesRes.total_count : null);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setStatus({ kind: "error", message: "Could not load content capture settings." });
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [workspaceKey, reportRefresh]);

  const validRetention = retentionDays !== "" && Number.isInteger(retentionDays) && retentionDays >= 1 && retentionDays <= 90;
  const hasChanges =
    setup !== null && validRetention &&
    (privacyMode !== setup.privacy_mode || retentionDays !== setup.content_retention_days);

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!setup || !hasChanges || !validRetention || saving) return;
    setSaving(true);
    setStatus(null);
    try {
      const updated = await api.updatePreferences(
        setup.enabled_agents,
        undefined,
        privacyMode,
        retentionDays
      );
      setSetup({
        ...setup,
        privacy_mode: updated.privacy_mode,
        content_retention_days: updated.content_retention_days,
      });
      setPrivacyMode(updated.privacy_mode);
      setRetentionDays(updated.content_retention_days);
      setStatus({ kind: "saved", message: "Content capture settings saved." });
      onPrivacyChanged?.();
    } catch {
      setStatus({ kind: "error", message: "Could not save content capture settings." });
    } finally {
      setSaving(false);
    }
  }

  async function handlePurge() {
    if (purging) return;
    setPurging(true);
    setStatus(null);
    try {
      const res = await api.purgeContentCaptures();
      setCaptureCount(0);
      setConfirmPurge(false);
      setStatus({
        kind: "purged",
        message: `Purged ${res.deleted.toLocaleString()} stored capture record${res.deleted === 1 ? "" : "s"} and invalidated older queued captures.`,
      });
    } catch {
      setStatus({ kind: "error", message: "Could not purge stored captures." });
    } finally {
      setPurging(false);
    }
  }

  return (
    <form onSubmit={handleSave} className="space-y-4">
      <SettingsSection title="Telemetry Content Capture" tooltipKey="privacy_mode">
        {loading ? (
          <p className="text-xs text-slate-500">Loading content capture settings…</p>
        ) : (
          <div className="divide-y divide-slate-100">
            <SettingsRow label="Content policy" htmlFor="settings-privacy-mode" tooltipKey="privacy_mode">
              <select
                id="settings-privacy-mode"
                className={settingsControlClass}
                value={privacyMode}
                onChange={(event) => {
                  setPrivacyMode(event.target.value as PrivacyMode);
                  setStatus(null);
                }}
              >
                <option value="privacy_first">Metadata only</option>
                <option value="full_capture">Content capture</option>
              </select>
            </SettingsRow>
            <SettingsRow
              label="Content Retention (days)"
              htmlFor="settings-content-retention"
              tooltipKey="content_retention_days"
            >
              <input
                id="settings-content-retention"
                type="number"
                required
                min={1}
                max={90}
                className={settingsControlClass}
                value={retentionDays}
                onChange={(event) => {
                  setRetentionDays(event.target.value === "" ? "" : event.target.valueAsNumber);
                  setStatus(null);
                }}
              />
            </SettingsRow>
            <SettingsRow
              label="Stored Content Captures"
              htmlFor="settings-purge-captures"
              tooltipKey="purge_content_captures"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs tabular-nums text-slate-600">
                  {captureCount === null
                    ? "Admin access required"
                    : `${captureCount.toLocaleString()} record${captureCount === 1 ? "" : "s"} in last 90d`}
                </span>
                {confirmPurge ? (
                  <div className="flex items-center gap-2">
                    <Button
                      id="settings-purge-captures"
                      className="border-rose-300 text-rose-700 hover:bg-rose-50"
                      onClick={handlePurge}
                      disabled={purging}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      {purging ? "Purging…" : "Confirm Purge"}
                    </Button>
                    <Button onClick={() => setConfirmPurge(false)} disabled={purging}>
                      Cancel
                    </Button>
                  </div>
                ) : (
                  <Button
                    id="settings-purge-captures"
                    onClick={() => setConfirmPurge(true)}
                    disabled={purging || captureCount === null}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Purge Captures
                  </Button>
                )}
              </div>
            </SettingsRow>
          </div>
        )}
      </SettingsSection>

      {status?.kind === "error" && (
        <AlertBanner variant="rose"><span role="alert">{status.message}</span></AlertBanner>
      )}
      {(status?.kind === "saved" || status?.kind === "purged") && (
        <p role="status" className="text-xs font-medium text-emerald-700">{status.message}</p>
      )}

      <div className="flex justify-end">
        <Button variant="primary" type="submit" disabled={loading || saving || !hasChanges}>
          <Save className="h-3.5 w-3.5" aria-hidden="true" />
          {saving ? "Saving…" : "Save Privacy Settings"}
        </Button>
      </div>
    </form>
  );
}
