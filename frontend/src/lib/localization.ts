import { useEffect, useState } from "react";
import { timezoneAbbreviation } from "./displayTime.ts";
import { setDisplayCurrency } from "./money.ts";
import type { AppSettings, DateFormatOption, DisplayExchangeRate, TimeFormatOption } from "./api";

export const DEFAULT_APP_SETTINGS: AppSettings = {
  timezone: "UTC",
  locale: "auto",
  display_currency: "auto",
  date_format: "iso",
  time_format: "24h",
  week_starts_on: "monday",
  default_date_range_days: 30,
  default_dormant_days: 14,
  cache_hit_target_pct: 70,
  default_seat_cost_usd: 20,
};

let currentSettings: AppSettings = { ...DEFAULT_APP_SETTINGS };
const listeners = new Set<(next: AppSettings) => void>();

export function getAppSettings(): AppSettings {
  return currentSettings;
}

export function setAppSettings(next: AppSettings, rate: DisplayExchangeRate | null = null): void {
  currentSettings = { ...DEFAULT_APP_SETTINGS, ...next };
  setDisplayCurrency(currentSettings, rate);
  for (const listener of listeners) {
    listener(currentSettings);
  }
}

export function subscribeAppSettings(onChange: (next: AppSettings) => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

export function useAppSettings(): AppSettings {
  const [settings, setSettings] = useState<AppSettings>(() => getAppSettings());
  useEffect(() => {
    return subscribeAppSettings(setSettings);
  }, []);
  return settings;
}

export function getBrowserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export const POPULAR_TIMEZONES: ReadonlyArray<{ value: string; label: string }> = [
  { value: "UTC", label: "UTC — Coordinated Universal Time" },
  { value: "Australia/Sydney", label: "Australia/Sydney (AEST/AEDT)" },
  { value: "Australia/Melbourne", label: "Australia/Melbourne (AEST/AEDT)" },
  { value: "Australia/Brisbane", label: "Australia/Brisbane (AEST)" },
  { value: "Australia/Adelaide", label: "Australia/Adelaide (ACST/ACDT)" },
  { value: "Australia/Perth", label: "Australia/Perth (AWST)" },
  { value: "Pacific/Auckland", label: "Pacific/Auckland (NZST/NZDT)" },
  { value: "Asia/Tokyo", label: "Asia/Tokyo (JST)" },
  { value: "Asia/Singapore", label: "Asia/Singapore (SGT)" },
  { value: "Asia/Kolkata", label: "Asia/Kolkata (IST)" },
  { value: "Europe/London", label: "Europe/London (GMT/BST)" },
  { value: "Europe/Berlin", label: "Europe/Berlin (CET/CEST)" },
  { value: "Europe/Paris", label: "Europe/Paris (CET/CEST)" },
  { value: "America/New_York", label: "America/New_York (EST/EDT)" },
  { value: "America/Chicago", label: "America/Chicago (CST/CDT)" },
  { value: "America/Denver", label: "America/Denver (MST/MDT)" },
  { value: "America/Los_Angeles", label: "America/Los_Angeles (PST/PDT)" },
];

export function getAllIanaTimezones(): string[] {
  try {
    const intlWithSupported = Intl as typeof Intl & {
      supportedValuesOf?: (key: string) => string[];
    };
    if (typeof intlWithSupported.supportedValuesOf === "function") {
      const supported = intlWithSupported.supportedValuesOf("timeZone");
      if (supported.length > 0) {
        return supported.includes("UTC") ? supported : ["UTC", ...supported];
      }
    }
  } catch {
    // Fallback to curated list
  }
  return POPULAR_TIMEZONES.map((t) => t.value);
}

function getDateParts(
  date: Date,
  timeZone: string
): { year: string; month: string; day: string; monthShort: string } {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);

  const monthShort = new Intl.DateTimeFormat("en-US", {
    timeZone,
    month: "short",
  }).format(date);

  const map = Object.fromEntries(parts.map((p) => [p.type, p.value]));
  return {
    year: map.year ?? "1970",
    month: map.month ?? "01",
    day: map.day ?? "01",
    monthShort,
  };
}

export function formatDate(
  iso: string | Date | null | undefined,
  override?: Partial<Pick<AppSettings, "timezone" | "date_format">>
): string {
  if (!iso) return "Never";
  const d = iso instanceof Date ? iso : new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);

  const cfg = getAppSettings();
  const isCalendarDate = typeof iso === "string" && /^\d{4}-\d{2}(-\d{2})?$/.test(iso);
  const timeZone = isCalendarDate ? "UTC" : override?.timezone ?? cfg.timezone ?? "UTC";
  const dateFormat: DateFormatOption = override?.date_format ?? cfg.date_format ?? "iso";

  try {
    const { year, month, day, monthShort } = getDateParts(d, timeZone);
    if (dateFormat === "dmy") return `${day}/${month}/${year}`;
    if (dateFormat === "mdy") return `${month}/${day}/${year}`;
    if (dateFormat === "medium") return `${Number(day)} ${monthShort} ${year}`;
    return `${year}-${month}-${day}`;
  } catch {
    return d.toISOString().slice(0, 10);
  }
}

