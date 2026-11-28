import { test } from "node:test";
import assert from "node:assert/strict";
import { reportSpanDays, utcReportRange } from "../src/lib/reportDates.ts";

test("the current report day follows UTC at the Sydney midnight boundary", () => {
  assert.deepEqual(utcReportRange(7, new Date("2026-11-29T00:05:00+11:00")), {
    start: "2026-11-22", end: "2026-11-28",
  });
});

test("calendar ranges include both dates and ignore daylight-saving transitions", () => {
  assert.equal(reportSpanDays("2026-10-03", "2026-10-05"), 3);
  assert.equal(reportSpanDays("2026-04-05", "2026-04-05"), 1);
  assert.equal(reportSpanDays("2026-02-29", "2026-03-01"), null);
  assert.equal(reportSpanDays("2026-03-01", "2026-02-28"), null);
  assert.equal(reportSpanDays("2025-01-01", "2026-01-01"), 366);
});
