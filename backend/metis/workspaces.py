from __future__ import annotations

import asyncio
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from metis.auth import (
    WorkspaceRole,
    get_current_actor,
    get_current_principal,
)
from metis.config import settings
from metis.dashboard_security import require_dashboard_access
from metis.db import hash_api_key
from metis.tenant import control_connection, tenant_connection

router = APIRouter(
    prefix="/api/v1", tags=["workspaces"], dependencies=[Depends(require_dashboard_access)]
)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,61}[a-z0-9]$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_INVITE_TTL_DAYS = 7


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if len(base) < 3:
        base = f"ws-{secrets.token_hex(3)}"
    if base in ("live", "demo", "default"):
        base = f"{base}-{secrets.token_hex(2)}"
    return base[:56]


def _extract_requested_workspace(request: Request) -> str:
    requested = [
        value.strip()
        for value in request.headers.getlist("x-metis-workspace")
        + request.query_params.getlist("workspace")
        if value.strip()
    ]
    if not requested:
        return "live"
    first = requested[0]
    if any(value != first for value in requested):
        raise HTTPException(status_code=422, detail="Conflicting workspace selection")
    return first


async def resolve_user_workspace(request: Request, user_id: UUID) -> tuple[UUID, WorkspaceRole]:
    """Resolve the active workspace org_id and membership role for a named user."""
    requested = _extract_requested_workspace(request)
    if requested.lower() == "demo":
        demo_id = getattr(request.app.state, "demo_org_id", None)
        if not settings.metis_demo_mode or demo_id is None or demo_id == request.app.state.default_org_id:
            raise HTTPException(status_code=404, detail="Demo workspace is unavailable")
        request.state.resolved_workspace = "demo"
        return demo_id, "viewer"

    async with asyncio.timeout(3), control_connection(request.app.state.pool) as conn:
        if requested.lower() == "live":
            row = await conn.fetchrow(
                """
                SELECT m.org_id, m.role, o.slug
                FROM org_memberships m
                JOIN organizations o ON o.id = m.org_id
                WHERE m.user_id = $1
                ORDER BY (m.role = 'owner') DESC, m.created_at ASC
                LIMIT 1
                """,
                user_id,
            )
            if row is None:
                raise HTTPException(status_code=403, detail="No workspace membership found")
            request.state.resolved_workspace = row["slug"]
            return row["org_id"], row["role"]

        # Accept either workspace UUID or slug
        parsed_uuid: UUID | None = None
        try:
            parsed_uuid = UUID(requested)
        except ValueError:
            parsed_uuid = None

        if parsed_uuid is not None:
            row = await conn.fetchrow(
                """
                SELECT m.org_id, m.role, o.slug
                FROM org_memberships m
                JOIN organizations o ON o.id = m.org_id
                WHERE m.user_id = $1 AND m.org_id = $2
                """,
                user_id,
                parsed_uuid,
            )
        else:
            row = await conn.fetchrow(
                """
                SELECT m.org_id, m.role, o.slug
                FROM org_memberships m
                JOIN organizations o ON o.id = m.org_id
                WHERE m.user_id = $1 AND o.slug = $2
                """,
                user_id,
                requested.lower(),
            )
        if row is None:
            raise HTTPException(status_code=403, detail="Workspace access denied")
        request.state.resolved_workspace = row["slug"]
        return row["org_id"], row["role"]


def _active_org_id(request: Request) -> UUID:
    if _extract_requested_workspace(request).lower() == "demo":
        raise HTTPException(status_code=403, detail="The demo workspace is read-only")
    resolved = getattr(request.state, "resolved_org_id", None)
    if resolved is not None:
        return resolved
    return request.app.state.default_org_id


class CreateWorkspaceRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str | None = Field(default=None, max_length=63)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Workspace name must be at least 2 characters")
        return cleaned

    @field_validator("slug")
    @classmethod
    def _clean_slug(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        slug = value.strip().lower()
        if slug in ("live", "demo") or not _SLUG_RE.fullmatch(slug):
            raise ValueError("Slug must be 3-63 lowercase letters, digits, hyphens, or underscores")
        return slug


class InviteMemberRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: Literal["admin", "viewer"] = "viewer"

    @field_validator("email")
    @classmethod
    def _clean_email(cls, value: str) -> str:
        email = value.strip().lower()
        if not _EMAIL_RE.fullmatch(email):
            raise ValueError("Enter a valid email address")
        return email


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=20, max_length=256)


class UpdateMemberRoleRequest(BaseModel):
    role: Literal["owner", "admin", "viewer"]


@router.get("/workspaces")
async def list_workspaces(request: Request) -> dict:
    principal = get_current_principal(request)
    async with asyncio.timeout(3), control_connection(request.app.state.pool) as conn:
        if principal is not None and principal.user_id is not None:
            rows = await conn.fetch(
                """
                SELECT o.id, o.name, o.slug, m.role, o.created_at
                FROM org_memberships m
                JOIN organizations o ON o.id = m.org_id
                WHERE m.user_id = $1
                ORDER BY (m.role = 'owner') DESC, o.created_at ASC
                """,
                principal.user_id,
            )
            return {
                "workspaces": [
                    {
                        "id": str(r["id"]),
                        "name": r["name"],
                        "slug": r["slug"],
                        "role": r["role"],
                        "created_at": r["created_at"].isoformat(),
                        "can_delete": r["role"] == "owner" and r["id"] != request.app.state.default_org_id
                        and r["slug"] != "demo",
                    }
                    for r in rows
                ]
            }

        row = await conn.fetchrow(
            "SELECT id, name, slug, created_at FROM organizations WHERE id = $1",
            request.app.state.default_org_id,
        )
        if row is None:
            return {"workspaces": []}
        role = "admin" if getattr(request.state, "dashboard_role", None) == "admin" else "viewer"
        return {
            "workspaces": [
                {
                    "id": str(row["id"]),
                    "name": row["name"],
                    "slug": row["slug"],
                    "role": role,
                    "created_at": row["created_at"].isoformat(),
                    "can_delete": False,
                }
            ]
        }


