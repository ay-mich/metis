import { test } from "node:test";
import assert from "node:assert/strict";
import { formatInsightMoney, formatMoney, getMoneyDisplay, setDisplayCurrency } from "../src/lib/money.ts";
import { formatLocalHour, timezoneAbbreviation } from "../src/lib/displayTime.ts";
import { DEFAULT_APP_SETTINGS, formatChartDate, setAppSettings } from "../src/lib/localization.ts";

test("Sydney uses the dated AUD quote, honors USD override, and falls back safely", () => {
  const settings = { timezone: "Australia/Sydney", display_currency: "auto" };
  const quote = { currency: "AUD", rate_per_usd: 1.5, as_of: "2026-11-27" };
  setDisplayCurrency(settings, quote);
  assert.equal(formatMoney(100), "AUD 150.00");
  assert.equal(formatInsightMoney("USD 10.00 out of USD 1,000.50"), "AUD 15.00 out of AUD 1,500.75");
  setDisplayCurrency({ ...settings, display_currency: "USD" }, quote);
  assert.equal(formatMoney(100), "USD 100.00");
  assert.equal(getMoneyDisplay().usingFallback, false);
  setDisplayCurrency(settings, null);
  assert.equal(formatMoney(100), "USD 100.00");
  assert.equal(getMoneyDisplay().usingFallback, true);
  assert.equal(getMoneyDisplay().requestedCurrency, "AUD");
});

test("multi-currency display formats EUR, GBP, CAD, NZD, SGD, and JPY and guards mismatched quotes", () => {
  const cases = [
    ["EUR", 0.85, "EUR 85.00", "EUR 8.5K"],
    ["GBP", 0.79, "GBP 79.00", "GBP 7.9k"],
    ["CAD", 1.38, "CAD 138.00", "CAD 13.8K"],
    ["NZD", 1.65, "NZD 165.00", "NZD 16.5K"],
    ["SGD", 1.34, "SGD 134.00", "SGD 13.4K"],
    ["JPY", 150, "JPY 15,000", "JPY 1.5M"],
  ];
  for (const [currency, rate, formatted, compact] of cases) {
    setDisplayCurrency(
      { timezone: "UTC", display_currency: currency },
      { currency, rate_per_usd: rate, as_of: "2026-11-27" }
    );
    assert.equal(formatMoney(100), formatted);
    // ICU versions differ on the case of the en-GB thousands suffix.
    const actual = formatMoney(10000, true);
    assert.equal(currency === "GBP" ? actual.replace(/K$/, "k") : actual, compact);
    assert.equal(getMoneyDisplay().usingFallback, false);
  }

  // Small sub-yen amounts keep fractional precision while zero stays whole
  setDisplayCurrency(
    { timezone: "UTC", display_currency: "JPY" },
    { currency: "JPY", rate_per_usd: 150, as_of: "2026-11-27" }
  );
  assert.equal(formatMoney(0.005), "JPY 0.75");
  assert.equal(formatMoney(-0), "JPY 0");
  assert.equal(formatMoney(-0, true), "JPY 0");

  // Mismatched currency quote falls back safely to USD without converting with wrong rate
  setDisplayCurrency(
    { timezone: "UTC", display_currency: "EUR" },
    { currency: "AUD", rate_per_usd: 1.5, as_of: "2026-11-27" }
  );
  assert.equal(formatMoney(100), "USD 100.00");
  assert.equal(getMoneyDisplay().usingFallback, true);
  assert.equal(getMoneyDisplay().requestedCurrency, "EUR");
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
