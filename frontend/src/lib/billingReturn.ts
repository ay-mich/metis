export function parseBillingReturn(search: string): { result: "success" | "canceled"; workspaceId: string | null } | null {
  const params = new URLSearchParams(search);
  const result = params.get("billing");
  if (result !== "success" && result !== "canceled") return null;
  return { result, workspaceId: params.get("billing_workspace") };
}

export function checkoutReturnWorkspace<T extends { id: string; role: string }>(
  workspaces: T[],
  workspaceId: string | null | undefined,
): T | undefined {
  return workspaces.find((workspace) => workspace.id === workspaceId && workspace.role === "owner");
}