@router.post("/workspaces", status_code=201)
async def create_workspace(request: Request, payload: CreateWorkspaceRequest) -> dict:
    principal = get_current_principal(request)
    if principal is None or principal.user_id is None:
        raise HTTPException(
            status_code=403, detail="Creating workspaces requires a named user account"
        )
    slug = payload.slug or _slugify(payload.name)
    async with asyncio.timeout(5), control_connection(request.app.state.pool, transaction=True) as conn:
        await conn.fetchval(
            "SELECT id FROM users WHERE id = $1 FOR UPDATE",
            principal.user_id,
        )
        if not settings.public_signup_enabled:
            has_privileged_membership = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM org_memberships
                    WHERE user_id = $1 AND role IN ('owner', 'admin')
                )
                """,
                principal.user_id,
            )
            if not has_privileged_membership:
                raise HTTPException(
                    status_code=403,
                    detail="Creating workspaces requires an owner or admin membership when public signup is disabled",
                )
        if settings.max_workspaces_per_user == 0:
            raise HTTPException(
                status_code=403,
                detail="Workspace creation is disabled",
            )
        owned_count = await conn.fetchval(
            "SELECT count(*) FROM org_memberships WHERE user_id = $1 AND role = 'owner'",
            principal.user_id,
        )
        if int(owned_count or 0) >= settings.max_workspaces_per_user:
            raise HTTPException(
                status_code=403,
                detail=f"You can own at most {settings.max_workspaces_per_user} workspaces",
            )
        existing = await conn.fetchval("SELECT 1 FROM organizations WHERE slug = $1", slug)
        if existing:
            if payload.slug is not None:
                raise HTTPException(status_code=409, detail="Workspace slug is already in use")
            slug = f"{slug[:50]}-{secrets.token_hex(3)}"
        org = await conn.fetchrow(
            """
            INSERT INTO organizations (name, slug)
            VALUES ($1, $2)
            ON CONFLICT (slug) DO NOTHING
            RETURNING id, name, slug, created_at
            """,
            payload.name,
            slug,
        )
        if org is None:
            raise HTTPException(status_code=409, detail="Workspace slug is already in use")
        await conn.execute(
            """
            INSERT INTO org_memberships (org_id, user_id, role)
            VALUES ($1, $2, 'owner')
            """,
            org["id"],
            principal.user_id,
        )
        repo = getattr(request.app.state, "analytics_repo", None)
        if repo is not None:
            if settings.deployment_mode == "shared":
                await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(org["id"]))
            await repo.record_audit_log(
                org_id=org["id"],
                actor=get_current_actor(request),
                category="system",
                action="workspace.created",
                entity_type="workspace",
                entity_id=org["slug"],
                summary=f'Created workspace "{org["name"]}"',
                changes={"name": {"from": None, "to": org["name"]}, "slug": {"from": None, "to": org["slug"]}},
                connection=conn,
            )
    return {
        "id": str(org["id"]),
        "name": org["name"],
        "slug": org["slug"],
        "role": "owner",
        "created_at": org["created_at"].isoformat(),
        "can_delete": True,
    }


@router.delete("/workspaces/{workspace_id}")
async def delete_workspace(request: Request, workspace_id: UUID) -> dict:
    principal = get_current_principal(request)
    if principal is None or principal.user_id is None:
        raise HTTPException(status_code=403, detail="Deleting workspaces requires an owner account")
    if workspace_id == getattr(request.app.state, "demo_org_id", None):
        raise HTTPException(status_code=400, detail="The demo workspace cannot be deleted")
    if workspace_id == request.app.state.default_org_id:
        raise HTTPException(status_code=400, detail="The default deployment workspace cannot be deleted")

    async with asyncio.timeout(5), tenant_connection(request.app.state.pool, workspace_id, transaction=True) as conn:
        if settings.deployment_mode != "shared":
            await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(workspace_id))
        slug = await conn.fetchval("SELECT slug FROM organizations WHERE id = $1 FOR UPDATE", workspace_id)
        role = await conn.fetchval(
            "SELECT role FROM org_memberships WHERE org_id = $1 AND user_id = $2 FOR UPDATE",
            workspace_id,
            principal.user_id,
        )
        if role != "owner":
            raise HTTPException(status_code=403, detail="Only a workspace owner can delete a workspace")
        if slug == "demo":
            raise HTTPException(status_code=400, detail="The demo workspace cannot be deleted")
        billing_pending = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM org_subscriptions WHERE org_id = $1
                  AND ((stripe_subscription_id IS NOT NULL AND status <> 'canceled')
                       OR checkout_attempt IS NOT NULL)
            )
            """,
            workspace_id,
        )
        if billing_pending:
            raise HTTPException(
                status_code=409,
                detail="Cancel this workspace’s subscription or resolve its pending checkout in Workspace Settings before deleting it.",
            )
        deleted = await conn.fetchrow(
            "DELETE FROM organizations WHERE id = $1 RETURNING id, slug",
            workspace_id,
        )
        if deleted is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        await conn.execute(
            "INSERT INTO workspace_deletion_audit (org_id, actor_user_id) VALUES ($1, $2)",
            workspace_id,
            principal.user_id,
        )
    key_cache = getattr(request.app.state, "key_cache", None)
    if key_cache is not None:
        key_cache.invalidate()
    return {"deleted": True, "id": str(deleted["id"]), "slug": deleted["slug"]}


