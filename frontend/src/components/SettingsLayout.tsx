import type { ReactNode } from "react";
import { isPlainLeftClick, type SettingsTab } from "../lib/router";
import { PageHeading } from "./ui";

interface SettingsLink {
  id: SettingsTab;
  label: string;
  href: string;
}

export function SettingsLayout({ children, links, current, onNavigate, demo = false }: {
  children: ReactNode;
  links: SettingsLink[];
  current: SettingsLink["id"];
  demo?: boolean;
  onNavigate: (section: SettingsLink["id"]) => void;
}) {
  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeading
        title={demo ? "Demo Settings" : "Application Settings"}
        description={demo ? "Manage Demo visibility and export sample reports." : "Manage workspace access, reporting, display preferences, and data."}
      />
      <nav aria-label="Application settings" className="flex flex-wrap gap-1 border-b border-slate-200">
        {links.map(({ id, label, href }) => (
          <a key={id} href={href} aria-current={current === id ? "page" : undefined}
            onClick={(event) => {
              if (isPlainLeftClick(event)) {
                event.preventDefault();
                onNavigate(id);
              }
            }}
            className={`rounded-t-md border-b-2 px-4 py-2 text-xs font-semibold focus-visible:outline-2 focus-visible:outline-indigo-600 ${current === id
              ? "border-indigo-600 text-indigo-700"
              : "border-transparent text-slate-600 hover:text-slate-900"}`}>
            {label}
          </a>
        ))}
      </nav>
      {children}
    </div>
  );
}
