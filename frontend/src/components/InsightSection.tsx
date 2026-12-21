import { useCallback, type ReactNode } from "react";
import { api, type AnalyticsFilters, type DeepInsightSections } from "../lib/api";
import { useAnalyticsData } from "../lib/useAnalyticsData";
import { AnalyticsError } from "./AnalyticsError";
import { ReportSkeleton } from "./ui";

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
  if (!data) {
    return (
      <ReportSkeleton
        label={`Loading ${label}…`}
        kpiCount={section === "reliability_exporter" || section === "spend" ? 0 : 4}
        charts={section === "reliability_exporter" ? 1 : 2}
        showTable
      />
    );
  }
  return children(data);
}
