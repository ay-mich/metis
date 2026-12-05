const hiddenInMemory = new Map<string, boolean>();

function preferenceKey(userId: string | null, role: string | null) {
  return `metis_demo_hidden:${userId ? `user:${userId}` : `local:${role ?? "viewer"}`}`;
}

export function isDemoHidden(userId: string | null, role: string | null): boolean {
  const key = preferenceKey(userId, role);
  if (hiddenInMemory.has(key)) return hiddenInMemory.get(key) === true;
  try {
    return window.localStorage.getItem(key) === "true";
  } catch {
    return false;
  }
}

export function setDemoHidden(userId: string | null, role: string | null, hidden: boolean) {
  const key = preferenceKey(userId, role);
  try {
    if (hidden) window.localStorage.setItem(key, "true");
    else window.localStorage.removeItem(key);
    hiddenInMemory.delete(key);
  } catch {
    hiddenInMemory.set(key, hidden);
  }
}
