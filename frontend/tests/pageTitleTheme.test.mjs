import { test } from "node:test";
import assert from "node:assert/strict";
import { parseRouteFromLocation } from "../src/lib/router.ts";
import { resolvePageTitle } from "../src/lib/pageTitle.ts";
import {
  applyColorScheme,
  getResolvedColorScheme,
  getStoredColorScheme,
  subscribeColorScheme,
} from "../src/lib/theme.ts";
import { getTooltip } from "../src/lib/tooltips.ts";

test("resolvePageTitle returns product name when unauthenticated", () => {
  const route = parseRouteFromLocation("/models/claude-sonnet-4-5", "");
  assert.equal(resolvePageTitle(route, { authenticated: false }), "Metis");
});

test("resolvePageTitle handles all top-level navigation tabs including profile", () => {
  const cases = [
    ["/", "Home | Metis"],
    ["/overview/insights", "All Insights | Metis"],
    ["/changes", "Changes | Metis"],
    ["/adoption", "Adoption | Metis"],
    ["/seats", "Seat Utilization | Metis"],
    ["/spend", "Spend | Metis"],
    ["/cache", "Cache Efficiency | Metis"],
    ["/productivity", "Productivity | Metis"],
    ["/reliability", "Reliability | Metis"],
    ["/mcp", "MCP | Metis"],
    ["/captures", "Prompt Captures | Metis"],
    ["/health/telemetry", "Telemetry Coverage | Metis"],
    ["/system", "System Health | Metis"],
    ["/setup", "Agent Setup | Metis"],
    ["/keys", "API Keys | Metis"],
    ["/profile", "Profile | Metis"],
  ];

  for (const [pathname, expected] of cases) {
    const route = parseRouteFromLocation(pathname, "");
    assert.equal(resolvePageTitle(route, { authenticated: true }), expected);
  }
});

test("resolvePageTitle reflects model, tool, client version, provider, user, and API key drill-downs", () => {
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/models/claude-sonnet-4-5", ""), { authenticated: true }),
    "claude-sonnet-4-5 | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/tools/MCP%3Aworkspace%2Fsearch", ""), { authenticated: true }),
    "MCP:workspace/search | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/clients/codex/0.38.0", ""), { authenticated: true }),
    "OpenAI Codex v0.38.0 | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/clients/custom_agent/1.0.0", ""), { authenticated: true }),
    "custom_agent v1.0.0 | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/health/telemetry/claude_code", ""), { authenticated: true }),
    "Claude Code | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/users/dev001%40acme.dev", ""), { authenticated: true }),
    "dev001@acme.dev | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/users/dev001%40acme.dev", ""), {
      authenticated: true,
      selectedUserName: "Alice Chen",
    }),
    "Alice Chen | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/keys/key-123", ""), { authenticated: true }),
    "API Key | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/keys/key-123", ""), {
      authenticated: true,
      selectedKeyName: "CI Telemetry Key",
    }),
    "CI Telemetry Key | API Keys | Metis"
  );
});

test("resolvePageTitle reflects settings sections in both live and demo workspaces", () => {
  const liveCases = [
    ["/settings", "Preferences | Application Settings | Metis"],
    ["/settings/workspace", "Workspace | Application Settings | Metis"],
    ["/settings/analytics", "Costs & Reporting | Application Settings | Metis"],
    ["/settings/imports", "Data Imports | Application Settings | Metis"],
    ["/settings/exports", "Data Exports | Application Settings | Metis"],
  ];

  for (const [pathname, expected] of liveCases) {
    const route = parseRouteFromLocation(pathname, "");
    assert.equal(resolvePageTitle(route, { authenticated: true }), expected);
  }

  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/settings", "?workspace=demo"), { authenticated: true }),
    "Workspace | Demo Settings | Metis"
  );
  assert.equal(
    resolvePageTitle(parseRouteFromLocation("/settings/exports", "?workspace=demo"), { authenticated: true }),
    "Data Exports | Demo Settings | Metis"
  );
});

test("theme helpers persist overrides, update meta color-scheme, and notify subscribers", () => {
  const storage = new Map();
  const meta = { content: "light dark" };
  const windowListeners = new Map();
  const mediaListeners = new Set();
  let systemDark = false;

  globalThis.document = {
    querySelector: (selector) => (selector === 'meta[name="color-scheme"]' ? meta : null),
  };
  globalThis.window = {
    localStorage: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
    matchMedia: () => ({
      get matches() {
        return systemDark;
      },
      addEventListener: (_type, fn) => mediaListeners.add(fn),
      removeEventListener: (_type, fn) => mediaListeners.delete(fn),
    }),
    addEventListener: (type, fn) => {
      if (!windowListeners.has(type)) windowListeners.set(type, new Set());
      windowListeners.get(type).add(fn);
    },
    removeEventListener: (type, fn) => {
      windowListeners.get(type)?.delete(fn);
    },
  };

  const sidebarObserved = [];
  const profileObserved = [];
  const unsubSidebar = subscribeColorScheme((resolved) => sidebarObserved.push(resolved));
  const unsubProfile = subscribeColorScheme((resolved) => profileObserved.push(resolved));

  assert.equal(getStoredColorScheme(), null);
  assert.equal(getResolvedColorScheme(), "light");

  applyColorScheme("dark");
  assert.equal(getStoredColorScheme(), "dark");
  assert.equal(getResolvedColorScheme(), "dark");
  assert.equal(meta.content, "dark");
  assert.deepEqual(sidebarObserved, ["dark"]);
  assert.deepEqual(profileObserved, ["dark"]);

  applyColorScheme("light");
  assert.equal(getStoredColorScheme(), "light");
  assert.equal(meta.content, "light");
  assert.deepEqual(sidebarObserved, ["dark", "light"]);
  assert.deepEqual(profileObserved, ["dark", "light"]);

  systemDark = true;
  applyColorScheme(null);
  assert.equal(getStoredColorScheme(), null);
  assert.equal(getResolvedColorScheme(), "dark");
  assert.equal(meta.content, "light dark");
  assert.deepEqual(sidebarObserved, ["dark", "light", "dark"]);

  // Cross-tab storage updates sync meta and subscribers
  storage.set("color-scheme", "light");
  for (const fn of windowListeners.get("storage") ?? []) {
    fn({ key: "color-scheme" });
  }
  assert.equal(meta.content, "light");
  assert.equal(getResolvedColorScheme(), "light");
  assert.deepEqual(sidebarObserved, ["dark", "light", "dark", "light"]);

  unsubSidebar();
  unsubProfile();
  assert.equal(mediaListeners.size, 0);
  assert.equal(windowListeners.get("storage")?.size ?? 0, 0);
});

test("theme_toggle tooltip entry exists for sidebar appearance control", () => {
  const entry = getTooltip("theme_toggle");
  assert.ok(entry.title && entry.text);
});
