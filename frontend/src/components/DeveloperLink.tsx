import { DrilldownLink } from "./DrilldownLink";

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
    <div className="min-w-0 max-w-[220px]">
      <DrilldownLink
        href={getUserHref(identifier)}
        label={`View developer profile for ${name || identifier}`}
        onNavigate={() => onSelectUser(identifier)}
        truncate
        className="text-[11px]"
      >
        {name || identifier}
      </DrilldownLink>
      {name && name !== identifier && (
        <div className="truncate text-[11px] text-slate-500" title={identifier}>
          {identifier}
        </div>
      )}
    </div>
  );
}
