import { useCallback, type ReactNode } from "react";
import { api, type AnalyticsFilters, type DeepInsightSections } from "../lib/api";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { AnalyticsError } from "./AnalyticsError";

interface Props<S extends keyof DeepInsightSections> extends AnalyticsFilters {
  section: S;
  label: string;
  children: (data: DeepInsightSections[S]) => ReactNode;
}

export function InsightSection<S extends keyof DeepInsightSections>({
  section, label, children, days, team, agent, startDate, endDate,
}: Props<S>) {
  const load = useCallback(
    (signal: AbortSignal) => api.deepInsights(section, { days, team, agent, startDate, endDate }, signal),
    [section, days, team, agent, startDate, endDate]
  );
  const { data, failed, retry } = useAnalyticsData(load);

  if (failed) return <AnalyticsError retry={retry}>{`Could not load ${label}.`}</AnalyticsError>;
  if (!data) return <p role="status" className="py-4 text-sm text-slate-500">Loading {label}…</p>;
  return children(data);
}
