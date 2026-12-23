import { test } from "node:test";
import assert from "node:assert/strict";
import { buildUrlFromRoute, parseRouteFromLocation, routeForTab } from "../src/lib/router.ts";

test("/deep-insights maps to the productivity tab", () => {
  const route = parseRouteFromLocation("/deep-insights", "");
  assert.equal(route.tab, "productivity");
  assert.equal(buildUrlFromRoute(route), "/productivity");
});

test("telemetry bookmarks and provider drilldowns open under Health with the same workspace", () => {
  for (const path of ["/setup/telemetry", "/health/telemetry"]) {
    const overview = parseRouteFromLocation(path, "?workspace=demo");
    assert.equal(overview.tab, "telemetry");
    assert.equal(buildUrlFromRoute(overview), "/health/telemetry?workspace=demo");
  }
  for (const path of ["/setup/providers/gemini_cli", "/health/telemetry/gemini_cli"]) {
    const provider = parseRouteFromLocation(path, "?workspace=demo");
    assert.equal(provider.tab, "telemetry");
    assert.equal(provider.selectedProvider, "gemini_cli");
    assert.equal(buildUrlFromRoute(provider), "/health/telemetry/gemini_cli?workspace=demo");
  }
});

test("exports preserve capture and future catalog hints in the current report scope", () => {
  const query = "?report=captures&agent=codex&team=Core&days=14";
  const route = parseRouteFromLocation("/settings/exports", query);
  assert.equal(route.exportReport, "captures");
  assert.equal(route.days, 14);
  assert.deepEqual(route.teams, ["Core"]);
  assert.deepEqual(route.agents, ["codex"]);
  assert.equal(parseRouteFromLocation("/settings/exports", "?report=future_report").exportReport, "future_report");
  assert.equal(parseRouteFromLocation("/settings/exports", "?report=developer").exportReport, undefined);
  assert.equal(parseRouteFromLocation("/settings/exports", "?report=%3Cinvalid%3E").exportReport, undefined);
});

test("top-level sidebar URLs leave the current drill-down and keep workspace and filters", () => {
  const detail = parseRouteFromLocation("/tools/exec_command", "?workspace=demo&days=14&agent=codex");
  const destination = new URL(buildUrlFromRoute({ ...detail, ...routeForTab("home") }), "http://localhost");
  assert.equal(destination.pathname, "/");
  assert.equal(destination.searchParams.get("workspace"), "demo");
  assert.equal(destination.searchParams.get("days"), "14");
  assert.equal(destination.searchParams.get("agent"), "codex");
});

test("application settings tabs deep-link and preserve existing export links", () => {
  for (const section of ["workspace", "analytics", "imports"]) {
    const path = `/settings/${section}`;
    const route = parseRouteFromLocation(path, "?workspace=demo");
    assert.equal(route.tab, "settings");
    assert.equal(route.settingsSection, section);
    assert.equal(buildUrlFromRoute(route), `${path}?workspace=demo`);
  }

  const preferences = parseRouteFromLocation("/settings", "");
  assert.equal(preferences.settingsSection, undefined);
  assert.equal(buildUrlFromRoute(preferences), "/settings");
  const exports = parseRouteFromLocation("/settings/exports", "?report=developer&developer=someone%40example.com&days=14");
  assert.equal(exports.tab, "exports");
  assert.equal(exports.settingsSection, undefined);
  assert.equal(exports.exportDeveloper, "someone@example.com");
  assert.equal(buildUrlFromRoute(exports), "/settings/exports?report=developer&developer=someone%40example.com&days=14");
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

test("tool, model and client links round-trip names and active report filters", () => {
  const search = "?workspace=demo&agent=codex&team=Core%20Platform&start=2026-11-01&end=2026-11-07";
  const links = [
    ["/adoption", `${search}&interval=day`, { selectedTool: "MCP:workspace/search" }, "/tools/MCP%3Aworkspace%2Fsearch"],
    ["/reliability", search, { selectedModel: "provider/model" }, "/models/provider%2Fmodel"],
    ["/reliability", search, { selectedClient: { agent: "codex", version: "1.0+build" } }, "/clients/codex/1.0%2Bbuild"],
  ];

  for (const [pathname, query, selection, detailPath] of links) {
    const { exportReport, exportDeveloper, ...source } = parseRouteFromLocation(pathname, query);
    const detail = { ...source, ...selection };
    const link = new URL(buildUrlFromRoute(detail), "http://localhost");
    assert.equal(link.pathname, detailPath);
    assert.deepEqual(parseRouteFromLocation(link.pathname, link.search), detail);
  }
});

test("canonical live URLs without ?workspace= parse as live when fallbackWorkspace is live", () => {
  for (const [pathname, search] of [
    ["/", ""],
    ["/seats", "?days=14"],
    ["/settings/workspace", ""],
    ["/users/alice%40example.com", "?team=Core"],
  ]) {
    const route = parseRouteFromLocation(pathname, search, "live");
    assert.equal(route.workspace, "live");
  }
});

test("All Insights is a separate overview route with workspace and report filters", () => {
  const query = "?workspace=demo&days=14&team=Platform&agent=codex";
  const route = parseRouteFromLocation("/overview/insights", query);
  assert.equal(route.tab, "all-insights");
  const output = new URL(buildUrlFromRoute(route), "http://localhost");
  assert.equal(output.pathname, "/overview/insights");
  assert.equal(output.searchParams.get("workspace"), "demo");
  assert.equal(output.searchParams.get("days"), "14");
  assert.equal(output.searchParams.get("team"), "Platform");
  assert.equal(output.searchParams.get("agent"), "codex");
  assert.equal(parseRouteFromLocation("/insights", "").tab, "productivity");
});

test("changes route parses, serializes, and clears entity_type and entity_id filters", () => {
  const parsed = parseRouteFromLocation(
    "/changes",
    "?entity_type=seat&entity_id=dev001%40acme.dev&days=14"
  );
  assert.equal(parsed.tab, "changes");
  assert.equal(parsed.changesEntityType, "seat");
  assert.equal(parsed.changesEntityId, "dev001@acme.dev");
  assert.equal(
    buildUrlFromRoute(parsed),
    "/changes?entity_type=seat&entity_id=dev001%40acme.dev&days=14"
  );

  const keyHistory = buildUrlFromRoute({
    ...parsed,
    ...routeForTab("changes"),
    changesEntityType: "ingest_key",
    changesEntityId: "mt_live_abc1",
  });
  assert.equal(keyHistory, "/changes?entity_type=ingest_key&entity_id=mt_live_abc1&days=14");

  const cleared = buildUrlFromRoute({ ...parsed, ...routeForTab("changes") });
  assert.equal(cleared, "/changes?days=14");
});
