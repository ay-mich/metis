import { test } from "node:test";
import assert from "node:assert/strict";
import { formatInsightMoney, formatMoney, getMoneyDisplay, setDisplayCurrency } from "../src/lib/money.ts";
import { formatLocalHour, timezoneAbbreviation } from "../src/lib/displayTime.ts";
import { DEFAULT_APP_SETTINGS, formatChartDate, setAppSettings } from "../src/lib/localization.ts";

test("Sydney uses the dated AUD quote, honors USD override, and falls back safely", () => {
  const settings = { timezone: "Australia/Sydney", display_currency: "auto" };
  const quote = { aud_per_usd: 1.5, as_of: "2026-11-27" };
  setDisplayCurrency(settings, quote);
  assert.equal(formatMoney(100), "AUD 150.00");
  assert.equal(formatInsightMoney("USD 10.00 out of USD 1,000.50"), "AUD 15.00 out of AUD 1,500.75");
  setDisplayCurrency({ ...settings, display_currency: "USD" }, quote);
  assert.equal(formatMoney(100), "USD 100.00");
  setDisplayCurrency(settings, null);
  assert.equal(formatMoney(100), "USD 100.00");
  assert.equal(getMoneyDisplay().usingFallback, true);
});

test("formatMoney guards NaN, Infinity, and normalizes -0", () => {
  setDisplayCurrency({ timezone: "UTC", display_currency: "USD" }, null);
  assert.equal(formatMoney(Number.NaN), "—");
  assert.equal(formatMoney(Number.POSITIVE_INFINITY), "—");
  assert.equal(formatMoney(Number.NEGATIVE_INFINITY), "—");
  assert.equal(formatMoney(-0), "USD 0.00");
  assert.equal(formatMoney(-0, true), "USD 0");
});

test("formatChartDate handles empty, YYYY-MM, monthOnly, invalid strings, and negative-offset timezones", () => {
  setAppSettings({ ...DEFAULT_APP_SETTINGS, timezone: "America/New_York", date_format: "iso" }, null);
  assert.equal(formatChartDate(""), "");
  assert.equal(formatChartDate(undefined), "");
  assert.equal(formatChartDate(null), "");
  assert.equal(formatChartDate("2026-11"), "2026-11-01");
  assert.equal(formatChartDate("2026-11", { monthOnly: true }), "Nov 2026");
  assert.equal(formatChartDate("2026-11-28", { monthOnly: true }), "Nov 2026");
  assert.equal(formatChartDate("not-a-date"), "not-a-date");
  assert.equal(formatChartDate("not-a-date", { monthOnly: true }), "not-a-date");
  assert.equal(formatChartDate("2026-13", { monthOnly: true }), "2026-13");
  assert.equal(formatChartDate("2026-02-31", { monthOnly: true }), "2026-02-31");
  setAppSettings(DEFAULT_APP_SETTINGS, null);
});

test("Sydney abbreviations follow the event date and midnight formats correctly", () => {
  assert.equal(timezoneAbbreviation("Australia/Sydney", new Date("2026-07-01T00:00:00Z")), "AEST");
  assert.equal(timezoneAbbreviation("Australia/Sydney", new Date("2026-12-01T00:00:00Z")), "AEDT");
  assert.equal(formatLocalHour(0, "24h"), "00:00");
  assert.equal(formatLocalHour(0, "12h"), "12 am");
  assert.equal(formatLocalHour(12, "12h"), "12 pm");
});
