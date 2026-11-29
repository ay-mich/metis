import { useId } from "react";
import { HelpCircle } from "lucide-react";
import { useTranslation } from "react-i18next";
import { localizeCopy } from "../i18n";
import { getTooltip, type TooltipKey } from "../lib/tooltips";

interface InfoTooltipProps {
  tooltipKey: TooltipKey;
  className?: string;
}

/**
 * Accessible hover + click toggletip powered by native `interestfor` and `popover="hint"`.
 *
 * - Hover / keyboard focus / long-press: opens via `interestfor`.
 * - Hard click / tap / Enter: opens via `popovertarget` with `popovertargetaction="show"`
 *   so clicking after hovering never accidentally toggles it shut.
 * - Dismiss: Escape, clicking outside (light dismiss), or moving away.
 */
export function InfoTooltip({ tooltipKey, className = "" }: InfoTooltipProps) {
  const popoverId = useId();
  const { i18n } = useTranslation();
  const entry = getTooltip(tooltipKey);
  const title = localizeCopy(entry.title, i18n.language);
  const text = localizeCopy(entry.text, i18n.language);

  return (
    <span className={`inline-flex items-center align-middle ${className}`}>
      <button
        type="button"
        aria-label={`Explain ${title}`}
        aria-expanded="false"
        onClick={(e) => e.stopPropagation()}
        {...({
          interestfor: popoverId,
          popovertarget: popoverId,
          popovertargetaction: "show",
        } as Record<string, string>)}
        className="metis-tooltip-trigger inline-flex h-4 w-4 shrink-0 cursor-help items-center justify-center rounded-full text-slate-400 transition hover:text-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
      >
        <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <div
        id={popoverId}
        role="tooltip"
        {...({ popover: "hint" } as Record<string, string>)}
        className="metis-tooltip w-64 max-w-[calc(100vw-2rem)] rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-left text-xs font-normal normal-case tracking-normal text-slate-100 shadow-lg"
      >
        <div className="font-semibold text-white">{title}</div>
        <p className="mt-0.5 leading-relaxed text-slate-300">{text}</p>
      </div>
    </span>
  );
}
