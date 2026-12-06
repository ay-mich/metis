import { useCallback } from "react";
import { AnalyticsError } from "../components/AnalyticsError";
import { InsightsPanel, PageHeading } from "../components/ui";
import { api, type AnalyticsFilters, type InsightCard } from "../lib/api";
import { INSIGHT_PAGES, type InsightTab } from "../lib/insightPages";
import { useAppSettings } from "../lib/localization";
import { mcpFindings, productivityFindings, reliabilityFindings } from "../lib/reportFindings";
import type { Tab } from "../lib/router";
import { useAnalyticsData } from "../lib/useAnalyticsData";

type SourceTab = InsightTab | "captures" | "system";
function reportLabel(tab: SourceTab): string {
  if (tab === "captures") return "Prompt Captures";
  if (tab === "system") return "System Health";
  return INSIGHT_PAGES.find(({ id }) => id === tab)!.label;
}

interface Props extends AnalyticsFilters {
  includeCaptures: boolean;
  includeSystemHealth: boolean;
  getReportHref: (tab: Tab) => string;
  onNavigate: (href: string) => void;
}

type Source = {
  tab: SourceTab;
  load: () => Promise<InsightCard[] | undefined>;
};

export function AllInsightsPage({
  days, team, agent, startDate, endDate, includeCaptures, includeSystemHealth, getReportHref, onNavigate,
}: Props) {
  const { default_dormant_days: dormantDays } = useAppSettings();
  const load = useCallback(async (signal: AbortSignal) => {
    const filters = { days, team, agent, startDate, endDate };
    const sources: Source[] = [
      { tab: "adoption", load: async () => (await api.adoption(days, team, agent, startDate, endDate, "week", signal)).insights?.highlights },
      { tab: "seats", load: async () => (await api.seats(days, dormantDays, team, agent, startDate, endDate, signal)).insights?.highlights },
      { tab: "spend", load: async () => (await api.spend(days, team, agent, startDate, endDate, signal)).insights?.highlights },
      { tab: "cache", load: async () => (await api.cache(days, team, agent, startDate, endDate, signal)).insights?.highlights },
      { tab: "productivity", load: async () => productivityFindings(await api.deepInsights("productivity", filters, signal)) },
      { tab: "reliability", load: async () => reliabilityFindings(await api.deepInsights("reliability_overview", filters, signal)) },
      { tab: "mcp", load: async () => mcpFindings(await api.deepInsights("mcp", filters, signal)) },
    ];
    if (includeCaptures) {
      sources.push({ tab: "captures", load: async () => (await api.contentCaptures({
        days, provider: agent, team, start_date: startDate, end_date: endDate, limit: 0,
      }, signal)).insights.highlights });
    }
    if (includeSystemHealth) {
      sources.push({ tab: "system", load: async () => (await api.systemHealth(days, startDate, endDate, signal)).insights.highlights });
    }

    // Leave capacity for the rest of the dashboard while these reports are running.
    const results: { tab: SourceTab; highlights: InsightCard[] | null }[] = [];
    for (let index = 0; index < sources.length; index += 3) {
      signal.throwIfAborted();
      const batch = await Promise.all(sources.slice(index, index + 3).map(async ({ tab, load }) => {
        try {
          return { tab, highlights: await load() ?? [] };
        } catch {
          return { tab, highlights: null };
        }
      }));
      results.push(...batch);
    }
    return results;
  }, [days, team, agent, startDate, endDate, dormantDays, includeCaptures, includeSystemHealth]);

  const { data, loading, failed, retry } = useAnalyticsData(load);
  const unavailable = data?.flatMap(({ tab, highlights }) => highlights === null ? [reportLabel(tab)] : []) ?? [];
  const groups = data?.flatMap(({ tab, highlights }) => highlights?.length ? [{
    storageKey: tab === "system" ? "system_health" : tab,
    highlights,
    source: { label: reportLabel(tab), href: getReportHref(tab) },
  }] : []) ?? [];

  return (
    <div className="space-y-6" aria-busy={loading}>
      <PageHeading title="All Insights" description="Review findings across the reports you have access to." />
      {(failed || unavailable.length > 0) && (
        <AnalyticsError retry={retry}>
          {failed ? "Could not load insights." : `Could not load insights from ${unavailable.join(", ")}.`}
        </AnalyticsError>
      )}
      {loading && <p role="status" className="text-sm text-slate-500">Loading report insights…</p>}
      {data && unavailable.length < data.length && (
        <InsightsPanel
          title="Report findings"
          headline="Findings follow the selected date range and each report’s available filters."
          groups={groups}
          onSourceClick={onNavigate}
          showAllByDefault
        />
      )}
    </div>
  );
}
