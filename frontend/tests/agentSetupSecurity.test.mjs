import assert from "node:assert/strict";
import test from "node:test";

import { AGENT_CATALOG } from "../src/lib/agents.ts";

test("provider configuration and copyable setup material use only an ingest-key placeholder", () => {
  const origin = "https://metis.example.test";
  const generatedKey = "issued-at-runtime";
  const placeholder = "<YOUR_METIS_INGEST_KEY>";
  for (const agent of AGENT_CATALOG) {
    const snippets = agent.getSnippets(origin, generatedKey).map(({ code }) => code);
    const config = agent.getManagedConfig?.(origin, generatedKey)?.content;
    const portal = agent.getDashboardSetup?.(origin, generatedKey)?.fields.map(({ value }) => value);
    for (const text of [...snippets, ...(portal ?? []), config ?? ""]) {
      assert.ok(!text.includes(generatedKey), agent.id);
    }
    assert.ok(snippets.some((snippet) => snippet.includes(placeholder)), agent.id);
    if (config) assert.ok(config.includes(placeholder), agent.id);
    if (portal) assert.ok(portal.some((field) => field.includes(placeholder)), agent.id);
  }
});

test("managed Copilot policy and Cline snippets use the provider-specific exporter settings", () => {
  const origin = "https://metis.example.test";
  const copilot = AGENT_CATALOG.find(({ id }) => id === "github_copilot");
  const cline = AGENT_CATALOG.find(({ id }) => id === "cline");
  assert.deepEqual(JSON.parse(copilot.getManagedConfig(origin).content).telemetry, {
    enabled: true,
    endpoint: origin,
    protocol: "http/protobuf",
    headers: { Authorization: "Bearer <YOUR_METIS_INGEST_KEY>" },
    captureContent: false,
    capture: { identity: true },
  });
  for (const content of [cline.getManagedConfig(origin).content, ...cline.getSnippets(origin).map(({ code }) => code)]) {
    assert.match(content, /^export CLINE_OTEL_EXPORTER_OTLP_ENDPOINT=/m);
    assert.match(content, /^export CLINE_OTEL_EXPORTER_OTLP_HEADERS=/m);
    assert.doesNotMatch(content, /^export OTEL_EXPORTER_OTLP_/m);
  }
});
