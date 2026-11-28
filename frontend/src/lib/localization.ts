import { useEffect, useState } from "react";
import type { AppSettings, DateFormatOption, TimeFormatOption } from "./api";

export const DEFAULT_APP_SETTINGS: AppSettings = {
  timezone: "UTC",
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

export function setAppSettings(next: AppSettings): void {
  currentSettings = { ...DEFAULT_APP_SETTINGS, ...next };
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
  const timeZone = override?.timezone ?? cfg.timezone ?? "UTC";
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
      hour12: timeFormat === "12h",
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
  return `${formatDate(d, override)} ${formatTime(d, override, includeSeconds)}`;
}

export function getTimezoneShortName(timeZone: string, date: Date = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone,
      timeZoneName: "short",
    }).formatToParts(date);
    return parts.find((p) => p.type === "timeZoneName")?.value ?? timeZone;
  } catch {
    return timeZone;
  }
}