@router.get("/workspaces/members")
async def list_workspace_members(request: Request) -> dict:
    org_id = _active_org_id(request)
    async with asyncio.timeout(3), tenant_connection(request.app.state.pool, org_id) as conn:
        members = await conn.fetch(
            """
            SELECT u.id, u.email, u.display_name, u.avatar_url, m.role, m.created_at, u.last_login_at
            FROM org_memberships m
            JOIN users u ON u.id = m.user_id
            WHERE m.org_id = $1
            ORDER BY (m.role = 'owner') DESC, (m.role = 'admin') DESC, u.email ASC
            """,
            org_id,
        )
        invitations = await conn.fetch(
            """
            SELECT id, email, role, expires_at, created_at
            FROM workspace_invitations
            WHERE org_id = $1 AND accepted_at IS NULL AND expires_at > NOW()
            ORDER BY created_at DESC
            """,
            org_id,
        )
    return {
        "members": [
            {
                "user_id": str(r["id"]),
                "email": r["email"],
                "display_name": r["display_name"] or r["email"],
                "avatar_url": r["avatar_url"],
                "role": r["role"],
                "joined_at": r["created_at"].isoformat(),
                "last_login_at": r["last_login_at"].isoformat() if r["last_login_at"] else None,
            }
            for r in members
        ],
        "invitations": [
            {
                "id": str(r["id"]),
                "email": r["email"],
                "role": r["role"],
                "expires_at": r["expires_at"].isoformat(),
                "created_at": r["created_at"].isoformat(),
            }
            for r in invitations
        ],
    }


@router.post("/workspaces/invitations", status_code=201)
async def create_workspace_invitation(request: Request, payload: InviteMemberRequest) -> dict:
    org_id = _active_org_id(request)
    principal = get_current_principal(request)
    invited_by = principal.user_id if principal is not None else None
    raw_token = f"mt_inv_{secrets.token_urlsafe(32)}"
    token_hash = hash_api_key(raw_token)
    expires_at = datetime.now(UTC) + timedelta(days=_INVITE_TTL_DAYS)

    async with asyncio.timeout(5), tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        await conn.fetchval("SELECT id FROM organizations WHERE id = $1 FOR UPDATE", org_id)
        already_member = await conn.fetchval(
            """
            SELECT 1
            FROM org_memberships m
            JOIN users u ON u.id = m.user_id
            WHERE m.org_id = $1 AND u.email = $2
            """,
            org_id,
            payload.email,
        )
        if already_member:
            raise HTTPException(status_code=409, detail="User is already a member of this workspace")
        duplicate_pending = await conn.fetchval(
            """
            SELECT 1
            FROM workspace_invitations
            WHERE org_id = $1 AND email = $2 AND accepted_at IS NULL AND expires_at > NOW()
            """,
            org_id,
            payload.email,
        )
        if duplicate_pending:
            raise HTTPException(
                status_code=409,
                detail="An active invitation is already pending for this email address",
            )
        pending_count = await conn.fetchval(
            """
            SELECT count(*)
            FROM workspace_invitations
            WHERE org_id = $1 AND accepted_at IS NULL AND expires_at > NOW()
            """,
            org_id,
        )
        if int(pending_count or 0) >= settings.max_pending_invitations_per_workspace:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Workspace has reached the maximum of "
                    f"{settings.max_pending_invitations_per_workspace} pending invitations"
                ),
            )
        row = await conn.fetchrow(
            """
            INSERT INTO workspace_invitations (org_id, email, role, token_hash, invited_by, expires_at)
            VALUES ($1, $2, $3, $4, $5, $6)
            RETURNING id, email, role, expires_at, created_at
            """,
            org_id,
            payload.email,
            payload.role,
            token_hash,
            invited_by,
            expires_at,
        )
        repo = getattr(request.app.state, "analytics_repo", None)
        if repo is not None:
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="account",
                action="workspace.member_invited",
                entity_type="invitation",
                entity_id=payload.email,
                summary=f'Invited {payload.email} as "{payload.role}"',
                changes={"role": {"from": None, "to": payload.role}},
                connection=conn,
            )

    invite_url = f"{settings.public_url.rstrip('/')}/?invite={raw_token}"
    return {
        "id": str(row["id"]),
        "email": row["email"],
        "role": row["role"],
        "expires_at": row["expires_at"].isoformat(),
        "invite_token": raw_token,
        "invite_url": invite_url,
    }


