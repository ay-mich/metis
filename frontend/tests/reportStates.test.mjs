import { test } from "node:test";
import assert from "node:assert/strict";
import { resolveReportEmptyState } from "../src/lib/reportStates.ts";
import { getTooltip } from "../src/lib/tooltips.ts";

test("resolveReportEmptyState distinguishes filtered zero-row states from unpopulated workspaces", () => {
  const filtered = resolveReportEmptyState("spend telemetry", true);
  assert.equal(filtered.title, "No spend telemetry matches the current filters");
  assert.match(filtered.description, /clearing active filters/i);

  const empty = resolveReportEmptyState("spend telemetry", false);
  assert.equal(empty.title, "No spend telemetry recorded yet");
  assert.match(empty.description, /Agent Setup/i);
});

test("empty state action controls have tooltip entries", () => {
  assert.equal(getTooltip("empty_state_clear_filters").title, "Clear active filters");
  assert.equal(getTooltip("empty_state_open_setup").title, "Open Agent Setup");
});
