import { test } from "node:test";
import assert from "node:assert/strict";
import { buildShareUrl, parseRouteFromLocation } from "../src/lib/router.ts";
import {
  clearAllHeaderFilters,
  getActiveFilterChips,
  removeFilterChip,
} from "../src/lib/headerFilters.ts";
import { getTooltip } from "../src/lib/tooltips.ts";

test("buildShareUrl produces canonical absolute URL preserving workspace and active filters", () => {
  const route = parseRouteFromLocation(
    "/spend",
    "?workspace=demo&agent=claude_code,codex&team=Platform&start=2026-12-01&end=2026-12-10"
  );
  assert.equal(
    buildShareUrl("https://metis.example.com/", route),
    "https://metis.example.com/spend?workspace=demo&agent=claude_code%2Ccodex&team=Platform&start=2026-12-01&end=2026-12-10"
  );

  const drilldown = parseRouteFromLocation(
    "/users/dev001%40acme.dev",
    "?from=spend&agent=gemini_cli&days=14"
  );
  assert.equal(
    buildShareUrl("https://metis.example.com", drilldown),
    "https://metis.example.com/users/dev001%40acme.dev?workspace=live&from=spend&agent=gemini_cli&days=14"
  );
});

test("shared links override saved demo mode and isolate named workspaces", () => {
  const live = parseRouteFromLocation("/seats", "?team=Core");
  const url = new URL(buildShareUrl("https://metis.example.com", live, "workspace-b"));
  assert.equal(url.searchParams.get("workspace_id"), "workspace-b");
  const longLink = new URL(buildShareUrl("https://metis.example.com", {
    ...live, teams: ["team".repeat(160)],
  }, "workspace-b"));
  const redirect = new URL((longLink.pathname + longLink.search).slice(0, 512), longLink.origin);
  assert.equal(redirect.searchParams.get("workspace_id"), "workspace-b");
  assert.deepEqual(parseRouteFromLocation(url.pathname, url.search, "demo"), live);
  const demo = buildShareUrl("https://metis.example.com", { ...live, workspace: "demo" }, "workspace-b");
  assert.equal(new URL(demo).searchParams.has("workspace_id"), false);
});

test("getActiveFilterChips builds dismissible chips for providers, teams, and custom date range", () => {
  const route = parseRouteFromLocation(
    "/seats",
    "?agent=claude_code,unknown_agent&team=Core,Platform&start=2026-12-01&end=2026-12-07"
  );
  const chips = getActiveFilterChips(route, {
    includeProviders: true,
    includeTeams: true,
    includeDateRange: true,
    dateRangeLabel: "2026-12-01 – 2026-12-07",
  });

  assert.deepEqual(chips, [
    {
      id: "agent:claude_code",
      kind: "agent",
      value: "claude_code",
      label: "Provider: Claude Code",
      ariaLabel: "Remove provider filter: Claude Code",
    },
    {
      id: "agent:unknown_agent",
      kind: "agent",
      value: "unknown_agent",
      label: "Provider: unknown_agent",
      ariaLabel: "Remove provider filter: unknown_agent",
    },
    {
      id: "team:Core",
      kind: "team",
      value: "Core",
      label: "Team: Core",
      ariaLabel: "Remove team filter: Core",
    },
    {
      id: "team:Platform",
      kind: "team",
      value: "Platform",
      label: "Team: Platform",
      ariaLabel: "Remove team filter: Platform",
    },
    {
      id: "date:2026-12-01:2026-12-07",
      kind: "dateRange",
      label: "Date: 2026-12-01 – 2026-12-07",
      ariaLabel: "Remove custom date range filter: 2026-12-01 – 2026-12-07",
    },
  ]);

  // Relative preset without custom start/end produces no date chip
  const presetRoute = parseRouteFromLocation("/seats", "?days=7");
  assert.deepEqual(
    getActiveFilterChips(presetRoute, {
      includeProviders: true,
      includeTeams: true,
      includeDateRange: true,
    }),
    []
  );
});

test("removeFilterChip and clearAllHeaderFilters produce minimal route patches", () => {
  const route = parseRouteFromLocation(
    "/spend",
    "?agent=claude_code,codex&team=Core,Platform&start=2026-12-01&end=2026-12-07"
  );
  const chips = getActiveFilterChips(route, {
    includeProviders: true,
    includeTeams: true,
    includeDateRange: true,
  });

  assert.deepEqual(removeFilterChip(route, chips[0], 30), { agents: ["codex"] });
  assert.deepEqual(removeFilterChip(route, chips[2], 30), { teams: ["Platform"] });
  assert.deepEqual(removeFilterChip(route, chips[4], 14), {
    days: 14,
    startDate: "",
    endDate: "",
    hasExplicitDateRange: false,
  });

  assert.deepEqual(clearAllHeaderFilters(30), {
    agents: [],
    teams: [],
    days: 30,
    startDate: "",
    endDate: "",
    hasExplicitDateRange: false,
  });
});

test("header copy link and active filter chips have tooltip entries", () => {
  assert.ok(getTooltip("copy_link").title && getTooltip("copy_link").text);
  assert.ok(getTooltip("active_filter_chips").title && getTooltip("active_filter_chips").text);
});
