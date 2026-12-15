import { AGENT_BY_ID, isAgentId } from "./agents.ts";
import type { RouteState } from "./router.ts";

export type ActiveFilterChip =
  | {
      id: string;
      kind: "agent";
      value: string;
      label: string;
      ariaLabel: string;
    }
  | {
      id: string;
      kind: "team";
      value: string;
      label: string;
      ariaLabel: string;
    }
  | {
      id: string;
      kind: "dateRange";
      label: string;
      ariaLabel: string;
    };

export interface ActiveFilterChipOptions {
  includeProviders: boolean;
  includeTeams: boolean;
  includeDateRange: boolean;
  dateRangeLabel?: string;
}

/**
 * Build dismissible header chip descriptors for the active provider, team, and custom date filters.
 */
export function getActiveFilterChips(
  route: Pick<RouteState, "agents" | "teams" | "startDate" | "endDate">,
  options: ActiveFilterChipOptions
): ActiveFilterChip[] {
  const chips: ActiveFilterChip[] = [];

  if (options.includeProviders) {
    for (const agentId of route.agents) {
      const providerLabel = isAgentId(agentId) ? AGENT_BY_ID[agentId].name : agentId;
      chips.push({
        id: `agent:${agentId}`,
        kind: "agent",
        value: agentId,
        label: `Provider: ${providerLabel}`,
        ariaLabel: `Remove provider filter: ${providerLabel}`,
      });
    }
  }

  if (options.includeTeams) {
    for (const team of route.teams) {
      chips.push({
        id: `team:${team}`,
        kind: "team",
        value: team,
        label: `Team: ${team}`,
        ariaLabel: `Remove team filter: ${team}`,
      });
    }
  }

  if (options.includeDateRange && route.startDate && route.endDate) {
    const rangeLabel = options.dateRangeLabel || `${route.startDate} – ${route.endDate}`;
    chips.push({
      id: `date:${route.startDate}:${route.endDate}`,
      kind: "dateRange",
      label: `Date: ${rangeLabel}`,
      ariaLabel: `Remove custom date range filter: ${rangeLabel}`,
    });
  }

  return chips;
}

/**
 * Return the RouteState patch that removes a single active filter chip.
 */
export function removeFilterChip(
  route: Pick<RouteState, "agents" | "teams">,
  chip: ActiveFilterChip,
  defaultDays: number
): Partial<RouteState> {
  if (chip.kind === "agent") {
    return { agents: route.agents.filter((item) => item !== chip.value) };
  }
  if (chip.kind === "team") {
    return { teams: route.teams.filter((item) => item !== chip.value) };
  }
  return {
    days: defaultDays,
    startDate: "",
    endDate: "",
    hasExplicitDateRange: false,
  };
}

/**
 * Return the RouteState patch that clears all active provider, team, and custom date filters.
 */
export function clearAllHeaderFilters(defaultDays: number): Partial<RouteState> {
  return {
    agents: [],
    teams: [],
    days: defaultDays,
    startDate: "",
    endDate: "",
    hasExplicitDateRange: false,
  };
}
