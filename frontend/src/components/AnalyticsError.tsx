import { InfoTooltip } from "./InfoTooltip";
import { AlertBanner } from "./ui";

export function AnalyticsError({ children, retry }: { children: string; retry: () => void }) {
  return (
    <AlertBanner
      variant="rose"
      action={
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={retry}
            className="rounded-md border border-slate-200 bg-white px-2.5 py-1 font-medium text-slate-800 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-indigo-600"
          >
            Retry
          </button>
          <InfoTooltip tooltipKey="analytics_retry" />
        </div>
      }
    >
      <span role="alert">{children}</span>
    </AlertBanner>
  );
}
