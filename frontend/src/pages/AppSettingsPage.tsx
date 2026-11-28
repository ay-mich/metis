import { useEffect, useMemo, useState } from "react";
import {
  Check,
  Clock,
  Database,
  Globe,
  Monitor,
  Moon,
  RotateCcw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
} from "lucide-react";
import { AlertBanner, InfoTooltip } from "../components/ui";
import {
  api,
  type AppSettings,
  type AppSettingsResponse,
  type DateFormatOption,
  type TimeFormatOption,
  type WeekStartOption,
} from "../lib/api";
import {
  DEFAULT_APP_SETTINGS,
  POPULAR_TIMEZONES,
  formatDateTime,
  getAllIanaTimezones,
  getBrowserTimezone,
  getTimezoneShortName,
  setAppSettings,
} from "../lib/localization";
import {
  applyColorScheme,
  getStoredColorScheme,
  subscribeColorScheme,
  type ColorSchemeOverride,
} from "../lib/theme";

interface Props {
  onSettingsSaved?: (res: AppSettingsResponse) => void;
}

export function AppSettingsPage({ onSettingsSaved }: Props) {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [orgName, setOrgName] = useState("Default Organization");
  const [storageTz, setStorageTz] = useState("UTC");
  const [draft, setDraft] = useState<AppSettings>({ ...DEFAULT_APP_SETTINGS });
  const [tzSearch, setTzSearch] = useState("");
  const [now, setNow] = useState(() => new Date());
  const [themePref, setThemePref] = useState<ColorSchemeOverride>(() => getStoredColorScheme());

  const allTimezones = useMemo(() => getAllIanaTimezones(), []);
  const popularSet = useMemo(() => new Set(POPULAR_TIMEZONES.map((t) => t.value)), []);

  const filteredTimezones = useMemo(() => {
    const q = tzSearch.trim().toLowerCase();
    if (!q) return allTimezones;
    return allTimezones.filter((tz) => tz.toLowerCase().includes(q));
  }, [allTimezones, tzSearch]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    return subscribeColorScheme(() => {
      setThemePref(getStoredColorScheme());
    });
  }, []);

  useEffect(() => {
    setLoading(true);
    setError(null);
    api
      .getSettings()
      .then((res) => {
        setOrgName(res.org_name);
        setStorageTz(res.storage_timezone || "UTC");
        setDraft(res.settings);
        setAppSettings(res.settings);
      })
      .catch((err) => setError((err as Error).message))
      .finally(() => setLoading(false));
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSavedNotice(false);
    setError(null);
    try {
      const res = await api.updateSettings({
        org_name: orgName.trim() || undefined,
        timezone: draft.timezone,
        date_format: draft.date_format,
        time_format: draft.time_format,
        week_starts_on: draft.week_starts_on,
        default_date_range_days: draft.default_date_range_days,
        default_dormant_days: draft.default_dormant_days,
        cache_hit_target_pct: draft.cache_hit_target_pct,
        default_seat_cost_usd: draft.default_seat_cost_usd,
      });
      setOrgName(res.org_name);
      setDraft(res.settings);
      setAppSettings(res.settings);
      onSettingsSaved?.(res);
      setSavedNotice(true);
      window.setTimeout(() => setSavedNotice(false), 2500);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const handleDetectTimezone = () => {
    const detected = getBrowserTimezone();
    setDraft((prev) => ({ ...prev, timezone: detected }));
    setTzSearch("");
  };

  const handleResetDefaults = () => {
    setDraft({ ...DEFAULT_APP_SETTINGS });
    setTzSearch("");
  };

  const handleThemeSelect = (next: ColorSchemeOverride) => {
    applyColorScheme(next);
    setThemePref(next);
  };

  if (loading) {
    return <div className="p-8 text-sm text-slate-500">Loading application settings…</div>;
  }

  const tzShort = getTimezoneShortName(draft.timezone, now);

  return (
    <form onSubmit={handleSave} className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Application Settings</h1>
          <p className="text-sm text-slate-500">
            Configure localization, display timezone, analytics defaults, and workspace preferences.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleResetDefaults}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Reset Defaults
          </button>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
          >
            {savedNotice ? (
              <Check className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Save className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {saving ? "Saving…" : savedNotice ? "Saved" : "Save Settings"}
          </button>
        </div>
      </div>

      {error && (
        <AlertBanner variant="rose">
          Failed to save settings: {error}
        </AlertBanner>
      )}

      <AlertBanner variant="indigo" icon={<Database className="h-4 w-4" />}>
        <span className="font-semibold">UTC Storage Guarantee:</span> All telemetry timestamps in
        PostgreSQL are stored canonically in{" "}
        <span className="font-mono font-semibold">{storageTz}</span> (<code>TIMESTAMPTZ</code>).
        Changing your display timezone converts timestamps and the Activity Cadence Heatmap on read
        without mutating stored records.
      </AlertBanner>

      {/* Localization & Timezone */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-5">
        <div className="flex items-center gap-2">
          <Globe className="h-4 w-4 text-indigo-600" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-slate-900">Localization &amp; Timezone</h2>
          <InfoTooltip tooltipKey="app_settings_localization" />
        </div>

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="settings-timezone"
                className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
              >
                Display Timezone
                <InfoTooltip tooltipKey="app_settings_timezone" />
              </label>
              <button
                type="button"
                onClick={handleDetectTimezone}
                className="text-[11px] font-medium text-indigo-600 hover:text-indigo-800"
              >
                Use browser ({getBrowserTimezone()})
              </button>
            </div>
            <input
              type="search"
              value={tzSearch}
              onChange={(e) => setTzSearch(e.target.value)}
              placeholder="Filter timezones (e.g. Sydney, Melbourne, New_York)…"
              aria-label="Filter timezones"
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
            <select
              id="settings-timezone"
              value={draft.timezone}
              onChange={(e) => setDraft((prev) => ({ ...prev, timezone: e.target.value }))}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            >
              {!tzSearch.trim() && (
                <optgroup label="Common Timezones">
                  {POPULAR_TIMEZONES.map((tz) => (
                    <option key={tz.value} value={tz.value}>
                      {tz.label}
                    </option>
                  ))}
                </optgroup>
              )}
              <optgroup label={tzSearch.trim() ? "Matching Timezones" : "All IANA Timezones"}>
                {filteredTimezones
                  .filter((tz) => tzSearch.trim() !== "" || !popularSet.has(tz))
                  .map((tz) => (
                    <option key={tz} value={tz}>
                      {tz}
                    </option>
                  ))}
              </optgroup>
              {!filteredTimezones.includes(draft.timezone) && (
                <option value={draft.timezone}>{draft.timezone}</option>
              )}
            </select>
          </div>

          {/* Live UTC vs Local Clock Preview */}
          <div className="flex flex-col justify-between rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs">
            <div className="flex items-center gap-1.5 font-semibold text-slate-900">
              <Clock className="h-3.5 w-3.5 text-indigo-600" aria-hidden="true" />
              Live Preview
            </div>
            <div className="mt-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-slate-500">Stored in DB ({storageTz})</span>
                <span className="font-mono tabular-nums text-slate-700">
                  {formatDateTime(
                    now,
                    { timezone: "UTC", date_format: "iso", time_format: "24h" },
                    true
                  )}{" "}
                  UTC
                </span>
              </div>
              <div className="flex items-center justify-between gap-2 border-t border-slate-200 pt-2">
                <span className="text-slate-500">Displayed ({draft.timezone})</span>
                <span className="font-mono font-semibold tabular-nums text-indigo-600">
                  {formatDateTime(now, draft, true)} {tzShort}
                </span>
              </div>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label
              htmlFor="settings-date-format"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Date Format
              <InfoTooltip tooltipKey="app_settings_date_format" />
            </label>
            <select
              id="settings-date-format"
              value={draft.date_format}
              onChange={(e) =>
                setDraft((prev) => ({ ...prev, date_format: e.target.value as DateFormatOption }))
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            >
              <option value="iso">ISO (YYYY-MM-DD)</option>
              <option value="dmy">Day/Month/Year (DD/MM/YYYY)</option>
              <option value="mdy">Month/Day/Year (MM/DD/YYYY)</option>
              <option value="medium">Medium (28 Nov 2026)</option>
            </select>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-time-format"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Time Format
              <InfoTooltip tooltipKey="app_settings_time_format" />
            </label>
            <select
              id="settings-time-format"
              value={draft.time_format}
              onChange={(e) =>
                setDraft((prev) => ({ ...prev, time_format: e.target.value as TimeFormatOption }))
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            >
              <option value="24h">24-hour (14:30)</option>
              <option value="12h">12-hour (2:30 PM)</option>
            </select>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-week-start"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Week Starts On
              <InfoTooltip tooltipKey="app_settings_week_start" />
            </label>
            <select
              id="settings-week-start"
              value={draft.week_starts_on}
              onChange={(e) =>
                setDraft((prev) => ({
                  ...prev,
                  week_starts_on: e.target.value as WeekStartOption,
                }))
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            >
              <option value="monday">Monday</option>
              <option value="sunday">Sunday</option>
            </select>
          </div>
        </div>
      </section>

      {/* Workspace & Analytics Defaults */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-5">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-indigo-600" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-slate-900">Workspace &amp; Analytics Defaults</h2>
          <InfoTooltip tooltipKey="app_settings_defaults" />
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="space-y-1.5">
            <label
              htmlFor="settings-org-name"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Organization Name
              <InfoTooltip tooltipKey="app_settings_org_name" />
            </label>
            <input
              id="settings-org-name"
              type="text"
              value={orgName}
              onChange={(e) => setOrgName(e.target.value)}
              maxLength={120}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-default-range"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Default Date Range
              <InfoTooltip tooltipKey="app_settings_default_range" />
            </label>
            <select
              id="settings-default-range"
              value={draft.default_date_range_days}
              onChange={(e) =>
                setDraft((prev) => ({
                  ...prev,
                  default_date_range_days: Number(e.target.value) as 7 | 14 | 30 | 90,
                }))
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
            >
              <option value={7}>Last 7 days</option>
              <option value={14}>Last 14 days</option>
              <option value={30}>Last 30 days</option>
              <option value={90}>Last 90 days</option>
            </select>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-dormant-days"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Seat Dormancy Threshold (days)
              <InfoTooltip tooltipKey="app_settings_dormant_days" />
            </label>
            <input
              id="settings-dormant-days"
              type="number"
              min={1}
              max={365}
              value={draft.default_dormant_days}
              onChange={(e) =>
                setDraft((prev) => ({
                  ...prev,
                  default_dormant_days: Math.max(1, Math.min(365, Number(e.target.value) || 14)),
                }))
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs tabular-nums text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-cache-target"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Cache Hit Ratio Target (%)
              <InfoTooltip tooltipKey="app_settings_cache_target" />
            </label>
            <input
              id="settings-cache-target"
              type="number"
              min={10}
              max={95}
              value={draft.cache_hit_target_pct}
              onChange={(e) =>
                setDraft((prev) => ({
                  ...prev,
                  cache_hit_target_pct: Math.max(10, Math.min(95, Number(e.target.value) || 70)),
                }))
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs tabular-nums text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-seat-cost"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-700"
            >
              Default Monthly Seat Cost (USD)
              <InfoTooltip tooltipKey="app_settings_seat_cost" />
            </label>
            <input
              id="settings-seat-cost"
              type="number"
              min={0}
              max={10000}
              step="0.50"
              value={draft.default_seat_cost_usd}
              onChange={(e) =>
                setDraft((prev) => ({
                  ...prev,
                  default_seat_cost_usd: Math.max(0, Number(e.target.value) || 0),
                }))
              }
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs tabular-nums text-slate-900 focus:border-indigo-500 focus:outline-none"
            />
          </div>
        </div>
      </section>

      {/* Appearance & Privacy Status */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
          <div className="flex items-center gap-2">
            <Sun className="h-4 w-4 text-indigo-600" aria-hidden="true" />
            <h2 className="text-sm font-semibold text-slate-900">Appearance</h2>
            <InfoTooltip tooltipKey="theme_toggle" />
          </div>
          <p className="text-xs text-slate-500">
            Choose how Metis renders in this browser. Syncs immediately with the header toggle.
          </p>
          <div className="grid grid-cols-3 gap-2" role="group" aria-label="Color theme">
            {(
              [
                { value: null, label: "System", icon: Monitor },
                { value: "light", label: "Light", icon: Sun },
                { value: "dark", label: "Dark", icon: Moon },
              ] as const
            ).map(({ value, label, icon: Icon }) => {
              const active = themePref === value;
              return (
                <button
                  key={label}
                  type="button"
                  aria-pressed={active}
                  onClick={() => handleThemeSelect(value)}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition ${
                    active
                      ? "border-indigo-600 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  {label}
                </button>
              );
            })}
          </div>
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-emerald-600" aria-hidden="true" />
            <h2 className="text-sm font-semibold text-slate-900">Storage &amp; Privacy</h2>
          </div>
          <dl className="space-y-2 text-xs">
            <div className="flex items-center justify-between border-b border-slate-100 pb-2">
              <dt className="text-slate-500">Database Timestamp Storage</dt>
              <dd className="font-mono font-medium text-slate-900">{storageTz} (TIMESTAMPTZ)</dd>
            </div>
            <div className="flex items-center justify-between border-b border-slate-100 pb-2">
              <dt className="text-slate-500">Telemetry Ingestion</dt>
              <dd className="font-medium text-slate-900">Zero-proxy OTLP/HTTP</dd>
            </div>
            <div className="flex items-center justify-between">
              <dt className="text-slate-500">Privacy Attribute Allowlist</dt>
              <dd className="font-medium text-emerald-700">Enforced server-side</dd>
            </div>
          </dl>
        </section>
      </div>
    </form>
  );
}
