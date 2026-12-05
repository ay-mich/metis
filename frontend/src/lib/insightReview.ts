import type { InsightCard, WorkspaceMode } from "./api";

export interface InsightGroup {
  storageKey: string;
  highlights: readonly InsightCard[];
  source?: { label: string; href: string };
}

interface ReviewScope {
  workspace: WorkspaceMode;
  slug: string | null;
}

export function insightDoneKey({ workspace, slug }: ReviewScope, report: string) {
  const scope = workspace === "demo" ? "demo_" : slug ? `ws_${slug}_` : "";
  return `metis_insights_done_${scope}${report}`;
}

const fallback = new Map<string, Set<string>>();
const listeners = new Set<() => void>();
const legacyHomeSeatIds = new Set(["seat_reclamation", "seat_stickiness"]);
let revision = 0;

export function getInsightReviewRevision() {
  return revision;
}

function notify() {
  revision++;
  for (const listener of listeners) listener();
}

function onStorage(event: StorageEvent) {
  if (event.key === null || event.key.startsWith("metis_insights_done_")) notify();
}

export function subscribeInsightReview(listener: () => void) {
  if (!listeners.size) window.addEventListener("storage", onStorage);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) window.removeEventListener("storage", onStorage);
  };
}

function readIds(key: string): Set<string> {
  if (fallback.has(key)) return new Set(fallback.get(key));
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(key) ?? "[]");
    if (Array.isArray(parsed)) return new Set(parsed.filter((id): id is string => typeof id === "string"));
  } catch {
    // A blocked or corrupted storage entry starts with no reviewed findings.
  }
  return new Set();
}

function writeIds(key: string, ids: Set<string>) {
  try {
    window.localStorage.setItem(key, JSON.stringify([...ids]));
    fallback.delete(key);
  } catch {
    fallback.set(key, ids);
  }
}

export function readReviewedInsights(scope: ReviewScope, report: string): Set<string> {
  const ids = readIds(insightDoneKey(scope, report));
  // Home used to track copies of Seat Utilization and Adoption findings separately.
  if (report === "seats" || report === "adoption") {
    for (const id of readIds(insightDoneKey(scope, "home"))) {
      if (legacyHomeSeatIds.has(id) === (report === "seats")) ids.add(id);
    }
  }
  return ids;
}

export function updateReviewedInsights(
  scope: ReviewScope,
  changes: ReadonlyMap<string, readonly string[]>,
  reviewed: boolean,
) {
  const homeKey = insightDoneKey(scope, "home");
  const homeIds = readIds(homeKey);
  const previousHomeSize = homeIds.size;
  for (const [report, ids] of changes) {
    const key = insightDoneKey(scope, report);
    const done = readIds(key);
    for (const id of ids) {
      if (reviewed) done.add(id);
      else {
        done.delete(id);
        if (report === (legacyHomeSeatIds.has(id) ? "seats" : "adoption")) homeIds.delete(id);
      }
    }
    writeIds(key, done);
  }
  if (homeIds.size !== previousHomeSize) writeIds(homeKey, homeIds);
  notify();
}
