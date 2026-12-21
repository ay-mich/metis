export interface ReportSkeletonProps {
  label?: string;
  kpiCount?: number;
  charts?: number;
  showInsights?: boolean;
  showTable?: boolean;
}

export function ReportSkeleton({
  label = "Loading report…",
  kpiCount = 4,
  charts = 2,
  showInsights = false,
  showTable = true,
}: ReportSkeletonProps) {
  const kpiCols =
    kpiCount === 3
      ? "sm:grid-cols-3"
      : kpiCount >= 5
        ? "sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5"
        : "sm:grid-cols-2 lg:grid-cols-4";
  const chartCols = charts === 1 ? "grid-cols-1" : "grid-cols-1 xl:grid-cols-2";

  return (
    <div className="space-y-6" role="status" aria-live="polite" aria-busy="true">
      <span className="sr-only">{label}</span>

      {kpiCount > 0 && (
        <div className={`grid grid-cols-1 gap-4 ${kpiCols}`} aria-hidden="true">
          {Array.from({ length: kpiCount }, (_, i) => (
            <div
              key={i}
              className="animate-pulse rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
            >
              <div className="h-3 w-24 rounded bg-slate-200" />
              <div className="mt-3 h-7 w-20 rounded bg-slate-200" />
              <div className="mt-2.5 h-2.5 w-32 rounded bg-slate-100" />
            </div>
          ))}
        </div>
      )}

      {showInsights && (
        <div
          aria-hidden="true"
          className="animate-pulse rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
        >
          <div className="h-3.5 w-36 rounded bg-slate-200" />
          <div className="mt-2.5 h-3 w-2/3 rounded bg-slate-100" />
        </div>
      )}

      {charts > 0 && (
        <div className={`grid min-w-0 gap-4 ${chartCols}`} aria-hidden="true">
          {Array.from({ length: charts }, (_, i) => (
            <div
              key={i}
              className="animate-pulse rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="h-3.5 w-44 rounded bg-slate-200" />
                <div className="h-3 w-16 rounded bg-slate-100" />
              </div>
              <div className="mt-4 h-52 rounded-lg bg-slate-100" />
            </div>
          ))}
        </div>
      )}

      {showTable && (
        <div
          aria-hidden="true"
          className="animate-pulse rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
        >
          <div className="flex items-center justify-between gap-3">
            <div className="h-3.5 w-40 rounded bg-slate-200" />
            <div className="h-7 w-44 rounded-lg bg-slate-100" />
          </div>
          <div className="mt-4 space-y-2.5">
            {Array.from({ length: 4 }, (_, i) => (
              <div key={i} className="h-8 rounded bg-slate-100" />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
