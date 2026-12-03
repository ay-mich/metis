import { ArrowUpRight } from "lucide-react";
import { isPlainLeftClick } from "../lib/router";

interface Props {
  href: string;
  onNavigate: () => void;
  label?: string;
  children: string;
  truncate?: boolean;
  className?: string;
}

export function DrilldownLink({ href, onNavigate, label, children, truncate = false, className = "" }: Props) {
  return (
    <a
      href={href}
      aria-label={label}
      title={truncate ? children : undefined}
      onClick={(event) => {
        event.stopPropagation();
        if (isPlainLeftClick(event)) {
          event.preventDefault();
          onNavigate();
        }
      }}
      className={`inline-flex items-center gap-1 rounded font-semibold text-indigo-700 underline decoration-indigo-300 underline-offset-2 hover:text-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${
        truncate ? "max-w-full" : ""
      } ${className}`.trim()}
    >
      <span className={truncate ? "min-w-0 truncate" : "min-w-0 [overflow-wrap:anywhere]"}>{children}</span>
      <ArrowUpRight className={truncate ? "h-3 w-3 shrink-0" : "h-3.5 w-3.5 shrink-0"} aria-hidden="true" />
    </a>
  );
}
