import { test } from "node:test";
import assert from "node:assert/strict";
import { reportRange, reportSpanDays, reportToday } from "../src/lib/reportDates.ts";

test("the date picker reaches 1 December at 8:30 a.m. Sydney time", () => {
  const now = new Date("2026-12-01T08:30:00+11:00");
  assert.deepEqual(reportRange(7, reportToday("Australia/Sydney", now)), {
    start: "2026-11-25", end: "2026-12-01",
  });
  assert.equal(reportToday("UTC", now), "2026-11-30");
  assert.equal(reportToday("America/Los_Angeles", new Date("2026-12-01T00:05:00Z")), "2026-11-30");
});

test("calendar ranges include both dates and ignore daylight-saving transitions", () => {
  assert.equal(reportSpanDays("2026-10-03", "2026-10-05"), 3);
  assert.equal(reportSpanDays("2026-04-05", "2026-04-05"), 1);
  assert.equal(reportSpanDays("2026-02-29", "2026-03-01"), null);
  assert.equal(reportSpanDays("2026-03-01", "2026-02-28"), null);
  assert.equal(reportSpanDays("2025-01-01", "2026-01-01"), 366);
});


test("invalid report dates and day counts don't throw", () => {
  assert.deepEqual(reportRange(7, "2026-02-30"), { start: "", end: "" });
  assert.deepEqual(reportRange(Infinity, "2026-12-01"), { start: "2026-12-01", end: "2026-12-01" });
});
