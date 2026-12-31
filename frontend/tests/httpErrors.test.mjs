import test from "node:test";
import assert from "node:assert/strict";
import { describeHttpErrorStatus } from "../src/lib/httpErrors.ts";

test("describeHttpErrorStatus categorizes HTTP error codes and null", () => {
  assert.deepEqual(describeHttpErrorStatus(400), {
    code: "400",
    label: "400 · Bad Request",
    category: "Bad Request",
    tone: "rose",
  });
  assert.equal(describeHttpErrorStatus(401).category, "Auth (401/403)");
  assert.equal(describeHttpErrorStatus(403).category, "Auth (401/403)");
  assert.equal(describeHttpErrorStatus(429).category, "Rate Limit");
  assert.equal(describeHttpErrorStatus(529).category, "Overloaded");
  assert.equal(describeHttpErrorStatus(500).category, "Server Error (5xx)");
  assert.equal(describeHttpErrorStatus(503).category, "Server Error (5xx)");
  assert.equal(describeHttpErrorStatus(null).code, "Unreported");
});
