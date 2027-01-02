import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildPctDelta, buildPpDelta, windowDeltaContext } from "../src/lib/periodDelta.ts";

test("buildPctDelta formats positive, negative, zero, and zero-baseline changes", () => {
  assert.deepEqual(
    buildPctDelta(112.4, 100, { context: "vs prior 30d", polarity: "up-good", metricLabel: "API requests" }),
    {
      label: "+12.4%",
      tone: "positive",
      context: "vs prior 30d",
      ariaLabel: "API requests: +12.4% vs prior 30d",
    }
  );

  assert.deepEqual(
    buildPctDelta(80, 100, { context: "vs prior 30d", polarity: "down-good", metricLabel: "Known API spend" }),
    {
      label: "-20.0%",
      tone: "positive",
      context: "vs prior 30d",
      ariaLabel: "Known API spend: -20.0% vs prior 30d",
    }
  );

  assert.equal(
    buildPctDelta(120, 100, { context: "vs prior 30d", polarity: "down-good" }).tone,
    "negative"
  );
  assert.equal(
    buildPctDelta(120, 100, { context: "vs prior 30d", polarity: "neutral" }).tone,
    "neutral"
  );

  assert.deepEqual(
    buildPctDelta(100, 100.01, { context: "vs prior 7d", polarity: "up-good" }),
    {
      label: "0.0%",
      tone: "neutral",
      context: "vs prior 7d",
      ariaLabel: "0.0% vs prior 7d",
    }
  );

  assert.deepEqual(
    buildPctDelta(50, 0, { context: "vs prior 30d", polarity: "up-good", metricLabel: "Tool calls" }),
    {
      label: "—",
      tone: "muted",
      context: "vs prior 30d",
      ariaLabel: "Tool calls: no prior period baseline (vs prior 30d)",
    }
  );

  assert.equal(buildPctDelta(null, 10, { context: "vs prior 30d" }).label, "—");
  assert.equal(buildPctDelta(10, undefined, { context: "vs prior 30d" }).label, "—");
});

test("buildPpDelta formats percentage-point deltas and handles null baselines", () => {
  assert.deepEqual(
    buildPpDelta(72.4, 75.5, { context: "vs prior 30d", polarity: "up-good", metricLabel: "Cache hit ratio" }),
    {
      label: "-3.1 pp",
      tone: "negative",
      context: "vs prior 30d",
      ariaLabel: "Cache hit ratio: -3.1 pp vs prior 30d",
    }
  );

  assert.deepEqual(
    buildPpDelta(1.2, 2.5, { context: "vs prior 30d", polarity: "down-good", metricLabel: "API error rate" }),
    {
      label: "-1.3 pp",
      tone: "positive",
      context: "vs prior 30d",
      ariaLabel: "API error rate: -1.3 pp vs prior 30d",
    }
  );

  assert.deepEqual(
    buildPpDelta(70, null, { context: "vs prior 30d", polarity: "up-good", metricLabel: "Cache hit ratio" }),
    {
      label: "—",
      tone: "muted",
      context: "vs prior 30d",
      ariaLabel: "Cache hit ratio: no prior period baseline (vs prior 30d)",
    }
  );
});

test("windowDeltaContext formats window label and compare_previous_period tooltip exists", () => {
  assert.equal(windowDeltaContext(14), "vs prior 14d");
  const tooltipsSource = readFileSync(new URL("../src/lib/tooltips.ts", import.meta.url), "utf8");
  assert.match(tooltipsSource, /compare_previous_period:\s*\{/);
});
