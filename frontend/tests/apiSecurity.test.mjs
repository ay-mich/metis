import assert from "node:assert/strict";
import test from "node:test";

import { api, formatRelativeTime, onSessionExpired, setApiWorkspace, setApiWorkspaceSlug } from "../src/lib/api.ts";

test("dashboard writes send a CSRF marker and keep credentials same-origin", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ authenticated: true, role: "admin" }));
  setApiWorkspace("demo");
  t.after(() => setApiWorkspace("live"));
  await api.login("synthetic password for test");
  await api.teams();

  const write = fetch.mock.calls[0].arguments[1];
  assert.equal(write.headers.get("X-Metis-CSRF"), "1");
  assert.equal(write.headers.get("X-Metis-Workspace"), "demo");
  assert.equal(write.credentials, "same-origin");
  assert.equal(write.cache, "no-store");
  assert.equal(fetch.mock.calls[1].arguments[1].headers.get("X-Metis-CSRF"), null);
});

test("an old unauthorized response cannot clear a newly established session", async (t) => {
  let finishOldRequest;
  const oldResponse = new Promise((resolve) => { finishOldRequest = resolve; });
  let requests = 0;
  t.mock.method(globalThis, "fetch", (url) => {
    if (url.endsWith("/login")) return Promise.resolve(Response.json({ authenticated: true, role: "admin" }));
    if (++requests === 1) return oldResponse;
    return Promise.resolve(new Response(null, { status: 401 }));
  });
  const expired = t.mock.fn();
  t.after(onSessionExpired(expired));

  const previousRequest = api.teams();
  await api.login("synthetic password for test");
  finishOldRequest(new Response(null, { status: 401 }));
  await assert.rejects(previousRequest, { status: 401 });
  assert.equal(expired.mock.callCount(), 0);
  await assert.rejects(api.teams(), { status: 401 });
  assert.equal(expired.mock.callCount(), 1);
});

test("cancelling a report forwards its signal and ignores a concurrent unauthorized response", async (t) => {
  let finish;
  const response = new Promise((resolve) => { finish = resolve; });
  const fetch = t.mock.method(globalThis, "fetch", () => response);
  const expired = t.mock.fn();
  t.after(onSessionExpired(expired));

  const controller = new AbortController();
  const request = api.spend(30, "", undefined, undefined, undefined, controller.signal);
  assert.equal(fetch.mock.calls[0].arguments[1].signal, controller.signal);
  controller.abort();
  finish(new Response(null, { status: 401 }));
  await assert.rejects(request, { name: "AbortError" });
  assert.equal(expired.mock.callCount(), 0);
});


test("relative time handles an invalid timestamp", () => {
  assert.equal(formatRelativeTime("invalid"), "Unknown");
  assert.equal(formatRelativeTime(null), "Never");
});

test("checkout cancellation sends the displayed workspace and attempt even after navigation", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ canceled: true }));
  setApiWorkspaceSlug("other-workspace");
  t.after(() => setApiWorkspaceSlug(null));
  await api.cancelCheckout("original-workspace", "observed-attempt");
  const [url, options] = fetch.mock.calls[0].arguments;
  assert.equal(url, "/api/v1/billing/checkout?attempt=observed-attempt");
  assert.equal(options.headers.get("X-Metis-Workspace"), "original-workspace");
});

test("tool event drill-down preserves the workspace and exact breakdown filters", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ events: [], has_more: false }));
  setApiWorkspaceSlug("fixture-workspace");
  t.after(() => setApiWorkspaceSlug(null));
  const signal = new AbortController().signal;
  const filters = {
    tool_name: "mcp/server/tool", user_identifier: "developer@example.test", team: "Core,Platform",
    team_name: "Platform", agent: "codex,claude_code", agent_type: "codex",
    start_date: "2026-12-05", end_date: "2026-12-05", outcome: "failed", limit: 25, offset: 0,
  };
  await api.toolEvents(filters, signal);
  const [url, options] = fetch.mock.calls[0].arguments;
  const parsed = new URL(url, "http://example.test");
  assert.equal(parsed.pathname, "/api/v1/tool-events");
  assert.deepEqual(Object.fromEntries(parsed.searchParams), Object.fromEntries(
    Object.entries(filters).map(([key, value]) => [key, String(value)]),
  ));
  assert.equal(options.headers.get("X-Metis-Workspace"), "fixture-workspace");
  assert.equal(options.signal, signal);
});
