import assert from "node:assert/strict";
import test from "node:test";

import { api } from "../src/lib/api.ts";
import { getTooltip } from "../src/lib/tooltips.ts";

test("pricing catalog and wildcard tooltips are registered and informative", () => {
  const keys = [
    "pricing_model",
    "pricing_builtin_catalog",
    "pricing_catalog_provider",
    "pricing_catalog_pattern",
    "pricing_catalog_mode",
    "pricing_catalog_input",
    "pricing_catalog_output",
    "pricing_catalog_cache_read",
    "pricing_catalog_cache_write",
    "pricing_catalog_override",
    "right_sizing_alternative",
    "right_sizing_savings",
  ];
  for (const key of keys) {
    const entry = getTooltip(key);
    assert.ok(entry.title.length > 0, `${key} should have a title`);
    assert.ok(entry.text.length > 10, `${key} should have descriptive text`);
  }
  assert.match(getTooltip("pricing_model").text, /%/);
  assert.match(getTooltip("right_sizing_savings").text, /catalog/i);
});

test("model pricing API helpers encode wildcard patterns cleanly", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () =>
    Response.json({
      rules: [],
      catalog_rules: [],
      provider_subscriptions: [],
      unpriced_models: [],
      schema_observations: [],
    }),
  );

  await api.modelPricing();
  assert.equal(fetch.mock.calls[0].arguments[0], "/api/v1/pricing");

  await api.deleteModelPricing("claude_code", "claude-sonnet-4%");
  const [deleteUrl, deleteOpts] = fetch.mock.calls[1].arguments;
  assert.equal(deleteUrl, "/api/v1/pricing/claude-sonnet-4%25?agent_type=claude_code");
  assert.equal(deleteOpts.method, "DELETE");
});
