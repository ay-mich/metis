import { useCallback, useEffect, useState } from "react";

export function useAnalyticsData<T>(load: () => Promise<T>, revision = 0) {
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  const [result, setResult] = useState<{
    load: () => Promise<T>;
    revision: number;
    attempt: number;
    data: T | null;
    failed: boolean;
  } | null>(null);

  useEffect(() => {
    let active = true;
    load()
      .then((data) => {
        if (active) setResult({ load, revision, attempt, data, failed: false });
      })
      .catch(() => {
        if (active) setResult({ load, revision, attempt, data: null, failed: true });
      });
    return () => { active = false; };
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
