import { useEffect, useState } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import { useTranslation } from "react-i18next";
import { InfoTooltip } from "./InfoTooltip";
import {
  applyColorScheme,
  getStoredColorScheme,
  subscribeColorScheme,
  type ColorSchemeOverride,
} from "../lib/theme";

export const COLOR_SCHEME_OPTIONS = [
  { value: null, label: "System", icon: Monitor },
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
] as const;

/**
 * Subscribe to browser color-scheme changes so sidebar and profile controls stay in sync.
 */
export function useColorSchemeOverride(): [
  ColorSchemeOverride,
  (override: ColorSchemeOverride) => void,
] {
  const [theme, setTheme] = useState<ColorSchemeOverride>(getStoredColorScheme);
  useEffect(() => subscribeColorScheme(() => setTheme(getStoredColorScheme())), []);
  return [theme, applyColorScheme];
}

/**
 * Compact System / Light / Dark switcher for the sidebar footer.
 */
export function SidebarThemeSwitcher() {
  const { t } = useTranslation();
  const [theme, setTheme] = useColorSchemeOverride();

  return (
    <div className="px-1">
      <div className="mb-1 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
        <span>{t("settings.appearance")}</span>
        <InfoTooltip tooltipKey="theme_toggle" />
      </div>
      <div
        role="group"
        aria-label={t("settings.colorTheme")}
        className="grid grid-cols-3 gap-1 rounded-lg border border-slate-800 bg-slate-950/60 p-0.5"
      >
        {COLOR_SCHEME_OPTIONS.map(({ value, label, icon: Icon }) => {
          const active = theme === value;
          return (
            <button
              key={label}
              type="button"
              aria-pressed={active}
              onClick={() => setTheme(value)}
              className={`inline-flex items-center justify-center gap-1 whitespace-nowrap rounded-md px-1.5 py-1 text-[11px] font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400 ${
                active
                  ? "bg-indigo-600 text-white shadow-xs"
                  : "text-slate-300 hover:bg-slate-800 hover:text-white"
              }`}
            >
              <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>{label}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
