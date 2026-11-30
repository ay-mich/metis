import { useEffect, useState, type FormEvent } from "react";
import { Monitor, Moon, RotateCcw, Save, Sun } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  AlertBanner, Button, SettingsRow, SettingsSection, settingsControlClass,
} from "../components/ui";
import { WorkspaceAccessSettings } from "../components/WorkspaceAccessSettings";
import { resolveLocale } from "../i18n";
import {
  api,
  type AppSettings,
  type AppSettingsResponse,
  type AuthUser,
  type WorkspaceSummary,
} from "../lib/api";
import {
  DEFAULT_APP_SETTINGS, formatDateTime, getAllIanaTimezones, getBrowserTimezone,
} from "../lib/localization";
import { applyColorScheme, getStoredColorScheme, subscribeColorScheme } from "../lib/theme";

interface Props {
  initial: AppSettingsResponse;
  onSettingsSaved: (result: AppSettingsResponse) => void;
  authUser?: AuthUser | null;
  billingEnabled?: boolean;
  isDemo?: boolean;
  onWorkspacesChanged?: (workspaces: WorkspaceSummary[], selectSlug?: string) => void;
}

const TIMEZONES = getAllIanaTimezones().sort();

export function AppSettingsPage({
  initial,
  onSettingsSaved,
  authUser = null,
  billingEnabled = false,
  isDemo = false,
  onWorkspacesChanged,
}: Props) {
  const { t } = useTranslation();
  const [orgName, setOrgName] = useState(initial.org_name);
  const [draft, setDraft] = useState(initial.settings);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<"saved" | "error" | null>(null);
  const autoLocale = resolveLocale("auto", draft.timezone);

  const update = <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => {
    setDraft((previous) => ({ ...previous, [key]: value }));
    setNotice(null);
  };

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setNotice(null);
    try {
      const result = await api.updateSettings({ ...draft, org_name: orgName.trim() || undefined });
      setOrgName(result.org_name);
      setDraft(result.settings);
      setNotice("saved");
      onSettingsSaved(result);
    } catch {
      setNotice("error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-6">
    <form onSubmit={save} className="space-y-5">
      <SettingsSection title={t("settings.workspaceAndAnalytics")} tooltipKey="app_settings_defaults">
        <div className="divide-y divide-slate-200">
          <SettingsRow label={t("settings.orgName")} htmlFor="settings-org-name" tooltipKey="app_settings_org_name">
            <input id="settings-org-name" value={orgName} maxLength={120} className={settingsControlClass}
              onChange={(event) => { setOrgName(event.target.value); setNotice(null); }} />
          </SettingsRow>
          <SettingsRow label="Default Date Range" htmlFor="settings-default-range" tooltipKey="app_settings_default_range">
            <select id="settings-default-range" value={draft.default_date_range_days} className={settingsControlClass}
              onChange={(event) => update("default_date_range_days", Number(event.target.value) as AppSettings["default_date_range_days"])}>
              {[7, 14, 30, 90].map((days) => <option key={days} value={days}>Last {days} days</option>)}
            </select>
          </SettingsRow>
          <SettingsRow label="Seat Dormancy Threshold (days)" htmlFor="settings-dormant-days" tooltipKey="app_settings_dormant_days">
            <input id="settings-dormant-days" type="number" required min={1} max={365} className={settingsControlClass}
              value={draft.default_dormant_days} onChange={(event) => update("default_dormant_days", Number(event.target.value))} />
          </SettingsRow>
          <SettingsRow label="Cache Hit Ratio Target (%)" htmlFor="settings-cache-target" tooltipKey="app_settings_cache_target">
            <input id="settings-cache-target" type="number" required min={10} max={95} className={settingsControlClass}
              value={draft.cache_hit_target_pct} onChange={(event) => update("cache_hit_target_pct", Number(event.target.value))} />
          </SettingsRow>
          <SettingsRow label="Default Monthly Seat Cost (USD)" htmlFor="settings-seat-cost" tooltipKey="app_settings_seat_cost">
            <input id="settings-seat-cost" type="number" required min={0} max={10000} step={0.01}
              className={settingsControlClass} value={draft.default_seat_cost_usd}
              onChange={(event) => update("default_seat_cost_usd", Number(event.target.value))} />
          </SettingsRow>
        </div>
      </SettingsSection>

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
            <select id="settings-display-currency" value={draft.display_currency} className={settingsControlClass}
              onChange={(event) => update("display_currency", event.target.value as AppSettings["display_currency"])}>
              <option value="auto">Automatic from timezone</option>
              <option value="AUD">AUD (Australian dollar)</option>
              <option value="USD">USD (US dollar)</option>
            </select>
          </SettingsRow>
        </div>
      </SettingsSection>

      <AppearanceSettings />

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

      {notice === "error" && <AlertBanner variant="rose"><span role="alert">Could not save settings. Check your entries and try again.</span></AlertBanner>}
      {notice === "saved" && <p role="status" className="text-xs font-medium text-emerald-700">Settings saved.</p>}
      <footer className="flex flex-wrap justify-end gap-2">
        <Button onClick={() => { setDraft({ ...DEFAULT_APP_SETTINGS }); setNotice(null); }} disabled={saving}>
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> Reset Defaults
        </Button>
        <Button variant="primary" type="submit" disabled={saving}>
          <Save className="h-3.5 w-3.5" aria-hidden="true" /> {saving ? "Saving…" : "Save Settings"}
        </Button>
      </footer>
    </form>
    <WorkspaceAccessSettings
      authUser={authUser}
      billingEnabled={billingEnabled}
      isDemo={isDemo}
      onWorkspacesChanged={onWorkspacesChanged}
    />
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

function AppearanceSettings() {
  const { t } = useTranslation();
  const [theme, setTheme] = useState(getStoredColorScheme);
  useEffect(() => subscribeColorScheme(() => setTheme(getStoredColorScheme())), []);
  return (
    <SettingsSection title={t("settings.appearance")} tooltipKey="theme_toggle"
      description={t("settings.appearanceDescription")}>
      <div className="flex flex-wrap gap-2" role="group" aria-label={t("settings.colorTheme")}>
        {([
          { value: null, label: "System", icon: Monitor },
          { value: "light", label: "Light", icon: Sun },
          { value: "dark", label: "Dark", icon: Moon },
        ] as const).map(({ value, label, icon: Icon }) => (
          <Button key={label} aria-pressed={theme === value} variant={theme === value ? "primary" : "secondary"}
            onClick={() => applyColorScheme(value)}>
            <Icon className="h-3.5 w-3.5" aria-hidden="true" /> {label}
          </Button>
        ))}
      </div>
    </SettingsSection>
  );
}
