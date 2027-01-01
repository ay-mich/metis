export type DeltaPolarity = "up-good" | "down-good" | "neutral";
export type KpiDeltaTone = "positive" | "negative" | "neutral" | "muted";

export interface KpiDelta {
  label: string;
  tone: KpiDeltaTone;
  context?: string;
  ariaLabel: string;
}

interface DeltaOptions {
  context: string;
  polarity?: DeltaPolarity;
  metricLabel?: string;
}

function resolveTone(diff: number, polarity: DeltaPolarity): KpiDeltaTone {
  if (diff === 0 || polarity === "neutral") return "neutral";
  if (polarity === "up-good") return diff > 0 ? "positive" : "negative";
  return diff < 0 ? "positive" : "negative";
}

function unavailableDelta(context: string, metricLabel?: string): KpiDelta {
  const prefix = metricLabel ? `${metricLabel}: ` : "";
  return {
    label: "—",
    tone: "muted",
    context,
    ariaLabel: `${prefix}no prior period baseline (${context})`,
  };
}

export function buildPctDelta(
  current: number | null | undefined,
  previous: number | null | undefined,
  { context, polarity = "neutral", metricLabel }: DeltaOptions
): KpiDelta {
  if (current == null || previous == null || !Number.isFinite(current) || !Number.isFinite(previous) || previous <= 0) {
    return unavailableDelta(context, metricLabel);
  }
  const raw = ((current - previous) / previous) * 100;
  const rounded = Math.round(raw * 10) / 10;
  const pct = Object.is(rounded, -0) ? 0 : rounded;
  const sign = pct > 0 ? "+" : "";
  const label = `${sign}${pct.toFixed(1)}%`;
  const prefix = metricLabel ? `${metricLabel}: ` : "";
  return {
    label,
    tone: resolveTone(pct, polarity),
    context,
    ariaLabel: `${prefix}${label} ${context}`,
  };
}

export function buildPpDelta(
  current: number | null | undefined,
  previous: number | null | undefined,
  { context, polarity = "neutral", metricLabel }: DeltaOptions
): KpiDelta {
  if (current == null || previous == null || !Number.isFinite(current) || !Number.isFinite(previous)) {
    return unavailableDelta(context, metricLabel);
  }
  const raw = current - previous;
  const rounded = Math.round(raw * 10) / 10;
  const pp = Object.is(rounded, -0) ? 0 : rounded;
  const sign = pp > 0 ? "+" : "";
  const label = `${sign}${pp.toFixed(1)} pp`;
  const prefix = metricLabel ? `${metricLabel}: ` : "";
  return {
    label,
    tone: resolveTone(pp, polarity),
    context,
    ariaLabel: `${prefix}${label} ${context}`,
  };
}

export function windowDeltaContext(days: number): string {
  return `vs prior ${days}d`;
}
