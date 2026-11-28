import { useState } from "react";

interface DeveloperRow {
  user_identifier: string;
  display_name: string;
}

const EMPTY = new Set<string>();

export function useBulkDeveloperSelection(scope: string, reload: () => void, onTeamsChanged: () => void) {
  const [state, setState] = useState({ scope, selected: EMPTY, notice: "" });
  const current = state.scope === scope ? state : { selected: EMPTY, notice: "" };

  return {
    selection: {
      selected: current.selected,
      getLabel: (row: DeveloperRow) => row.display_name || row.user_identifier,
      isSelectable: (row: DeveloperRow) => row.user_identifier !== "unknown",
      onChange: (selected: Set<string>) => setState({ scope, selected, notice: "" }),
    },
    notice: current.notice,
    clear: () => setState({ scope, selected: EMPTY, notice: "" }),
    saved: (count: number) => {
      setState({
        scope, selected: EMPTY,
        notice: count ? `Updated ${count} developer ${count === 1 ? "seat" : "seats"}.` : "Selected seats already match.",
      });
      if (count) {
        reload();
        onTeamsChanged();
      }
    },
  };
}
