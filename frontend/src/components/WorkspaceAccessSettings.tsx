import { useReportRefresh } from "../lib/useAnalyticsData";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Check, Copy, CreditCard, Plus, Trash2, UserPlus, X } from "lucide-react";
import { AlertBanner, Button, InfoTooltip, SettingsSection, settingsControlClass } from "./ui";
import {
  api,
  ApiError,
  type AuthUser,
  type BillingStatusResponse,
  type WorkspaceInvitation,
  type WorkspaceMember,
  type WorkspaceSummary,
} from "../lib/api";

interface Props {
  authUser: AuthUser | null;
  billingEnabled: boolean;
  isDemo: boolean;
  activeWorkspace: WorkspaceSummary | null;
  billingBanner?: "success" | "canceled" | null;
  billingWorkspaceId?: string | null;
  onDismissBillingBanner?: () => void;
  onWorkspacesChanged?: (workspaces: WorkspaceSummary[], selectSlug?: string) => void;
  onWorkspaceDeleted?: (id: string) => void;
  onCurrentUserAccessChanged?: () => Promise<void> | void;
}

export function WorkspaceAccessSettings({
  authUser,
  billingEnabled,
  isDemo,
  activeWorkspace,
  billingBanner = null,
  billingWorkspaceId,
  onDismissBillingBanner,
  onWorkspacesChanged,
  onWorkspaceDeleted,
  onCurrentUserAccessChanged,
}: Props) {
  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [invitations, setInvitations] = useState<WorkspaceInvitation[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [membersError, setMembersError] = useState<string | null>(null);

  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"viewer" | "admin">("viewer");
  const [inviting, setInviting] = useState(false);
  const [revokingInviteId, setRevokingInviteId] = useState<string | null>(null);
  const [createdInviteUrl, setCreatedInviteUrl] = useState<string | null>(null);
  const [copiedInvite, setCopiedInvite] = useState(false);

  const [newWsName, setNewWsName] = useState("");
  const [creatingWs, setCreatingWs] = useState(false);
  const [memberNotice, setMemberNotice] = useState<string | null>(null);
  const [createWorkspaceError, setCreateWorkspaceError] = useState<string | null>(null);
  const deleteDialog = useRef<HTMLDialogElement>(null);
  const [deleteConfirmation, setDeleteConfirmation] = useState("");
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deletingWs, setDeletingWs] = useState(false);

  const [billing, setBilling] = useState<BillingStatusResponse | null>(null);
  const [billingLoading, setBillingLoading] = useState(false);
  const [billingBusy, setBillingBusy] = useState(false);
  const [billingError, setBillingError] = useState<string | null>(null);

  const reportRefresh = useReportRefresh();
  const membersRequest = useRef(0);
  const loadMembers = useCallback(async () => {
    if (!authUser || !activeWorkspace || isDemo) return;
    const request = ++membersRequest.current;
    setMembersLoading(true);
    setMembersError(null);
    try {
      const res = await api.workspaceMembers();
      if (request !== membersRequest.current) return;
      setMembers(res.members);
      setInvitations(res.invitations);
    } catch (err) {
      if (request === membersRequest.current) {
        setMembersError(err instanceof ApiError ? err.message : "Could not load workspace members.");
      }
    } finally {
      if (request === membersRequest.current) setMembersLoading(false);
    }
  }, [activeWorkspace, authUser, isDemo]);

  useEffect(() => {
    void loadMembers();
  }, [loadMembers, reportRefresh]);

  useEffect(() => {
    if (!billingEnabled || (authUser && !activeWorkspace) || isDemo) {
      setBilling(null);
      setBillingLoading(false);
      setBillingError(null);
      return;
    }
    let cancelled = false;
    setBilling(null);
    setBillingLoading(true);
    setBillingError(null);
    api
      .billingStatus(activeWorkspace?.id ?? "live")
      .then((res) => {
        if (!cancelled) setBilling(res);
      })
      .catch(() => {
        if (!cancelled) setBillingError("Could not load billing status.");
      })
      .finally(() => {
        if (!cancelled) setBillingLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeWorkspace, authUser, billingEnabled, isDemo, reportRefresh]);

  if (isDemo) return null;
  if (!authUser && !billingEnabled) return null;

  async function handleInvite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!inviteEmail.trim()) return;
    setInviting(true);
    setMembersError(null);
    setCreatedInviteUrl(null);
    try {
      const res = await api.inviteWorkspaceMember(inviteEmail.trim(), inviteRole);
      setCreatedInviteUrl(res.invite_url);
      setInviteEmail("");
      await loadMembers();
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not send invitation.");
    } finally {
      setInviting(false);
    }
  }

  async function handleRoleChange(userId: string, role: "owner" | "admin" | "viewer") {
    setMembersError(null);
    const isSelf = userId === authUser?.id;
    try {
      await api.updateWorkspaceMember(userId, role);
      if (isSelf) {
        await onCurrentUserAccessChanged?.();
        if (role !== "viewer" && !onCurrentUserAccessChanged) {
          await loadMembers();
        }
      } else {
        await loadMembers();
      }
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not update member role.");
    }
  }

  async function handleRemoveMember(userId: string, email: string) {
    setMembersError(null);
    setMemberNotice(null);
    const isSelf = userId === authUser?.id;
    try {
      await api.removeWorkspaceMember(userId);
      if (isSelf) {
        await onCurrentUserAccessChanged?.();
      } else {
        setMemberNotice(`Removed ${email} from workspace.`);
        await loadMembers();
      }
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not remove member.");
    }
  }

  async function handleRevokeInvitation(invitationId: string, email: string) {
    setRevokingInviteId(invitationId);
    setMembersError(null);
    setMemberNotice(null);
    try {
      await api.revokeWorkspaceInvitation(invitationId);
      setMemberNotice(`Revoked invitation for ${email}.`);
      await loadMembers();
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not revoke invitation.");
    } finally {
      setRevokingInviteId(null);
    }
  }

  async function handleCreateWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (newWsName.trim().length < 2) return;
    setCreatingWs(true);
    setCreateWorkspaceError(null);
    try {
      const created = await api.createWorkspace(newWsName.trim());
      setNewWsName("");
      const list = await api.workspaces();
      onWorkspacesChanged?.(list.workspaces, created.slug);
    } catch (err) {
      setCreateWorkspaceError(err instanceof ApiError ? err.message : "Could not create workspace.");
    } finally {
      setCreatingWs(false);
    }
  }

  async function handleDeleteWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeWorkspace?.can_delete || !onWorkspaceDeleted || deletingWs || deleteConfirmation.trim() !== activeWorkspace.slug) return;
    setDeletingWs(true);
    setDeleteError(null);
    try {
      await api.deleteWorkspace(activeWorkspace.id);
      deleteDialog.current?.close();
      onWorkspaceDeleted(activeWorkspace.id);
    } catch (err) {
      setDeleteError(err instanceof ApiError ? err.message : "Could not delete this workspace.");
    } finally {
      setDeletingWs(false);
    }
  }

  async function handleCopyInvite() {
    if (!createdInviteUrl) return;
    try {
      await navigator.clipboard.writeText(createdInviteUrl);
      setCopiedInvite(true);
      window.setTimeout(() => setCopiedInvite(false), 2000);
    } catch {
      // Fallback: user can copy directly from the readonly input
    }
  }

  async function handleCheckout(plan: "pro" | "team") {
    setBillingBusy(true);
    setBillingError(null);
    try {
      const res = await api.createCheckout(plan);
      window.location.assign(res.checkout_url);
    } catch (err) {
      setBillingError(err instanceof ApiError ? err.message : "Could not start Stripe Checkout.");
      setBillingBusy(false);
    }
  }

  async function handleCancelCheckout(attempt: string) {
    const workspaceId = activeWorkspace?.id ?? "live";
    setBillingBusy(true);
    setBillingError(null);
    try {
      await api.cancelCheckout(workspaceId, attempt);
      setBilling(await api.billingStatus(workspaceId));
      onDismissBillingBanner?.();
    } catch (err) {
      setBillingError(err instanceof ApiError ? err.message : "Could not cancel the pending checkout.");
    } finally {
      setBillingBusy(false);
    }
  }

  async function handlePortal() {
    setBillingBusy(true);
    setBillingError(null);
    try {
      const res = await api.createBillingPortal();
      window.location.assign(res.portal_url);
    } catch (err) {
      setBillingError(err instanceof ApiError ? err.message : "Could not open billing portal.");
      setBillingBusy(false);
    }
  }

  const checkoutAttempt = billing?.checkout_attempt;
  const createWorkspaceSection = (
    <SettingsSection title="Create a workspace" tooltipKey="workspace_create"
      description="Start a separate workspace with its own telemetry, members, and settings.">
      <div className="space-y-3">
        {createWorkspaceError && <AlertBanner variant="rose"><span role="alert">{createWorkspaceError}</span></AlertBanner>}
        <form onSubmit={handleCreateWorkspace} className="flex max-w-lg flex-wrap items-end gap-2">
          <div className="min-w-0 flex-1 basis-52">
            <label htmlFor="new-workspace-name" className="block text-xs font-medium text-slate-700">Workspace name</label>
            <input id="new-workspace-name" type="text" minLength={2} maxLength={120} placeholder="e.g. Platform Engineering"
              value={newWsName} onChange={(e) => setNewWsName(e.target.value)} className={`mt-1 ${settingsControlClass}`} />
          </div>
          <Button type="submit" disabled={creatingWs || newWsName.trim().length < 2}>
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            {creatingWs ? "Creating…" : "Create workspace"}
          </Button>
        </form>
      </div>
    </SettingsSection>
  );

  if (authUser && !activeWorkspace) return createWorkspaceSection;

  const isOwner = activeWorkspace?.role === "owner";
  const ownerCount = members.filter((member) => member.role === "owner").length;

  return (
    <div className="space-y-5">
      {authUser && activeWorkspace && (
        <SettingsSection
          title="Workspace Members & Invitations"
          tooltipKey="workspace_members"
          description={`Invite teammates to ${activeWorkspace.name} and manage their roles.`}
        >
          <div className="space-y-5">
            {membersError && (
              <AlertBanner variant="rose">
                <span role="alert">{membersError}</span>
              </AlertBanner>
            )}
            {memberNotice && (
              <p role="status" className="text-xs font-medium text-emerald-700">
                {memberNotice}
              </p>
            )}

            <form onSubmit={handleInvite} className="flex flex-wrap items-end gap-2">
              <div className="min-w-[14rem] flex-1">
                <label htmlFor="invite-member-email" className="block text-xs font-medium text-slate-700">
                  Invite by email
                </label>
                <input
                  id="invite-member-email"
                  type="email"
                  required
                  placeholder="teammate@company.com"
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  className={`mt-1 ${settingsControlClass}`}
                />
              </div>
              <div className="w-32">
                <label htmlFor="invite-member-role" className="block text-xs font-medium text-slate-700">
                  Role
                </label>
                <select
                  id="invite-member-role"
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value as "viewer" | "admin")}
                  className={`mt-1 ${settingsControlClass}`}
                >
                  <option value="viewer">Viewer</option>
                  <option value="admin">Admin</option>
                </select>
              </div>
              <Button variant="primary" type="submit" disabled={inviting}>
                <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
                {inviting ? "Inviting…" : "Create Invite"}
              </Button>
            </form>

            {createdInviteUrl && (
              <div className="rounded-lg border border-indigo-200 bg-indigo-50/60 p-3 text-xs">
                <div className="font-medium text-slate-800">
                  One-time invite link (valid for 7 days)
                </div>
                <div className="mt-1.5 flex items-center gap-2">
                  <input
                    type="text"
                    readOnly
                    value={createdInviteUrl}
                    aria-label="Workspace invitation URL"
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 font-mono text-[11px] text-slate-800"
                  />
                  <Button type="button" onClick={handleCopyInvite}>
                    {copiedInvite ? (
                      <>
                        <Check className="h-3.5 w-3.5" aria-hidden="true" /> Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" /> Copy
                      </>
                    )}
                  </Button>
                </div>
              </div>
            )}

            <div className="divide-y divide-slate-200 rounded-lg border border-slate-200">
              {membersLoading && members.length === 0 ? (
                <p className="p-3 text-xs text-slate-500">Loading workspace members…</p>
              ) : members.length === 0 ? (
                <p className="p-3 text-xs text-slate-500">No named members recorded yet.</p>
              ) : (
                members.map((member) => {
                  const disableOwnerControls = !isOwner && member.role === "owner";
                  const isSoleOwnerSelf =
                    authUser?.id === member.user_id && member.role === "owner" && ownerCount <= 1;
                  const disableRoleControls = disableOwnerControls || isSoleOwnerSelf;
                  return (
                    <div
                      key={member.user_id}
                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 text-xs"
                    >
                      <div>
                        <div className="font-medium text-slate-900">{member.display_name}</div>
                        <div className="text-slate-500">{member.email}</div>
                      </div>
                      <div className="flex items-center gap-2">
                        <select
                          aria-label={`Role for ${member.email}`}
                          value={member.role}
                          disabled={disableRoleControls}
                          title={
                            disableOwnerControls
                              ? "Only workspace owners can change owner roles"
                              : isSoleOwnerSelf
                                ? "Assign another workspace owner before changing your role"
                                : undefined
                          }
                          onChange={(e) =>
                            void handleRoleChange(
                              member.user_id,
                              e.target.value as "owner" | "admin" | "viewer"
                            )
                          }
                          className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          {isOwner ? (
                            <option value="owner">Owner</option>
                          ) : member.role === "owner" ? (
                            <option value="owner" disabled>
                              Owner
                            </option>
                          ) : null}
                          <option value="admin">Admin</option>
                          <option value="viewer">Viewer</option>
                        </select>
                        <button
                          type="button"
                          disabled={disableRoleControls}
                          title={
                            disableOwnerControls
                              ? "Only workspace owners can remove owners"
                              : isSoleOwnerSelf
                                ? "Assign another workspace owner before leaving this workspace"
                                : undefined
                          }
                          onClick={() => void handleRemoveMember(member.user_id, member.email)}
                          aria-label={`Remove ${member.email} from workspace`}
                          className="rounded p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {invitations.length > 0 && (
              <div>
                <div className="mb-1.5 flex items-center gap-1 text-xs font-medium text-slate-700">
                  <span>Pending Invitations</span>
                  <InfoTooltip tooltipKey="workspace_pending_invitations" />
                </div>
                <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 text-xs">
                  {invitations.map((inv) => (
                    <li key={inv.id} className="flex items-center justify-between gap-2 px-3 py-2">
                      <span className="text-slate-800">{inv.email}</span>
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium capitalize text-slate-600">
                          {inv.role}
                        </span>
                        <button
                          type="button"
                          disabled={revokingInviteId === inv.id}
                          onClick={() => void handleRevokeInvitation(inv.id, inv.email)}
                          aria-label={`Revoke invitation for ${inv.email}`}
                          className="rounded p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 disabled:opacity-50"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </SettingsSection>
      )}

      {authUser && createWorkspaceSection}

      {billingEnabled && (
        <SettingsSection
          title="Hosted Plan & Billing"
          tooltipKey="workspace_billing"
          description="Manage the hosted subscription and Stripe billing details for this workspace."
        >
          <div className="space-y-3 text-xs">
            {billingBanner && (!billingWorkspaceId || billingWorkspaceId === (activeWorkspace?.id ?? billing?.workspace_id)) && (
              <AlertBanner
                variant={billingBanner === "success" ? "emerald" : "amber"}
                action={
                  onDismissBillingBanner && (
                    <button
                      type="button"
                      onClick={onDismissBillingBanner}
                      aria-label="Dismiss billing notice"
                      className="rounded p-1 opacity-70 hover:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  )
                }
              >
                <span role="status">
                  {billingBanner === "success"
                    ? "Stripe checkout completed. Your workspace plan and seat limits will reflect the latest subscription status."
                    : "You returned from Stripe. You can resume the pending checkout or cancel it below."}
                </span>
              </AlertBanner>
            )}
            {billingError && (
              <AlertBanner variant="rose">
                <span role="alert">{billingError}</span>
              </AlertBanner>
            )}
            {billingLoading || !billing ? (
              !billingError && (
                <p role="status" className="text-xs text-slate-500">
                  Loading billing status…
                </p>
              )
            ) : (
              <>
                <dl className="grid gap-3 sm:grid-cols-3">
                  <div className="rounded-lg bg-slate-50 p-3">
                    <dt className="text-slate-500">Current Plan</dt>
                    <dd className="mt-0.5 text-sm font-semibold capitalize text-slate-900">
                      {billing.plan}
                    </dd>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-3">
                    <dt className="text-slate-500">Status</dt>
                    <dd className="mt-0.5 text-sm font-semibold capitalize text-slate-900">
                      {billing.status}
                    </dd>
                  </div>
                  <div className="rounded-lg bg-slate-50 p-3">
                    <dt className="flex items-center gap-1 text-slate-500">
                      <span>Seat Limit</span>
                      <InfoTooltip tooltipKey="workspace_seat_limit" />
                    </dt>
                    <dd className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900">
                      {billing.licensed_seats != null
                        ? `${billing.licensed_seats.toLocaleString()} / ${
                            billing.seat_limit != null ? billing.seat_limit.toLocaleString() : "Unlimited"
                          }`
                        : billing.seat_limit != null
                          ? billing.seat_limit.toLocaleString()
                          : "Unlimited"}
                    </dd>
                  </div>
                </dl>
                {!authUser || isOwner ? (
                  <div className="flex flex-wrap gap-2">
                    {billing.plan === "free" && (
                      <>
                        <Button
                          variant="primary"
                          disabled={billingBusy}
                          onClick={() => void handleCheckout("pro")}
                        >
                          <CreditCard className="h-3.5 w-3.5" aria-hidden="true" /> Upgrade to Pro
                        </Button>
                        <Button
                          disabled={billingBusy}
                          onClick={() => void handleCheckout("team")}
                        >
                          Upgrade to Team
                        </Button>
                      </>
                    )}
                    {checkoutAttempt && (
                      <div className="flex items-center gap-1">
                        <Button disabled={billingBusy} onClick={() => void handleCancelCheckout(checkoutAttempt)}>
                          Cancel pending checkout
                        </Button>
                        <InfoTooltip tooltipKey="workspace_cancel_checkout" />
                      </div>
                    )}
                    {billing.has_customer && (
                      <Button disabled={billingBusy} onClick={() => void handlePortal()}>
                        <CreditCard className="h-3.5 w-3.5" aria-hidden="true" /> Manage Billing in Stripe
                      </Button>
                    )}
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">Only workspace owners can manage billing.</p>
                )}
              </>
            )}
          </div>
        </SettingsSection>
      )}

      {activeWorkspace?.can_delete && onWorkspaceDeleted && (
        <SettingsSection title="Delete workspace" tooltipKey="workspace_delete"
          description="Permanently delete the current workspace and its data.">
          <Button className="border-rose-300 text-rose-700 hover:bg-rose-50" onClick={() => {
            setDeleteConfirmation("");
            setDeleteError(null);
            deleteDialog.current?.showModal();
          }}>
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" /> Delete workspace
          </Button>
          <dialog ref={deleteDialog} aria-labelledby="delete-workspace-heading" aria-describedby="delete-workspace-description"
            onCancel={(event) => { if (deletingWs) event.preventDefault(); }}
            className="m-auto w-[calc(100%-2rem)] max-w-md rounded-xl border border-slate-200 bg-white p-5 shadow-xl backdrop:bg-slate-950/60">
            <form onSubmit={handleDeleteWorkspace} className="space-y-4">
              <h2 id="delete-workspace-heading" className="text-sm font-semibold text-slate-900">Delete {activeWorkspace.name}?</h2>
              <p id="delete-workspace-description" className="text-xs text-slate-600">
                This permanently removes the workspace, its telemetry, settings, and members’ access.
              </p>
              <div>
                <label htmlFor="delete-workspace-confirmation" className="block text-xs font-medium text-slate-700">
                  Type <span className="font-mono">{activeWorkspace.slug}</span> to confirm
                </label>
                <input id="delete-workspace-confirmation" value={deleteConfirmation} disabled={deletingWs}
                  onChange={(event) => setDeleteConfirmation(event.target.value)} autoComplete="off" spellCheck={false}
                  className={`mt-1 ${settingsControlClass}`} />
              </div>
              {deleteError && <AlertBanner variant="rose"><span role="alert">{deleteError}</span></AlertBanner>}
              <div className="flex flex-wrap justify-end gap-2">
                <Button type="button" disabled={deletingWs} onClick={() => deleteDialog.current?.close()}>Cancel</Button>
                <Button type="submit" className="border-rose-700 bg-rose-700 text-white hover:bg-rose-800"
                  disabled={deletingWs || deleteConfirmation.trim() !== activeWorkspace.slug}>
                  {deletingWs ? "Deleting…" : "Permanently delete workspace"}
                </Button>
              </div>
            </form>
          </dialog>
        </SettingsSection>
      )}
    </div>
  );
}
