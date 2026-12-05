import { test } from "node:test";
import assert from "node:assert/strict";
import { isDemoHidden, setDemoHidden } from "../src/lib/demoVisibility.ts";
import { insightDoneKey, readReviewedInsights, updateReviewedInsights } from "../src/lib/insightReview.ts";

function useMemoryStorage() {
  const browser = new Map();
  globalThis.window = {
    localStorage: {
      getItem: (key) => browser.get(key) ?? null,
      removeItem: (key) => browser.delete(key),
      setItem: (key, value) => browser.set(key, value),
    },
  };
  return window.localStorage;
}

test("removing Demo applies to one existing profile or local login and can be undone", () => {
  useMemoryStorage();
  setDemoHidden("owner-one", "admin", true);
  assert.equal(isDemoHidden("owner-one", "viewer"), true);
  assert.equal(isDemoHidden("member-two", "admin"), false);
  assert.equal(isDemoHidden(null, "admin"), false);
  setDemoHidden(null, "viewer", true);
  assert.equal(isDemoHidden(null, "admin"), false);
  assert.equal(isDemoHidden(null, "viewer"), true);
  setDemoHidden("owner-one", "admin", false);
  assert.equal(isDemoHidden("owner-one", "admin"), false);
});

test("insight review state preserves old dismissals and separates reports and workspaces", () => {
  const storage = useMemoryStorage();
  const live = { workspace: "live", slug: "engineering" };
  const demo = { workspace: "demo", slug: "engineering" };
  const other = { workspace: "live", slug: "another-team" };
  storage.setItem(insightDoneKey(live, "home"), JSON.stringify(["seat_reclamation", "wau_momentum"]));
  storage.setItem(insightDoneKey(live, "productivity"), JSON.stringify(["existing"]));
  assert.deepEqual([...readReviewedInsights(live, "seats")], ["seat_reclamation"]);
  assert.deepEqual([...readReviewedInsights(live, "adoption")], ["wau_momentum"]);
  updateReviewedInsights(live, new Map([
    ["adoption", ["session_depth"]],
    ["productivity", ["session_depth"]],
  ]), true);
  assert.equal(readReviewedInsights(live, "adoption").has("session_depth"), true);
  assert.equal(readReviewedInsights(live, "productivity").has("session_depth"), true);
  assert.equal(readReviewedInsights(demo, "adoption").size, 0);
  assert.equal(readReviewedInsights(other, "adoption").size, 0);
  updateReviewedInsights(live, new Map([["adoption", ["wau_momentum", "session_depth"]]]), false);
  assert.equal(readReviewedInsights(live, "adoption").size, 0);
  assert.deepEqual([...readReviewedInsights(live, "productivity")], ["existing", "session_depth"]);
  assert.deepEqual([...readReviewedInsights(live, "seats")], ["seat_reclamation"]);
});
