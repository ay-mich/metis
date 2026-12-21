export interface EmptyStateCopy {
  title: string;
  description: string;
}

export function resolveReportEmptyState(
  reportName: string,
  hasActiveFilters: boolean,
  emptyDescription = "Connect a coding agent in Agent Setup to start recording telemetry here."
): EmptyStateCopy {
  if (hasActiveFilters) {
    return {
      title: `No ${reportName} matches the current filters`,
      description: "Try clearing active filters or choosing a wider date range.",
    };
  }
  return {
    title: `No ${reportName} recorded yet`,
    description: emptyDescription,
  };
}
