import { test } from "node:test";
import assert from "node:assert/strict";
import { buildUrlFromRoute, parseRouteFromLocation } from "../src/lib/router.ts";

test("/deep-insights maps to the productivity tab", () => {
  const route = parseRouteFromLocation("/deep-insights", "");
  assert.equal(route.tab, "productivity");
  assert.equal(buildUrlFromRoute(route), "/productivity");
});

test("hasExplicitDateRange tracks whether days, start, or end appeared in the URL", () => {
  const implicit = parseRouteFromLocation("/seats", "");
  assert.equal(implicit.hasExplicitDateRange, false);
  assert.equal(implicit.days, 30);

  const explicitDays = parseRouteFromLocation("/seats", "?days=14");
  assert.equal(explicitDays.hasExplicitDateRange, true);
  assert.equal(explicitDays.days, 14);

  const explicitCustom = parseRouteFromLocation("/seats", "?start=2026-10-01&end=2026-10-07");
  assert.equal(explicitCustom.hasExplicitDateRange, true);
  assert.equal(explicitCustom.days, 7);

  const explicit30 = parseRouteFromLocation("/seats", "?days=30");
  assert.equal(explicit30.hasExplicitDateRange, true);
  assert.equal(explicit30.days, 30);

  const invalidDays = parseRouteFromLocation("/seats", "?days=999");
  assert.equal(invalidDays.hasExplicitDateRange, false);
  assert.equal(invalidDays.days, 30);

  const invalidCustom = parseRouteFromLocation("/seats", "?start=not-a-date&end=2026-10-07");
  assert.equal(invalidCustom.hasExplicitDateRange, false);
  assert.equal(invalidCustom.startDate, "");
  assert.equal(invalidCustom.endDate, "");

  // buildUrlFromRoute stays clean for implicit routes and preserves explicit 30d
  assert.equal(buildUrlFromRoute(implicit), "/seats");
  assert.equal(buildUrlFromRoute(explicitDays), "/seats?days=14");
  assert.equal(buildUrlFromRoute(explicit30), "/seats?days=30");
  assert.equal(buildUrlFromRoute(invalidDays), "/seats");
  assert.equal(buildUrlFromRoute({ ...implicit, days: 14 }), "/seats");
});

test("adoptionInterval parses valid intervals and serializes on adoption and export routes", () => {
  const daily = parseRouteFromLocation("/adoption", "?interval=day");
  assert.equal(daily.adoptionInterval, "day");
  assert.equal(buildUrlFromRoute(daily), "/adoption?interval=day");

  const monthlyExport = parseRouteFromLocation("/settings/exports", "?report=adoption&interval=month");
  assert.equal(monthlyExport.adoptionInterval, "month");
  assert.equal(buildUrlFromRoute(monthlyExport), "/settings/exports?report=adoption&interval=month");

  const weekly = parseRouteFromLocation("/adoption", "?interval=week");
  assert.equal(weekly.adoptionInterval, "week");
  assert.equal(buildUrlFromRoute(weekly), "/adoption");

  const invalid = parseRouteFromLocation("/adoption", "?interval=quarter");
  assert.equal(invalid.adoptionInterval, undefined);
});