export function formatTime(
  iso: string | Date | null | undefined,
  override?: Partial<Pick<AppSettings, "timezone" | "time_format">>,
  includeSeconds = false
): string {
  if (!iso) return "—";
  const d = iso instanceof Date ? iso : new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);

  const cfg = getAppSettings();
  const timeZone = override?.timezone ?? cfg.timezone ?? "UTC";
  const timeFormat: TimeFormatOption = override?.time_format ?? cfg.time_format ?? "24h";

  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone,
      hour: "2-digit",
      minute: "2-digit",
      ...(includeSeconds ? { second: "2-digit" } : {}),
      hourCycle: timeFormat === "12h" ? "h12" : "h23",
    }).format(d);
  } catch {
    return d.toISOString().slice(11, includeSeconds ? 19 : 16);
  }
}

export function formatDateTime(
  iso: string | Date | null | undefined,
  override?: Partial<Pick<AppSettings, "timezone" | "date_format" | "time_format">>,
  includeSeconds = false
): string {
  if (!iso) return "Never";
  const d = iso instanceof Date ? iso : new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const timeZone = override?.timezone ?? getAppSettings().timezone;
  return `${formatDate(d, override)} ${formatTime(d, override, includeSeconds)} ${getTimezoneShortName(timeZone, d)}`;
}

export function getTimezoneShortName(timeZone: string, date: Date = new Date()): string {
  return timezoneAbbreviation(timeZone, date);
}

function parseChartUtcDate(raw: string | Date): { date: Date; isYearMonth: boolean } | null {
  if (raw instanceof Date) {
    return Number.isNaN(raw.getTime()) ? null : { date: raw, isYearMonth: false };
  }
  const ym = /^(\d{4})-(\d{2})$/.exec(raw);
  if (ym) {
    const year = Number(ym[1]);
    const month = Number(ym[2]);
    if (month < 1 || month > 12) return null;
    const d = new Date(Date.UTC(year, month - 1, 1));
    if (d.getUTCFullYear() !== year || d.getUTCMonth() !== month - 1) return null;
    return { date: d, isYearMonth: true };
  }
  const ymd = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  if (ymd) {
    const year = Number(ymd[1]);
    const month = Number(ymd[2]);
    const day = Number(ymd[3]);
    const d = new Date(Date.UTC(year, month - 1, day));
    if (
      d.getUTCFullYear() !== year ||
      d.getUTCMonth() !== month - 1 ||
      d.getUTCDate() !== day
    ) {
      return null;
    }
    return { date: d, isYearMonth: false };
  }
  const d = new Date(raw);
  return Number.isNaN(d.getTime()) ? null : { date: d, isYearMonth: false };
}

export function formatChartDate(v: unknown, opts?: { monthOnly?: boolean }): string {
  if (v === null || v === undefined || v === "") return "";
  const raw = v instanceof Date ? v : String(v).trim();
  if (typeof raw === "string" && raw === "") return "";

  const parsed = parseChartUtcDate(raw);
  if (!parsed) return String(v);

  if (opts?.monthOnly) {
    try {
      return new Intl.DateTimeFormat("en-US", {
        timeZone: "UTC",
        month: "short",
        year: "numeric",
      }).format(parsed.date);
    } catch {
      return String(v);
    }
  }

  if (parsed.isYearMonth) {
    return formatDate(`${raw}-01`, { timezone: "UTC" });
  }
  return formatDate(raw);
}

export function useLocalization() {
  const settings = useAppSettings();
  return {
    settings,
    formatDate: (
      iso: string | Date | null | undefined,
      override?: Partial<Pick<AppSettings, "timezone" | "date_format">>
    ) => formatDate(iso, override ? { ...settings, ...override } : settings),
    formatTime: (
      iso: string | Date | null | undefined,
      override?: Partial<Pick<AppSettings, "timezone" | "time_format">>,
      includeSeconds = false
    ) => formatTime(iso, override ? { ...settings, ...override } : settings, includeSeconds),
    formatDateTime: (
      iso: string | Date | null | undefined,
      override?: Partial<Pick<AppSettings, "timezone" | "date_format" | "time_format">>,
      includeSeconds = false
    ) => formatDateTime(iso, override ? { ...settings, ...override } : settings, includeSeconds),
    formatChartDate: (v: unknown, opts?: { monthOnly?: boolean }) => formatChartDate(v, opts),
  };
}
