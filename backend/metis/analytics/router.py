from __future__ import annotations

import csv
import io
import secrets
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel

from metis.analytics.repository import AnalyticsRepository
from metis.auth import (
    IngestKeyCache,
    make_session_cookie,
    require_dashboard_auth,
    verify_session_cookie,
)
from metis.config import settings
from metis.db import hash_api_key

router = APIRouter(prefix="/api/v1", tags=["analytics"])


def _get_repo(request: Request) -> AnalyticsRepository:
    return request.app.state.analytics_repo


def _get_org_id(request: Request) -> UUID:
    return request.app.state.default_org_id


class LoginRequest(BaseModel):
    password: str


class CreateKeyRequest(BaseModel):
    name: str
    default_team: str | None = None


@router.get("/health")
async def health(request: Request) -> dict:
    pool = request.app.state.pool
    async with pool.acquire() as conn:
        await conn.fetchval("SELECT 1")
    return {
        "status": "ok",
        "queue_depth": request.app.state.ingest_worker.queue.qsize(),
    }


@router.get("/auth/status")
async def auth_status(request: Request) -> dict:
    auth_required = settings.auth_mode.lower() == "password"
    authenticated = True
    if auth_required:
        authenticated = verify_session_cookie(request.cookies.get("metis_session"))
    return {
        "auth_mode": settings.auth_mode.lower(),
        "authenticated": authenticated,
        "demo_mode": settings.metis_demo_mode,
    }


@router.post("/auth/login")
async def login(payload: LoginRequest, response: Response) -> dict:
    if settings.auth_mode.lower() != "password":
        return {"authenticated": True}
    if not settings.admin_password or payload.password != settings.admin_password:
        raise HTTPException(status_code=401, detail="Invalid password")
    response.set_cookie(
        key="metis_session",
        value=make_session_cookie("admin"),
        httponly=True,
        samesite="lax",
        max_age=7 * 24 * 3600,
    )
    return {"authenticated": True}


@router.post("/auth/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie("metis_session")
    return {"authenticated": False}


@router.get("/teams", dependencies=[Depends(require_dashboard_auth)])
async def get_teams(request: Request) -> dict:
    repo = _get_repo(request)
    teams = await repo.get_teams(_get_org_id(request))
    return {"teams": teams}


@router.get("/seats", dependencies=[Depends(require_dashboard_auth)])
async def get_seats(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    dormant_days: int = Query(14, ge=1, le=180),
    team: str | None = Query(None),
) -> dict:
    repo = _get_repo(request)
    return await repo.get_seat_utilization(
        _get_org_id(request), days=days, dormant_days=dormant_days, team=team or None
    )


@router.post("/seats/import", dependencies=[Depends(require_dashboard_auth)])
async def import_seats_csv(
    request: Request,
    file: Annotated[UploadFile, File(...)],
) -> dict:
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded") from exc

    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for row in reader:
        norm = {k.strip().lower(): (v.strip() if v else "") for k, v in row.items() if k}
        email = norm.get("email") or norm.get("user_identifier") or ""
        if not email:
            continue
        cost_str = norm.get("monthly_seat_cost") or norm.get("seat_cost") or "0"
        try:
            cost = float(cost_str)
        except ValueError:
            cost = 0.0
        rows.append(
            {
                "email": email,
                "display_name": norm.get("display_name") or norm.get("name") or "",
                "team_name": norm.get("team_name") or norm.get("team") or "Unassigned",
                "monthly_seat_cost": cost,
            }
        )

    repo = _get_repo(request)
    imported = await repo.import_roster(_get_org_id(request), rows)
    return {"imported": imported}


@router.get("/spend", dependencies=[Depends(require_dashboard_auth)])
async def get_spend(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None),
) -> dict:
    repo = _get_repo(request)
    return await repo.get_spend_and_tokens(_get_org_id(request), days=days, team=team or None)


@router.get("/cache", dependencies=[Depends(require_dashboard_auth)])
async def get_cache(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None),
) -> dict:
    repo = _get_repo(request)
    return await repo.get_cache_efficiency(_get_org_id(request), days=days, team=team or None)


@router.get("/adoption", dependencies=[Depends(require_dashboard_auth)])
async def get_adoption(
    request: Request,
    weeks: int = Query(8, ge=1, le=52),
    team: str | None = Query(None),
) -> dict:
    repo = _get_repo(request)
    return await repo.get_weekly_adoption(_get_org_id(request), weeks=weeks, team=team or None)


@router.get("/setup", dependencies=[Depends(require_dashboard_auth)])
async def get_setup(request: Request) -> dict:
    repo = _get_repo(request)
    keys = await repo.list_ingest_keys(_get_org_id(request))
    return {
        "org_name": settings.default_org_name,
        "public_url": settings.public_url.rstrip("/"),
        "keys": keys,
    }


@router.post("/keys", dependencies=[Depends(require_dashboard_auth)])
async def create_ingest_key(request: Request, payload: CreateKeyRequest) -> dict:
    org_id = _get_org_id(request)
    raw_key = f"mt_live_{secrets.token_urlsafe(24)}"
    key_prefix = raw_key[:14]
    key_hash = hash_api_key(raw_key)

    async with request.app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash, default_team)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id, created_at
            """,
            org_id,
            payload.name.strip() or "Ingest Key",
            key_prefix,
            key_hash,
            payload.default_team.strip() if payload.default_team else None,
        )

    key_cache: IngestKeyCache = request.app.state.key_cache
    key_cache.invalidate()

    return {
        "id": str(row["id"]),
        "name": payload.name.strip() or "Ingest Key",
        "key_prefix": key_prefix,
        "key": raw_key,  # Shown once on creation
        "created_at": row["created_at"].isoformat(),
    }


@router.delete("/keys/{key_id}", dependencies=[Depends(require_dashboard_auth)])
async def revoke_ingest_key(request: Request, key_id: UUID) -> dict:
    org_id = _get_org_id(request)
    async with request.app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE ingest_keys SET revoked_at = now() WHERE id = $1 AND org_id = $2",
            key_id,
            org_id,
        )
    key_cache: IngestKeyCache = request.app.state.key_cache
    key_cache.invalidate()
    return {"revoked": True}
