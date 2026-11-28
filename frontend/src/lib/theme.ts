export type ColorSchemeOverride = "light" | "dark" | null;
export type ResolvedColorScheme = "light" | "dark";

const STORAGE_KEY = "color-scheme";
const listeners = new Set<(resolved: ResolvedColorScheme) => void>();

function notifyListeners(): void {
  const resolved = getResolvedColorScheme();
  for (const listener of listeners) {
    listener(resolved);
  }
}

function getMeta(): HTMLMetaElement | null {
  if (typeof document === "undefined") return null;
  return document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
}

export function getSystemColorScheme(): ResolvedColorScheme {
  if (typeof window === "undefined" || !window.matchMedia) return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function getStoredColorScheme(): ColorSchemeOverride {
  try {
    const val = window.localStorage.getItem(STORAGE_KEY);
    return val === "light" || val === "dark" ? val : null;
  } catch {
    return null;
  }
}

export function getResolvedColorScheme(): ResolvedColorScheme {
  return getStoredColorScheme() ?? getSystemColorScheme();
}

export function applyColorScheme(override: ColorSchemeOverride): void {
  const meta = getMeta();
  if (meta) {
    meta.content = override ?? "light dark";
  }
  try {
    if (override === null) {
      window.localStorage.removeItem(STORAGE_KEY);
    } else {
      window.localStorage.setItem(STORAGE_KEY, override);
    }
  } catch {
    // Theme still applies to <meta> even if localStorage is blocked
  }
  notifyListeners();
}

/**
 * Two-state toggle following modern web guidance:
 * - Target = opposite of currently rendered scheme.
 * - If target differs from system preference, store it literally.
 * - If target matches system preference, remove stored override so it follows system again.
 */
export function toggleColorScheme(): ResolvedColorScheme {
  const current = getResolvedColorScheme();
  const target: ResolvedColorScheme = current === "dark" ? "light" : "dark";
  const system = getSystemColorScheme();
  const nextOverride: ColorSchemeOverride = target === system ? null : target;
  applyColorScheme(nextOverride);
  return target;
}

export function subscribeColorScheme(onChange: (resolved: ResolvedColorScheme) => void): () => void {
  listeners.add(onChange);
  const handleSystem = () => {
    onChange(getResolvedColorScheme());
  };
  const handleStorage = (e: StorageEvent) => {
    if (e.key === STORAGE_KEY || e.key === null) {
      const stored = getStoredColorScheme();
      const meta = getMeta();
      if (meta) meta.content = stored ?? "light dark";
      onChange(getResolvedColorScheme());
    }
  };
  const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
  mq?.addEventListener("change", handleSystem);
  window.addEventListener("storage", handleStorage);
  return () => {
    listeners.delete(onChange);
    mq?.removeEventListener("change", handleSystem);
    window.removeEventListener("storage", handleStorage);
  };
}
