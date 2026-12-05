import { createContext, useCallback, useContext, useEffect, useState } from "react";

export const ReportRefreshContext = createContext(0);

export function useReportRefresh() {
  return useContext(ReportRefreshContext);
}

export function useAnalyticsData<T>(load: (signal: AbortSignal) => Promise<T>, revision = 0) {
  const refresh = useReportRefresh();
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  const [result, setResult] = useState<{
    load: (signal: AbortSignal) => Promise<T>;
    revision: number;
    refresh: number;
    attempt: number;
    data: T | null;
    failed: boolean;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResult({ load, revision, refresh, attempt, data, failed: false });
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ load, revision, refresh, attempt, data: null, failed: true });
      });
    return () => controller.abort();
  }, [load, revision, refresh, attempt]);

  const sameQuery = result !== null && result.load === load;
  const isCurrent = sameQuery && result.revision === revision && result.refresh === refresh && result.attempt === attempt;
  return {
    data: sameQuery ? result.data : null,
    failed: isCurrent && result.failed,
    loading: !isCurrent,
    refreshing: sameQuery && !isCurrent,
    retry,
  };
}
