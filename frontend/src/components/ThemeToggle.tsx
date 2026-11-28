import { useEffect, useState } from "react";
import { Moon, Sun } from "lucide-react";
import {
  getResolvedColorScheme,
  subscribeColorScheme,
  toggleColorScheme,
  type ResolvedColorScheme,
} from "../lib/theme";

/**
 * Accessible two-state color scheme toggle.
 * Defaults to the OS preference, overrides via `<meta name="color-scheme">`,
 * and automatically reverts to system-following when toggled back to match the OS.
 */
export function ThemeToggle() {
  const [resolved, setResolved] = useState<ResolvedColorScheme>(getResolvedColorScheme);

  useEffect(() => subscribeColorScheme(setResolved), []);

  const isDark = resolved === "dark";

  return (
    <button
      type="button"
      onClick={() => setResolved(toggleColorScheme())}
      aria-label={isDark ? "Switch to light theme" : "Switch to dark theme"}
      aria-pressed={isDark}
      className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-300 bg-white text-slate-600 transition hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
    >
      {isDark ? (
        <Sun className="h-4 w-4 text-amber-400" aria-hidden="true" />
      ) : (
        <Moon className="h-4 w-4" aria-hidden="true" />
      )}
    </button>
  );
}
