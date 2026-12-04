const DAY_MS = 86_400_000;

function parseUtcDay(value: string): number {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return NaN;
  const time = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value ? time : NaN;
}

export function reportSpanDays(start: string, end: string): number | null {
  const days = (parseUtcDay(end) - parseUtcDay(start)) / DAY_MS + 1;
  return Number.isFinite(days) && days >= 1 ? days : null;
}

export function reportToday(timeZone: string, now = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" })
      .formatToParts(now);
    const value = (type: string) => parts.find((part) => part.type === type)?.value;
    return `${value("year")}-${value("month")}-${value("day")}`;
  } catch {
    return now.toISOString().slice(0, 10);
  }
}

export function reportRange(days: number, end: string) {
  const endTime = parseUtcDay(end);
  if (!Number.isFinite(endTime)) return { start: "", end: "" };
  const validDays = Number.isInteger(days) && days >= 1 && days <= 365 ? days : 1;
  const start = new Date(endTime - (validDays - 1) * DAY_MS).toISOString().slice(0, 10);
  return { start, end };
}
