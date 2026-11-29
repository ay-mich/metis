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
