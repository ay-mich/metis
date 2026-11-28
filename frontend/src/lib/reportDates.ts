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

export function utcReportRange(days: number, now = new Date()) {
  const end = now.toISOString().slice(0, 10);
  const start = new Date(parseUtcDay(end) - (days - 1) * DAY_MS).toISOString().slice(0, 10);
  return { start, end };
}
