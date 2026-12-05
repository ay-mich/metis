import assert from "node:assert/strict";
import test from "node:test";
import { checkoutReturnWorkspace, parseBillingReturn } from "../src/lib/billingReturn.ts";

test("a Stripe return uses the originating workspace after verifying current ownership", () => {
  const first = { id: "a", role: "owner" };
  const lastSelected = { id: "b", role: "owner" };
  const workspaces = [lastSelected, first];
  const returned = parseBillingReturn("?billing=canceled&billing_workspace=a");
  assert.equal(returned.result, "canceled");
  assert.equal(checkoutReturnWorkspace(workspaces, returned.workspaceId), first);
  assert.equal(checkoutReturnWorkspace([lastSelected, { ...first, role: "admin" }], returned.workspaceId), undefined);
  assert.equal(checkoutReturnWorkspace([lastSelected], returned.workspaceId), undefined);
  assert.equal(checkoutReturnWorkspace(workspaces, parseBillingReturn("?billing=canceled").workspaceId), undefined);
});