@router.post("/workspaces/invitations/accept")
async def accept_workspace_invitation(request: Request, payload: AcceptInvitationRequest) -> dict:
    principal = get_current_principal(request)
    if principal is None or principal.user_id is None or not principal.email:
        raise HTTPException(
            status_code=403, detail="Sign in with a named account to accept an invitation"
        )
    token_hash = hash_api_key(payload.token.strip())
    async with asyncio.timeout(5), control_connection(request.app.state.pool, transaction=True) as conn:
        inv = await conn.fetchrow(
            """
            SELECT id, org_id, email, role, expires_at, accepted_at
            FROM workspace_invitations
            WHERE token_hash = $1
            FOR UPDATE
            """,
            token_hash,
        )
        if inv is None or inv["expires_at"] <= datetime.now(UTC):
            raise HTTPException(status_code=404, detail="Invitation is invalid or expired")
        if inv["email"].lower() != principal.email.lower():
            raise HTTPException(
                status_code=403, detail="This invitation was issued for a different email address"
            )
        joined = None
        if inv["accepted_at"] is None:
            joined = await conn.fetchval(
                """
                INSERT INTO org_memberships (org_id, user_id, role)
                VALUES ($1, $2, $3)
                ON CONFLICT (org_id, user_id) DO NOTHING
                RETURNING role
                """,
                inv["org_id"], principal.user_id, inv["role"],
            )
            await conn.execute(
                "UPDATE workspace_invitations SET accepted_at = NOW() WHERE id = $1",
                inv["id"],
            )
        role = joined or await conn.fetchval(
            "SELECT role FROM org_memberships WHERE org_id = $1 AND user_id = $2",
            inv["org_id"], principal.user_id,
        )
        if role is None:
            raise HTTPException(status_code=404, detail="Invitation is invalid or expired")
        org = await conn.fetchrow(
            "SELECT id, name, slug FROM organizations WHERE id = $1",
            inv["org_id"],
        )
        repo = getattr(request.app.state, "analytics_repo", None)
        if joined is not None and repo is not None:
            if settings.deployment_mode == "shared":
                await conn.execute("SELECT set_config('metis.tenant_id', $1, true)", str(inv["org_id"]))
            await repo.record_audit_log(
                org_id=inv["org_id"],
                actor=get_current_actor(request),
                category="account",
                action="workspace.member_joined",
                entity_type="membership",
                entity_id=principal.email,
                summary=f'{principal.email} joined workspace as "{inv["role"]}"',
                changes={"role": {"from": None, "to": inv["role"]}},
                connection=conn,
            )

    return {
        "accepted": True,
        "workspace": {
            "id": str(org["id"]),
            "name": org["name"],
            "slug": org["slug"],
            "role": role,
        },
    }


async def _member_manager_role(request: Request, conn, org_id: UUID) -> str:
    await conn.fetchval("SELECT id FROM organizations WHERE id = $1 FOR UPDATE", org_id)
    principal = get_current_principal(request)
    if principal is not None and principal.user_id is not None:
        role = await conn.fetchval(
            "SELECT role FROM org_memberships WHERE org_id = $1 AND user_id = $2",
            org_id, principal.user_id,
        )
        if role not in ("admin", "owner"):
            raise HTTPException(status_code=403, detail="Workspace administrator access required")
        return role
    return "admin"


@router.delete("/workspaces/invitations/{invitation_id}")
async def revoke_workspace_invitation(request: Request, invitation_id: UUID) -> dict:
    org_id = _active_org_id(request)
    async with asyncio.timeout(5), tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        await _member_manager_role(request, conn, org_id)
        revoked = await conn.fetchrow(
            """
            DELETE FROM workspace_invitations
            WHERE id = $1 AND org_id = $2 AND accepted_at IS NULL
            RETURNING email, role
            """,
            invitation_id,
            org_id,
        )
        if revoked is None:
            raise HTTPException(status_code=404, detail="Pending invitation not found")
        repo = getattr(request.app.state, "analytics_repo", None)
        if repo is not None:
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="account",
                action="workspace.invitation_revoked",
                entity_type="invitation",
                entity_id=revoked["email"],
                summary=f'Revoked invitation for {revoked["email"]} ("{revoked["role"]}")',
                changes={"role": {"from": revoked["role"], "to": None}},
                connection=conn,
            )
    return {"revoked": True, "id": str(invitation_id)}


