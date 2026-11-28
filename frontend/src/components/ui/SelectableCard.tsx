import type { ReactNode } from "react";

export interface SelectableCardProps {
  selected: boolean;
  children: ReactNode;
  className?: string;
}

export function SelectableCard({ selected, children, className = "" }: SelectableCardProps) {
  return (
    <div
      data-selected={selected ? "true" : "false"}
      className={`metis-selectable-card flex flex-col rounded-xl border p-3.5 text-left transition ${className}`.trim()}
    >
      {children}
    </div>
  );
}
