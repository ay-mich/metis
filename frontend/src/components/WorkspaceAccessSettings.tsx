import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Check, Copy, CreditCard, Plus, Trash2, UserPlus } from "lucide-react";
import { AlertBanner, Button, SettingsSection, settingsControlClass } from "./ui";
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
  onWorkspacesChanged?: (workspaces: WorkspaceSummary[], selectSlug?: string) => void;
}

export function WorkspaceAccessSettings({
  authUser,
  billingEnabled,
  isDemo,
  onWorkspacesChanged,
}: Props) {
  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [invitations, setInvitations] = useState<WorkspaceInvitation[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [membersError, setMembersError] = useState<string | null>(null);

  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"viewer" | "admin">("viewer");
  const [inviting, setInviting] = useState(false);
  const [createdInviteUrl, setCreatedInviteUrl] = useState<string | null>(null);
  const [copiedInvite, setCopiedInvite] = useState(false);

  const [newWsName, setNewWsName] = useState("");
  const [creatingWs, setCreatingWs] = useState(false);
  const [wsNotice, setWsNotice] = useState<string | null>(null);

  const [billing, setBilling] = useState<BillingStatusResponse | null>(null);
  const [billingBusy, setBillingBusy] = useState(false);
  const [billingError, setBillingError] = useState<string | null>(null);

  const loadMembers = useCallback(async () => {
    if (!authUser || isDemo) return;
    setMembersLoading(true);
    setMembersError(null);
    try {
      const res = await api.workspaceMembers();
      setMembers(res.members);
      setInvitations(res.invitations);
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not load workspace members.");
    } finally {
      setMembersLoading(false);
    }
  }, [authUser, isDemo]);

  useEffect(() => {
    void loadMembers();
  }, [loadMembers]);

  useEffect(() => {
    if (!billingEnabled || isDemo) return;
    api
      .billingStatus()
      .then(setBilling)
      .catch(() => setBillingError("Could not load billing status."));
  }, [billingEnabled, isDemo]);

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
    try {
      await api.updateWorkspaceMember(userId, role);
      await loadMembers();
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not update member role.");
    }
  }

  async function handleRemoveMember(userId: string, email: string) {
    setMembersError(null);
    try {
      await api.removeWorkspaceMember(userId);
      setWsNotice(`Removed ${email} from workspace.`);
      await loadMembers();
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not remove member.");
    }
  }

  async function handleCreateWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (newWsName.trim().length < 2) return;
    setCreatingWs(true);
    setMembersError(null);
    setWsNotice(null);
    try {
      const created = await api.createWorkspace(newWsName.trim());
      setNewWsName("");
      const list = await api.workspaces();
      onWorkspacesChanged?.(list.workspaces, created.slug);
      setWsNotice(`Created workspace "${created.name}".`);
    } catch (err) {
      setMembersError(err instanceof ApiError ? err.message : "Could not create workspace.");
    } finally {
      setCreatingWs(false);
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

  return (
    <div className="space-y-5">
      {authUser && (
        <SettingsSection
          title="Workspace Members & Invitations"
          tooltipKey="workspace_members"
          description="Invite teammates with read-only (Viewer) or Admin access, or create additional isolated workspaces."
        >
          <div className="space-y-5">
            {membersError && (
              <AlertBanner variant="rose">
                <span role="alert">{membersError}</span>
              </AlertBanner>
            )}
            {wsNotice && (
              <p role="status" className="text-xs font-medium text-emerald-700">
                {wsNotice}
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
                members.map((member) => (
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
                        onChange={(e) =>
                          void handleRoleChange(
                            member.user_id,
                            e.target.value as "owner" | "admin" | "viewer"
                          )
                        }
                        className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800"
                      >
                        <option value="owner">Owner</option>
                        <option value="admin">Admin</option>
                        <option value="viewer">Viewer</option>
                      </select>
                      <button
                        type="button"
                        onClick={() => void handleRemoveMember(member.user_id, member.email)}
                        aria-label={`Remove ${member.email} from workspace`}
                        className="rounded p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>

            {invitations.length > 0 && (
              <div>
                <div className="mb-1.5 text-xs font-medium text-slate-700">Pending Invitations</div>
                <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 text-xs">
                  {invitations.map((inv) => (
                    <li key={inv.id} className="flex items-center justify-between px-3 py-2">
                      <span className="text-slate-800">{inv.email}</span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium capitalize text-slate-600">
                        {inv.role}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <form
              onSubmit={handleCreateWorkspace}
              className="flex flex-wrap items-end gap-2 border-t border-slate-200 pt-4"
            >
              <div className="min-w-[14rem] flex-1">
                <label htmlFor="new-workspace-name" className="block text-xs font-medium text-slate-700">
                  Create another workspace
                </label>
                <input
                  id="new-workspace-name"
                  type="text"
                  minLength={2}
                  maxLength={120}
                  placeholder="e.g. Platform Engineering"
                  value={newWsName}
                  onChange={(e) => setNewWsName(e.target.value)}
                  className={`mt-1 ${settingsControlClass}`}
                />
              </div>
              <Button type="submit" disabled={creatingWs || newWsName.trim().length < 2}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                {creatingWs ? "Creating…" : "New Workspace"}
              </Button>
            </form>
          </div>
        </SettingsSection>
      )}

      {billingEnabled && (
        <SettingsSection
          title="Hosted Plan & Billing"
          tooltipKey="workspace_billing"
          description="Manage your Metis Cloud subscription and Stripe billing details for this workspace."
        >
          <div className="space-y-3 text-xs">
            {billingError && (
              <AlertBanner variant="rose">
                <span role="alert">{billingError}</span>
              </AlertBanner>
            )}
            <dl className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg bg-slate-50 p-3">
                <dt className="text-slate-500">Current Plan</dt>
                <dd className="mt-0.5 text-sm font-semibold capitalize text-slate-900">
                  {billing?.plan ?? "free"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-3">
                <dt className="text-slate-500">Status</dt>
                <dd className="mt-0.5 text-sm font-semibold capitalize text-slate-900">
                  {billing?.status ?? "active"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-3">
                <dt className="text-slate-500">Seat Limit</dt>
                <dd className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900">
                  {billing?.seat_limit != null ? billing.seat_limit.toLocaleString() : "Unlimited"}
                </dd>
              </div>
            </dl>
            <div className="flex flex-wrap gap-2">
              {billing?.plan === "free" && (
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
              {billing?.has_customer && (
                <Button disabled={billingBusy} onClick={() => void handlePortal()}>
                  <CreditCard className="h-3.5 w-3.5" aria-hidden="true" /> Manage Billing in Stripe
                </Button>
              )}
            </div>
          </div>
        </SettingsSection>
      )}
    </div>
  );
}
