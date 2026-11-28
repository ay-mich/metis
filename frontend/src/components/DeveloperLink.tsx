import { ArrowUpRight } from "lucide-react";
import { isPlainLeftClick } from "../lib/router";

export interface DeveloperNavigation {
  getUserHref: (userIdentifier: string) => string;
  onSelectUser: (userIdentifier: string) => void;
}

interface Props extends DeveloperNavigation {
  developer: { user_identifier: string; display_name: string };
}

export function DeveloperLink({ developer, getUserHref, onSelectUser }: Props) {
  const { user_identifier: identifier, display_name: name } = developer;
  return (
    <div className="min-w-0 [overflow-wrap:anywhere]">
      <a
        href={getUserHref(identifier)}
        aria-label={`View developer profile for ${name || identifier}`}
        onClick={(event) => {
          event.stopPropagation();
          if (isPlainLeftClick(event)) {
            event.preventDefault();
            onSelectUser(identifier);
          }
        }}
        className="inline-flex items-center gap-1 rounded font-semibold text-indigo-700 underline decoration-indigo-300 underline-offset-2 hover:text-indigo-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
      >
        <span className="min-w-0">{name || identifier}</span>
        <ArrowUpRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      </a>
      {name && name !== identifier && <div className="text-[11px] text-slate-500">{identifier}</div>}
    </div>
  );
}