@router.patch("/workspaces/members/{user_id}")
async def update_workspace_member(
    request: Request, payload: UpdateMemberRoleRequest, user_id: UUID
) -> dict:
    org_id = _active_org_id(request)
    async with asyncio.timeout(5), tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        actor_role = await _member_manager_role(request, conn, org_id)
        current = await conn.fetchrow(
            """
            SELECT m.role, u.email
            FROM org_memberships m
            JOIN users u ON u.id = m.user_id
            WHERE m.org_id = $1 AND m.user_id = $2
            FOR UPDATE OF m
            """,
            org_id,
            user_id,
        )
        if current is None:
            raise HTTPException(status_code=404, detail="Member not found")
        if actor_role != "owner" and "owner" in (current["role"], payload.role):
            raise HTTPException(status_code=403, detail="Only owners can change workspace ownership")
        if current["role"] == "owner" and payload.role != "owner":
            owners = await conn.fetchval(
                "SELECT count(*) FROM org_memberships WHERE org_id = $1 AND role = 'owner'",
                org_id,
            )
            if owners <= 1:
                raise HTTPException(
                    status_code=400, detail="Workspace must retain at least one owner"
                )
        if current["role"] != payload.role:
            await conn.execute(
                "UPDATE org_memberships SET role = $3 WHERE org_id = $1 AND user_id = $2",
                org_id,
                user_id,
                payload.role,
            )
            repo = getattr(request.app.state, "analytics_repo", None)
            if repo is not None:
                await repo.record_audit_log(
                    org_id=org_id,
                    actor=get_current_actor(request),
                    category="account",
                    action="workspace.member_updated",
                    entity_type="membership",
                    entity_id=current["email"],
                    summary=f'Updated {current["email"]} role "{current["role"]}" → "{payload.role}"',
                    changes={"role": {"from": current["role"], "to": payload.role}},
                    connection=conn,
                )
    return {"user_id": str(user_id), "role": payload.role}


@router.delete("/workspaces/members/{user_id}")
async def remove_workspace_member(request: Request, user_id: UUID) -> dict:
    org_id = _active_org_id(request)
    async with asyncio.timeout(5), tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        actor_role = await _member_manager_role(request, conn, org_id)
        current = await conn.fetchrow(
            """
            SELECT m.role, u.email
            FROM org_memberships m
            JOIN users u ON u.id = m.user_id
            WHERE m.org_id = $1 AND m.user_id = $2
            FOR UPDATE OF m
            """,
            org_id,
            user_id,
        )
        if current is None:
            raise HTTPException(status_code=404, detail="Member not found")
        if current["role"] == "owner":
            if actor_role != "owner":
                raise HTTPException(status_code=403, detail="Only owners can remove another owner")
            owners = await conn.fetchval(
                "SELECT count(*) FROM org_memberships WHERE org_id = $1 AND role = 'owner'",
                org_id,
            )
            if owners <= 1:
                raise HTTPException(
                    status_code=400, detail="Cannot remove the last workspace owner"
                )
        await conn.execute(
            "DELETE FROM org_memberships WHERE org_id = $1 AND user_id = $2",
            org_id,
            user_id,
        )
        repo = getattr(request.app.state, "analytics_repo", None)
        if repo is not None:
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="account",
                action="workspace.member_removed",
                entity_type="membership",
                entity_id=current["email"],
                summary=f'Removed {current["email"]} from workspace',
                changes={"role": {"from": current["role"], "to": None}},
                connection=conn,
            )
    return {"removed": True, "user_id": str(user_id)}
