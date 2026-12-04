import { useCallback, useEffect, useState } from "react";

export function useAnalyticsData<T>(load: (signal: AbortSignal) => Promise<T>, revision = 0) {
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  const [result, setResult] = useState<{
    load: (signal: AbortSignal) => Promise<T>;
    revision: number;
    attempt: number;
    data: T | null;
    failed: boolean;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResult({ load, revision, attempt, data, failed: false });
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ load, revision, attempt, data: null, failed: true });
      });
    return () => controller.abort();
  }, [load, revision, attempt]);

  const sameQuery = result !== null && result.load === load;
  const isCurrent = sameQuery && result.revision === revision && result.attempt === attempt;
  return {
    data: sameQuery ? result.data : null,
    failed: isCurrent && result.failed,
    loading: !isCurrent,
    refreshing: sameQuery && !isCurrent,
    retry,
  };
}
