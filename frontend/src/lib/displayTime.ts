export function timezoneAbbreviation(timeZone: string, date: Date): string {
  try {
    const locale = timeZone.startsWith("Australia/") ? "en-AU" : "en-US";
    const parts = new Intl.DateTimeFormat(locale, { timeZone, hour: "numeric", timeZoneName: "short" })
      .formatToParts(date);
    return parts.find((part) => part.type === "timeZoneName")?.value ?? timeZone;
  } catch {
    return timeZone;
  }
}

export function formatLocalHour(hour: number, timeFormat: "12h" | "24h"): string {
  if (timeFormat === "12h") return `${hour % 12 || 12} ${hour < 12 ? "am" : "pm"}`;
  return `${String(hour).padStart(2, "0")}:00`;
}
