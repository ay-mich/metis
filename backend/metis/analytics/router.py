from __future__ import annotations

import asyncio
import csv
import io
import math
import secrets
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel, Field, field_validator

from metis import __version__
from metis.analytics.exchange_rates import get_aud_exchange_rate
from metis.analytics.exports import (
    DeveloperReportNotFound,
    ReportExportRequest,
    ReportExportTooLarge,
    build_report_archive,
)
from metis.analytics.repository import (
    AdoptionInterval,
    AnalyticsRepository,
    InsightSection,
    cost_coverage,
)
from metis.auth import (
    DASHBOARD_SESSION_COOKIE,
    IngestKeyCache,
    check_dashboard_password,
    create_dashboard_session,
    get_current_actor,
    get_current_principal,
    revoke_dashboard_session,
)
from metis.config import settings
from metis.dashboard_security import MAX_CSV_UPLOAD_BYTES, require_dashboard_access
from metis.db import hash_api_key
from metis.ingest.providers import PROVIDER_SPECS, run_provider_test_scenario
from metis.ingest.router import SlidingWindowRateLimiter, _client_ip
from metis.platform_telemetry import collect_live_runtime
from metis.tenant import tenant_connection

router = APIRouter(
    prefix="/api/v1", tags=["analytics"], dependencies=[Depends(require_dashboard_access)]
)


def _get_repo(request: Request) -> AnalyticsRepository:
    return request.app.state.analytics_repo


def _get_org_id(request: Request) -> UUID:
    resolved = getattr(request.state, "resolved_org_id", None)
    if resolved is not None:
        return resolved
    requested = [
        value.strip().lower()
        for value in request.headers.getlist("x-metis-workspace")
        + request.query_params.getlist("workspace")
    ]
    workspace = requested[0] if requested else "live"
    if workspace not in {"live", "demo"} or any(value != workspace for value in requested):
        raise HTTPException(status_code=422, detail="Invalid workspace selection")
    org_id = request.app.state.default_org_id
    if workspace == "demo":
        demo_id = getattr(request.app.state, "demo_org_id", None)
        if demo_id is None or demo_id == org_id:
            raise HTTPException(status_code=404, detail="Demo workspace is unavailable")
        org_id = demo_id
    request.state.resolved_workspace = workspace
    return org_id


def _validate_date_range(start_date: date | None, end_date: date | None) -> None:
    if end_date is not None and start_date is None:
        raise HTTPException(status_code=422, detail="Provide a start date with an end date")
    for bound in (start_date, end_date):
        if bound is not None and (bound.year < 2000 or bound.year > 2100):
            raise HTTPException(
                status_code=422,
                detail="Dates must be between 2000-01-01 and 2100-12-31",
            )
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(status_code=422, detail="The start date must precede the end date")
    if start_date is not None:
        effective_end = end_date or datetime.now(UTC).date()
        if (effective_end - start_date).days + 1 > 365:
            raise HTTPException(
                status_code=422,
                detail="Custom date range cannot exceed 365 days",
            )


class LoginRequest(BaseModel):
    password: str = Field(max_length=1024)


AGENT_LABELS: dict[str, str] = {
    "claude_code": "Claude Code",
    "codex": "OpenAI Codex",
    "gemini_cli": "Gemini CLI",
    "openrouter": "OpenRouter",
    "github_copilot": "GitHub Copilot",
    "opencode": "OpenCode",
    "cursor": "Cursor",
    "cline": "Cline",
}

VALID_AGENTS = frozenset(AGENT_LABELS.keys())


class CreateKeyRequest(BaseModel):
    name: str = Field(max_length=120)
    default_team: str | None = Field(default=None, max_length=120)


class UpdateKeyRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    default_team: str | None = Field(default=None, max_length=120)


class UpdatePreferencesRequest(BaseModel):
    enabled_agents: list[Annotated[str, Field(max_length=64)]] = Field(max_length=32)
    onboarding_completed: bool | None = None


class UpdateUserRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    team_name: str | None = Field(default=None, max_length=120)
    monthly_seat_cost: float | None = Field(
        default=None, allow_inf_nan=False, ge=0.0, le=99999999.99
    )
    is_licensed: bool | None = None


class BulkDeveloperUpdateRequest(BaseModel):
    identifiers: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        min_length=1, max_length=1000
    )
    team_name: str | None = Field(default=None, max_length=120)
    monthly_seat_cost: Decimal | None = Field(
        default=None, ge=0, le=Decimal("99999999.99"), decimal_places=2,
    )


class UpdateAppSettingsRequest(BaseModel):
    org_name: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = Field(default=None, max_length=128)
    locale: Literal["auto", "en-US", "en-AU", "en-GB"] | None = None
    date_format: Literal["iso", "dmy", "mdy", "medium"] | None = None
    time_format: Literal["24h", "12h"] | None = None
    display_currency: Literal["auto", "USD", "AUD"] | None = None
    week_starts_on: Literal["monday", "sunday"] | None = None
    default_date_range_days: Literal[7, 14, 30, 90] | None = None
    default_dormant_days: int | None = Field(default=None, ge=1, le=365)
    cache_hit_target_pct: int | None = Field(default=None, ge=10, le=95)
    default_seat_cost_usd: float | None = Field(
        default=None, allow_inf_nan=False, ge=0.0, le=10000.0
    )

    @field_validator("org_name")
    @classmethod
    def _org_name_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Organization name cannot be blank")
        return value.strip() if value is not None else None


@router.get("/health")
async def health(request: Request) -> dict:
    if settings.deployment_mode == "shared":
        return {"status": "ok"}
    pool = request.app.state.pool
    async with pool.acquire() as conn:
        await conn.fetchval("SELECT 1")
    worker = request.app.state.ingest_worker
    stream = worker.stream_status() if hasattr(worker, "stream_status") else {}
    return {
        "status": "ok",
        "version": __version__,
        "queue_depth": worker.queue.qsize(),
        **stream,
    }


@router.get("/auth/status")
async def auth_status(request: Request) -> dict:
    role = getattr(request.state, "dashboard_role", None)
    principal = get_current_principal(request)
    oidc_enabled = settings.auth_mode in ("oidc", "hybrid")
    password_enabled = settings.auth_mode in ("password", "hybrid")
    user_payload = (
        {
            "id": str(principal.user_id),
            "email": principal.email,
            "display_name": principal.display_name or principal.email,
        }
        if role and principal is not None and principal.user_id is not None
        else None
    )
    return {
        "auth_mode": settings.auth_mode,
        "authenticated": role is not None,
        "role": role,
        "oidc_enabled": oidc_enabled,
        "oidc_provider_name": settings.oidc_provider_name if oidc_enabled else None,
        "password_enabled": password_enabled,
        "public_signup_enabled": settings.public_signup_enabled,
        "billing_enabled": settings.billing_enabled,
        "demo_mode": settings.metis_demo_mode if role else False,
        **({"user": user_payload} if user_payload is not None else {}),
        **({"version": __version__} if role else {}),
    }


@router.post("/auth/login")
async def login(request: Request, payload: LoginRequest, response: Response) -> dict:
    if settings.auth_mode == "none" and settings.deployment_mode == "local":
        return {"authenticated": True, "role": "admin"}
    if settings.auth_mode not in ("password", "hybrid"):
        raise HTTPException(status_code=503, detail="Password authentication is unavailable")

    client_ip = _client_ip(request)
    state = request.app.state
    limits = getattr(state, "dashboard_login_limits", None)
    if limits is None:
        limits = state.dashboard_login_limits = (
            SlidingWindowRateLimiter(10), SlidingWindowRateLimiter(100, max_buckets=1)
        )
    per_address, instance = limits
    if not per_address.can_allow(client_ip) or not instance.can_allow("instance"):
        raise HTTPException(
            status_code=429, detail="Too many login attempts", headers={"Retry-After": "60"}
        )
    per_address.allow(client_ip)
    instance.allow("instance")

    collector = getattr(state, "platform_telemetry", None)
    user_agent = request.headers.get("user-agent")
    role = check_dashboard_password(payload.password)
    if role is None:
        if collector is not None:
            await collector.record_auth_event(
                event_type="login_failure",
                actor="anonymous",
                client_ip=client_ip,
                user_agent=user_agent,
                auth_mode=settings.auth_mode,
                failure_reason="invalid_password",
            )
        raise HTTPException(status_code=401, detail="Invalid password")
    try:
        session_token = await create_dashboard_session(request, role)
    except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Authentication service is temporarily unavailable",
            headers={"Retry-After": "5"},
        ) from exc
    response.set_cookie(
        key=DASHBOARD_SESSION_COOKIE,
        value=session_token,
        httponly=True,
        secure=settings.public_url.startswith("https://"),
        samesite="lax",
        max_age=settings.dashboard_session_ttl_seconds,
    )
    if collector is not None:
        await collector.record_auth_event(
            event_type="login_success",
            actor=role,
            client_ip=client_ip,
            user_agent=user_agent,
            auth_mode=settings.auth_mode,
        )
    return {"authenticated": True, "role": role}


@router.post("/auth/logout")
async def logout(request: Request, response: Response) -> dict:
    actor = get_current_actor(request)
    try:
        await revoke_dashboard_session(request)
    except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Authentication service is temporarily unavailable",
            headers={"Retry-After": "5"},
        ) from exc
    collector = getattr(request.app.state, "platform_telemetry", None)
    if collector is not None and settings.auth_mode != "none" and actor != "anonymous":
        await collector.record_auth_event(
            event_type="logout",
            actor=actor,
            client_ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            auth_mode=settings.auth_mode,
        )
    response.delete_cookie(
        DASHBOARD_SESSION_COOKIE,
        httponly=True,
        secure=settings.public_url.startswith("https://"),
        samesite="lax",
    )
    return {"authenticated": False}


@router.get("/teams")
async def get_teams(request: Request) -> dict:
    repo = _get_repo(request)
    teams = await repo.get_teams(_get_org_id(request))
    return {"teams": teams}


@router.get("/seats")
async def get_seats(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    dormant_days: int = Query(14, ge=1, le=365),
    team: str | None = Query(None, max_length=5000),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    return await repo.get_seat_utilization(
        _get_org_id(request),
        days=days,
        dormant_days=dormant_days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
    )


@router.post("/seats/import")
async def import_seats_csv(
    request: Request,
    file: Annotated[UploadFile, File(...)],
) -> dict:
    raw = await file.read(MAX_CSV_UPLOAD_BYTES + 1)
    if len(raw) > MAX_CSV_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail="CSV file exceeds maximum size of 5 MiB",
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded") from exc

    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    rows = []
    try:
        headers = [field.strip().lower() for field in (reader.fieldnames or [])]
        if len(headers) > 32 or len(set(headers)) != len(headers) or not (
            set(headers) & {"email", "user_identifier"}
        ):
            raise HTTPException(status_code=422, detail="Invalid CSV headers")
        for row_number, row in enumerate(reader, start=2):
            if row_number > 10_001:
                raise HTTPException(status_code=413, detail="CSV has more than 10,000 rows")
            if None in row:
                raise HTTPException(status_code=422, detail=f"Malformed CSV row {row_number}")
            norm = {k.strip().lower(): (v.strip() if v else "") for k, v in row.items()}
            email = norm.get("email") or norm.get("user_identifier") or ""
            if not email:
                continue
            name = norm.get("display_name") or norm.get("name") or ""
            team = norm.get("team_name") or norm.get("team") or "Unassigned"
            if any("\x00" in value for value in (email, name, team)) or (
                len(email) > 512 or len(name) > 120 or len(team) > 120
            ):
                raise HTTPException(status_code=422, detail=f"Invalid CSV fields in row {row_number}")
            cost_str = norm.get("monthly_seat_cost") or norm.get("seat_cost") or "0"
            try:
                cost = float(cost_str)
            except ValueError as exc:
                raise HTTPException(
                    status_code=422, detail=f"Invalid monthly seat cost in CSV row {row_number}"
                ) from exc
            if not math.isfinite(cost) or not 0 <= cost <= 99999999.99:
                raise HTTPException(
                    status_code=422, detail=f"Invalid monthly seat cost in CSV row {row_number}"
                )
            rows.append({"email": email, "display_name": name, "team_name": team, "monthly_seat_cost": cost})
    except csv.Error as exc:
        raise HTTPException(status_code=422, detail="Malformed CSV") from exc

    org_id = _get_org_id(request)
    repo = _get_repo(request)
    imported = await repo.import_roster(org_id, rows, actor=get_current_actor(request))
    return {"imported": imported}


@router.get("/spend")
async def get_spend(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None, max_length=5000),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    return await repo.get_spend_and_tokens(
        _get_org_id(request),
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
    )


@router.get("/cache")
async def get_cache(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None, max_length=5000),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    return await repo.get_cache_efficiency(
        _get_org_id(request),
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
    )


@router.get("/adoption")
async def get_adoption(
    request: Request,
    weeks: int = Query(8, ge=1, le=52),
    team: str | None = Query(None, max_length=5000),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    days: Annotated[int | None, Query(ge=1, le=365)] = None,
    interval: AdoptionInterval = "week",
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    return await repo.get_weekly_adoption(
        _get_org_id(request),
        weeks=weeks,
        days=days,
        interval=interval,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
    )


@router.get("/deep-insights")
async def get_deep_insights(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None, max_length=5000),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    section: Annotated[InsightSection | None, Query()] = None,
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    org_id = _get_org_id(request)
    tz_name = "UTC"
    if section in (None, "adoption"):
        app_cfg = await repo.get_app_settings(org_id)
        tz_name = str(app_cfg["settings"].get("timezone") or "UTC")
    return await repo.get_deep_insights(
        org_id,
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=tz_name,
        section=section,
    )


@router.patch("/seats/bulk")
async def update_developer_seats(request: Request, payload: BulkDeveloperUpdateRequest) -> dict:
    """Update selected developer seats within the active workspace."""
    if payload.team_name is None and payload.monthly_seat_cost is None:
        raise HTTPException(status_code=422, detail="Choose at least one field to update")
    cleaned_ids = [identifier.strip() for identifier in payload.identifiers]
    if any(not identifier or identifier == "unknown" for identifier in cleaned_ids):
        raise HTTPException(status_code=422, detail="Select identified developers")
    ids = list(dict.fromkeys(cleaned_ids))
    team = (payload.team_name.strip() or "Unassigned") if payload.team_name is not None else None
    changed = await _get_repo(request).update_developer_seats(
        _get_org_id(request),
        ids,
        team_name=team,
        monthly_seat_cost=payload.monthly_seat_cost,
        actor=get_current_actor(request),
    )
    if changed is None:
        raise HTTPException(status_code=404, detail="One or more selected developer seats were not found")
    return {"updated": changed, "selected": len(ids)}


@router.get("/users/{user_identifier:path}/events")
async def get_user_events(
    request: Request,
    user_identifier: Annotated[str, Path(min_length=1, max_length=512)],
    days: int = Query(30, ge=1, le=365),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    kind: str = Query("all", pattern="^(all|api|tool)$"),
    search: str | None = Query(None, max_length=120),
    sort_by: str = Query(
        "occurred_at",
        pattern="^(occurred_at|duration_ms|cost_usd|tokens|cache_hit_ratio_pct|name)$",
    ),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    return await repo.get_user_events(
        _get_org_id(request),
        user_identifier=user_identifier,
        days=days,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        kind=kind,
        search=search,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
    )


@router.get("/users/{user_identifier:path}")
async def get_user_detail(
    request: Request,
    user_identifier: Annotated[str, Path(min_length=1, max_length=512)],
    days: int = Query(30, ge=1, le=365),
    dormant_days: int = Query(14, ge=1, le=365),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    detail = await repo.get_user_detail(
        _get_org_id(request),
        user_identifier=user_identifier,
        days=days,
        dormant_days=dormant_days,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="User not found")
    return detail


@router.patch("/users/{user_identifier:path}")
async def update_user_profile(
    request: Request,
    user_identifier: Annotated[str, Path(min_length=1, max_length=512)],
    payload: UpdateUserRequest,
) -> dict:
    fields = payload.model_fields_set
    repo = _get_repo(request)
    profile = await repo.update_user_profile(
        _get_org_id(request),
        user_identifier=user_identifier,
        display_name=payload.display_name,
        display_name_set="display_name" in fields,
        team_name=payload.team_name,
        team_name_set="team_name" in fields,
        monthly_seat_cost=payload.monthly_seat_cost,
        monthly_seat_cost_set="monthly_seat_cost" in fields,
        is_licensed=payload.is_licensed,
        is_licensed_set="is_licensed" in fields,
        actor=get_current_actor(request),
    )
    if profile is None:
        raise HTTPException(status_code=404, detail="User not found")
    return {"profile": profile}


@router.get("/setup")
async def get_setup(request: Request) -> dict:
    org_id = _get_org_id(request)
    repo = _get_repo(request)
    keys = await repo.list_ingest_keys(org_id) if get_current_actor(request) == "admin" else []
    async with tenant_connection(request.app.state.pool, org_id) as conn:
        org = await conn.fetchrow(
            "SELECT name, enabled_agents, onboarding_completed FROM organizations WHERE id = $1",
            org_id,
        )
        observed_rows = await conn.fetch(
            "SELECT DISTINCT agent_type FROM api_events WHERE org_id = $1 ORDER BY agent_type",
            org_id,
        )
    enabled_agents = (
        list(org["enabled_agents"]) if org and org["enabled_agents"] else ["claude_code"]
    )
    onboarding_completed = bool(org["onboarding_completed"]) if org else False
    return {
        "org_name": org["name"] if org else settings.default_org_name,
        "public_url": settings.public_url.rstrip("/"),
        "enabled_agents": enabled_agents,
        "onboarding_completed": onboarding_completed,
        "observed_agents": [r["agent_type"] for r in observed_rows],
        "keys": keys,
    }


@router.put("/setup/preferences")
async def update_setup_preferences(
    request: Request, payload: UpdatePreferencesRequest
) -> dict:
    org_id = _get_org_id(request)
    cleaned = [a for a in dict.fromkeys(payload.enabled_agents) if a in VALID_AGENTS]
    if not cleaned:
        raise HTTPException(
            status_code=400,
            detail=f"Select at least one supported agent ({', '.join(sorted(VALID_AGENTS))})",
        )

    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        prev_org = await conn.fetchrow(
            "SELECT enabled_agents, onboarding_completed FROM organizations WHERE id = $1 FOR UPDATE",
            org_id,
        )
        prev_agents = (
            list(prev_org["enabled_agents"])
            if prev_org and prev_org["enabled_agents"]
            else ["claude_code"]
        )
        prev_onboarded = bool(prev_org["onboarding_completed"]) if prev_org else False

        if payload.onboarding_completed is None:
            row = await conn.fetchrow(
                """
                UPDATE organizations
                SET enabled_agents = $2
                WHERE id = $1
                RETURNING enabled_agents, onboarding_completed
                """,
                org_id,
                cleaned,
            )
        else:
            row = await conn.fetchrow(
                """
                UPDATE organizations
                SET enabled_agents = $2, onboarding_completed = $3
                WHERE id = $1
                RETURNING enabled_agents, onboarding_completed
                """,
                org_id,
                cleaned,
                payload.onboarding_completed,
            )

        new_agents = list(row["enabled_agents"]) if row else cleaned
        new_onboarded = bool(row["onboarding_completed"]) if row else False
        actor = get_current_actor(request)
        repo = _get_repo(request)

        added_agents = [a for a in new_agents if a not in prev_agents]
        removed_agents = [a for a in prev_agents if a not in new_agents]

        for agent_id in added_agents:
            label = AGENT_LABELS.get(agent_id, agent_id)
            await repo.record_audit_log(
                org_id=org_id,
                actor=actor,
                category="provider",
                action="provider.added",
                entity_type="provider",
                entity_id=agent_id,
                summary=f'Added provider "{label}"',
                changes={"provider": {"from": None, "to": label}},
                connection=conn,
            )

        for agent_id in removed_agents:
            label = AGENT_LABELS.get(agent_id, agent_id)
            await repo.record_audit_log(
                org_id=org_id,
                actor=actor,
                category="provider",
                action="provider.removed",
                entity_type="provider",
                entity_id=agent_id,
                summary=f'Removed provider "{label}"',
                changes={"provider": {"from": label, "to": None}},
                connection=conn,
            )

        if prev_onboarded != new_onboarded:
            await repo.record_audit_log(
                org_id=org_id,
                actor=actor,
                category="system",
                action="onboarding.completed" if new_onboarded else "onboarding.reset",
                entity_type="organization",
                entity_id=str(org_id),
                summary="Completed workspace onboarding" if new_onboarded else "Reset workspace onboarding",
                changes={"onboarding_completed": {"from": prev_onboarded, "to": new_onboarded}},
                connection=conn,
            )

    return {
        "enabled_agents": new_agents,
        "onboarding_completed": new_onboarded,
    }


async def _settings_with_exchange_rate(result: dict) -> dict:
    preferences = result["settings"]
    currency = preferences.get("display_currency", "auto")
    use_aud = currency == "AUD" or (
        currency == "auto" and str(preferences["timezone"]).startswith("Australia/")
    )
    return {**result, "display_exchange_rate": await get_aud_exchange_rate() if use_aud else None}


@router.post("/exports")
async def export_reports(request: Request, payload: ReportExportRequest) -> Response:
    if "developer" in payload.sections and not payload.developer_id:
        raise HTTPException(status_code=422, detail="Select a developer to export their report")
    _validate_date_range(payload.start_date, payload.end_date)
    try:
        async with asyncio.timeout(45):
            archive = await build_report_archive(_get_repo(request), _get_org_id(request), payload)
    except DeveloperReportNotFound as exc:
        raise HTTPException(status_code=404, detail="Developer not found") from exc
    except ReportExportTooLarge as exc:
        raise HTTPException(status_code=413, detail="Report is too large; narrow its scope") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Report took too long; narrow its scope") from exc
    return Response(
        archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="metis-reports.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/settings")
async def get_app_settings(request: Request) -> dict:
    repo = _get_repo(request)
    return await _settings_with_exchange_rate(await repo.get_app_settings(_get_org_id(request)))


@router.put("/settings")
async def update_app_settings(
    request: Request, payload: UpdateAppSettingsRequest
) -> dict:
    if payload.timezone is not None:
        tz_candidate = payload.timezone.strip()
        try:
            ZoneInfo(tz_candidate)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid IANA timezone",
            ) from exc
    else:
        tz_candidate = None

    updates: dict[str, object] = {}
    if tz_candidate is not None:
        updates["timezone"] = tz_candidate
    for field_name in (
        "locale",
        "display_currency",
        "date_format",
        "time_format",
        "week_starts_on",
        "default_date_range_days",
        "default_dormant_days",
        "cache_hit_target_pct",
        "default_seat_cost_usd",
    ):
        val = getattr(payload, field_name)
        if val is not None:
            updates[field_name] = val

    org_id = _get_org_id(request)
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        before, after = await repo.update_app_settings(
            org_id,
            updates=updates,
            org_name=payload.org_name,
            connection=conn,
        )

        changes: dict[str, dict[str, object]] = {}
        if before["org_name"] != after["org_name"]:
            changes["org_name"] = {"from": before["org_name"], "to": after["org_name"]}
        for key, new_val in after["settings"].items():
            old_val = before["settings"].get(key)
            if old_val != new_val:
                changes[key] = {"from": old_val, "to": new_val}

        if changes:
            changed_keys = ", ".join(changes.keys())
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="system",
                action="settings.updated",
                entity_type="organization",
                entity_id=str(org_id),
                summary=f"Updated application settings ({changed_keys})",
                changes=changes,
                connection=conn,
            )

    return await _settings_with_exchange_rate(after)


@router.get("/providers/{agent_id}")
async def get_provider_detail(request: Request, agent_id: str) -> dict:
    if agent_id not in PROVIDER_SPECS:
        raise HTTPException(status_code=404, detail="Unknown provider")

    org_id = _get_org_id(request)
    spec = PROVIDER_SPECS[agent_id]

    async with tenant_connection(request.app.state.pool, org_id) as conn:
        org = await conn.fetchrow(
            "SELECT enabled_agents, created_at FROM organizations WHERE id = $1",
            org_id,
        )
        audit_added = await conn.fetchrow(
            """
            SELECT MAX(occurred_at) AS enabled_at
            FROM audit_logs
            WHERE org_id = $1 AND category = 'provider' AND action = 'provider.added' AND entity_id = $2
            """,
            org_id,
            agent_id,
        )
        api_stats = await conn.fetchrow(
            """
            SELECT
                COUNT(*) FILTER (WHERE event_type = 'api_request') AS api_requests,
                COUNT(*) FILTER (WHERE event_type = 'api_error') AS api_errors,
                COUNT(*) FILTER (WHERE cache_read_tokens > 0) AS cache_events,
                COUNT(*) FILTER (WHERE event_type = 'api_request') AS cost_requests,
                COUNT(*) FILTER (WHERE event_type = 'api_request' AND cost_source = 'reported') AS reported_cost_count,
                COUNT(*) FILTER (WHERE event_type = 'api_request' AND cost_source = 'estimated') AS estimated_cost_count,
                COUNT(*) FILTER (
                    WHERE event_type = 'api_request' AND cost_source IS NULL AND cost_usd > 0
                ) AS historical_cost_count,
                COUNT(*) FILTER (
                    WHERE cost_source IN ('reported', 'estimated') OR cost_usd > 0
                ) AS cost_events,
                COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens), 0) AS total_tokens,
                COALESCE(SUM(cost_usd), 0) AS total_cost_usd,
                COUNT(DISTINCT user_identifier) AS active_seats,
                COUNT(DISTINCT session_id) AS distinct_sessions,
                MIN(occurred_at) AS first_seen_at,
                MAX(occurred_at) AS last_seen_at,
                MAX(occurred_at) FILTER (WHERE event_type = 'api_request') AS last_request_at,
                MAX(occurred_at) FILTER (WHERE event_type = 'api_error') AS last_error_at,
                MAX(occurred_at) FILTER (WHERE cache_read_tokens > 0) AS last_cache_at,
                MAX(occurred_at) FILTER (WHERE cost_source IN ('reported', 'estimated') OR cost_usd > 0) AS last_cost_at
            FROM api_events
            WHERE org_id = $1 AND agent_type = $2
            """,
            org_id,
            agent_id,
        )
        tool_stats = await conn.fetchrow(
            """
            SELECT COUNT(*) AS tool_calls, MAX(occurred_at) AS last_tool_at
            FROM tool_events
            WHERE org_id = $1 AND agent_type = $2
            """,
            org_id,
            agent_id,
        )
        metric_rows = await conn.fetch(
            """
            SELECT metric_name, COUNT(*) AS cnt, COALESCE(SUM(value), 0) AS total_val, MAX(occurred_at) AS last_at
            FROM activity_metrics
            WHERE org_id = $1 AND agent_type = $2
            GROUP BY metric_name
            """,
            org_id,
            agent_id,
        )
        model_rows = await conn.fetch(
            """
            SELECT model, COUNT(*) AS requests
            FROM api_events
            WHERE org_id = $1 AND agent_type = $2 AND event_type = 'api_request'
            GROUP BY model
            ORDER BY requests DESC
            LIMIT 10
            """,
            org_id,
            agent_id,
        )
        surface_rows = await conn.fetch(
            """
            SELECT DISTINCT client_surface
            FROM api_events
            WHERE org_id = $1 AND agent_type = $2
            ORDER BY client_surface
            """,
            org_id,
            agent_id,
        )

    enabled_agents = (
        list(org["enabled_agents"]) if org and org["enabled_agents"] else ["claude_code"]
    )
    is_enabled = agent_id in enabled_agents
    first_seen = api_stats["first_seen_at"] if api_stats else None
    last_seen = api_stats["last_seen_at"] if api_stats else None
    enabled_since = (
        (audit_added["enabled_at"] if audit_added and audit_added["enabled_at"] else None)
        or first_seen
        or (org["created_at"] if org and is_enabled else None)
    )

    metrics_by_name = {r["metric_name"]: r for r in metric_rows}

    def _signal_live(capture_key: str, support: str) -> tuple[str, int, str | None]:
        if support == "unsupported":
            return "unsupported", 0, None
        if capture_key == "api_requests":
            cnt = int(api_stats["api_requests"] or 0)
            ts = api_stats["last_request_at"]
        elif capture_key == "api_errors":
            cnt = int(api_stats["api_errors"] or 0)
            ts = api_stats["last_error_at"]
        elif capture_key == "cache_read":
            cnt = int(api_stats["cache_events"] or 0)
            ts = api_stats["last_cache_at"]
        elif capture_key == "cost":
            cnt = int(api_stats["cost_events"] or 0)
            ts = api_stats["last_cost_at"]
        elif capture_key == "tool_calls":
            cnt = int(tool_stats["tool_calls"] or 0)
            ts = tool_stats["last_tool_at"]
        elif capture_key == "sessions":
            m = metrics_by_name.get("sessions")
            cnt = int(m["cnt"]) if m else int(api_stats["distinct_sessions"] or 0)
            ts = m["last_at"] if m else last_seen
        elif capture_key == "active_time":
            m = metrics_by_name.get("active_time_sec")
            cnt = int(m["cnt"]) if m else 0
            ts = m["last_at"] if m else None
        elif capture_key == "loc":
            m_add = metrics_by_name.get("loc_added")
            m_rem = metrics_by_name.get("loc_removed")
            cnt = int(m_add["cnt"] if m_add else 0) + int(m_rem["cnt"] if m_rem else 0)
            ts = max((m["last_at"] for m in (m_add, m_rem) if m and m["last_at"]), default=None)
        elif capture_key == "commits":
            m_c = metrics_by_name.get("commits")
            m_p = metrics_by_name.get("prs")
            cnt = int(m_c["cnt"] if m_c else 0) + int(m_p["cnt"] if m_p else 0)
            ts = max((m["last_at"] for m in (m_c, m_p) if m and m["last_at"]), default=None)
        else:
            cnt, ts = 0, None
        return ("capturing" if cnt > 0 else "not_seen"), cnt, (ts.isoformat() if ts else None)

    enriched_signals = []
    for sig in spec["signals"]:
        status_label, obs_count, obs_last = _signal_live(sig["capture_key"], sig["support"])
        enriched_signals.append(
            {
                **sig,
                "status": status_label,
                "observed_count": obs_count,
                "last_seen_at": obs_last,
            }
        )

    return {
        "id": spec["id"],
        "name": spec["name"],
        "vendor": spec["vendor"],
        "surfaces": spec["surfaces"],
        "transport": spec["transport"],
        "endpoints": spec["endpoints"],
        "summary": spec["summary"],
        "capabilities": spec["capabilities"],
        "enabled": is_enabled,
        "enabled_since": enabled_since.isoformat() if enabled_since else None,
        "first_seen_at": first_seen.isoformat() if first_seen else None,
        "last_seen_at": last_seen.isoformat() if last_seen else None,
        "stats": {
            "active_seats": int(api_stats["active_seats"] or 0),
            "requests": int(api_stats["api_requests"] or 0),
            "errors": int(api_stats["api_errors"] or 0),
            "tool_calls": int(tool_stats["tool_calls"] or 0),
            "total_tokens": int(api_stats["total_tokens"] or 0),
            "total_cost_usd": float(api_stats["total_cost_usd"] or 0),
            "cost_coverage": cost_coverage(api_stats),
            "models_seen": [
                {"model": r["model"], "requests": int(r["requests"])} for r in model_rows
            ],
            "surfaces_seen": [r["client_surface"] for r in surface_rows],
        },
        "signals": enriched_signals,
    }


@router.post("/providers/{agent_id}/test")
async def test_provider_scenario(agent_id: str) -> dict:
    if agent_id not in PROVIDER_SPECS:
        raise HTTPException(status_code=404, detail="Unknown provider")
    return run_provider_test_scenario(agent_id)


@router.get("/keys")
async def list_keys(
    request: Request,
    include_revoked: bool = Query(True),
    days: int = Query(30, ge=1, le=365),
) -> dict:
    repo = _get_repo(request)
    return await repo.get_ingest_keys_overview(
        _get_org_id(request), include_revoked=include_revoked, days=days
    )


@router.get("/keys/{key_id}")
async def get_key_detail(
    request: Request,
    key_id: UUID,
    days: int = Query(30, ge=1, le=365),
) -> dict:
    repo = _get_repo(request)
    detail = await repo.get_ingest_key_detail(_get_org_id(request), key_id, days=days)
    if detail is None:
        raise HTTPException(status_code=404, detail="Ingest key not found")
    return detail


@router.post("/keys")
async def create_ingest_key(request: Request, payload: CreateKeyRequest) -> dict:
    org_id = _get_org_id(request)
    raw_key = f"mt_live_{secrets.token_urlsafe(24)}"
    key_prefix = raw_key[:14]
    key_hash = hash_api_key(raw_key)

    key_name = payload.name.strip() or "Ingest Key"
    key_team = (payload.default_team or "").strip() or None

    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO ingest_keys (org_id, name, key_prefix, key_hash, default_team, expires_at)
            VALUES ($1, $2, $3, $4, $5, NOW() + make_interval(days => $6::int))
            RETURNING id, created_at, expires_at
            """,
            org_id,
            key_name,
            key_prefix,
            key_hash,
            key_team,
            settings.ingest_key_lifetime_days,
        )

        repo = _get_repo(request)
        team_note = f' (default team: "{key_team}")' if key_team else ""
        await repo.record_audit_log(
            org_id=org_id,
            actor=get_current_actor(request),
            category="api_key",
            action="api_key.created",
            entity_type="ingest_key",
            entity_id=key_prefix,
            summary=f'Created API key "{key_name}" ({key_prefix}){team_note}',
            changes={
                "name": {"from": None, "to": key_name},
                "default_team": {"from": None, "to": key_team},
                "expires_at": {"from": None, "to": row["expires_at"].isoformat()},
            },
            connection=conn,
        )

    return {
        "id": str(row["id"]),
        "name": key_name,
        "key_prefix": key_prefix,
        "key": raw_key,  # Shown once on creation
        "created_at": row["created_at"].isoformat(),
        "expires_at": row["expires_at"].isoformat(),
    }


@router.patch("/keys/{key_id}")
async def update_ingest_key(
    request: Request, key_id: UUID, payload: UpdateKeyRequest
) -> dict:
    org_id = _get_org_id(request)
    cleaned_name = payload.name.strip() if payload.name is not None else None
    if cleaned_name == "":
        raise HTTPException(status_code=400, detail="Key name cannot be empty")
    cleaned_team = (
        payload.default_team.strip() or None
        if payload.default_team is not None
        else None
    )

    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        row = await conn.fetchrow(
            """
            WITH prev AS (
                SELECT name, default_team, key_prefix
                FROM ingest_keys
                WHERE id = $1 AND org_id = $2 AND revoked_at IS NULL
                FOR UPDATE
            )
            UPDATE ingest_keys k
            SET
                name = COALESCE($3, k.name),
                default_team = CASE WHEN $4::boolean THEN $5 ELSE k.default_team END
            FROM prev
            WHERE k.id = $1 AND k.org_id = $2 AND k.revoked_at IS NULL
            RETURNING
                k.id,
                k.name,
                k.default_team,
                k.key_prefix,
                prev.name AS prev_name,
                prev.default_team AS prev_default_team
            """,
            key_id,
            org_id,
            cleaned_name,
            "default_team" in payload.model_fields_set,
            cleaned_team,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Active ingest key not found")

        row_keys = set(row.keys())
        if "prev_name" in row_keys:
            diff: dict[str, dict[str, str | None]] = {}
            parts: list[str] = []
            if row["name"] != row["prev_name"]:
                diff["name"] = {"from": row["prev_name"], "to": row["name"]}
                parts.append(f'renamed "{row["prev_name"]}" → "{row["name"]}"')
            if row["default_team"] != row["prev_default_team"]:
                diff["default_team"] = {"from": row["prev_default_team"], "to": row["default_team"]}
                parts.append(
                    f'team label "{row["prev_default_team"] or "None"}" → "{row["default_team"] or "None"}"'
                )
            if diff:
                repo = _get_repo(request)
                await repo.record_audit_log(
                    org_id=org_id,
                    actor=get_current_actor(request),
                    category="api_key",
                    action="api_key.updated",
                    entity_type="ingest_key",
                    entity_id=row["key_prefix"],
                    summary=f'Updated API key "{row["name"]}": {", ".join(parts)}',
                    changes=diff,
                    connection=conn,
                )

    key_cache: IngestKeyCache = request.app.state.key_cache
    key_cache.invalidate()

    return {
        "id": str(row["id"]),
        "name": row["name"],
        "default_team": row["default_team"],
    }


@router.delete("/keys/{key_id}")
async def revoke_ingest_key(request: Request, key_id: UUID) -> dict:
    org_id = _get_org_id(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        row = await conn.fetchrow(
            """
            UPDATE ingest_keys
            SET revoked_at = now()
            WHERE id = $1 AND org_id = $2 AND revoked_at IS NULL
            RETURNING name, key_prefix
            """,
            key_id,
            org_id,
        )
        if row is not None:
            repo = _get_repo(request)
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="api_key",
                action="api_key.revoked",
                entity_type="ingest_key",
                entity_id=row["key_prefix"],
                summary=f'Revoked API key "{row["name"]}" ({row["key_prefix"]})',
                changes={"status": {"from": "active", "to": "revoked"}},
                connection=conn,
            )
    key_cache: IngestKeyCache = request.app.state.key_cache
    key_cache.invalidate()
    return {"revoked": True}


class UpdateDlqStatusRequest(BaseModel):
    status: Literal["quarantined", "acknowledged", "resolved"]


@router.get("/system/health")
async def get_system_health(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    _validate_date_range(start_date, end_date)
    org_id = _get_org_id(request)
    repo = _get_repo(request)

    is_demo = org_id == getattr(request.app.state, "demo_org_id", None)
    if is_demo:
        runtime = {
            "status": "healthy",
            "version": __version__,
            "python_version": "3.12",
            "started_at": datetime.now(UTC).isoformat(),
            "process_uptime_sec": 14 * 86400 + 6 * 3600 + 42 * 60,
            "memory_rss_mb": 184.6,
            "cpu_user_sec": 4218.4,
            "cpu_sys_sec": 512.8,
            "ingest_backend": "redpanda",
            "run_mode": "all",
            "auth_mode": "password",
            "retention_days": 90,
            "db_ok": True,
            "db_ping_ms": 2.4,
            "db_size_bytes": 486_539_264,
            "db_pool_size": 8,
            "db_pool_in_use": 3,
            "db_pool_free": 5,
            "db_pool_max": 15,
            "queue_depth": 12,
            "queue_capacity": 10000,
            "uses_stream": True,
            "stream_connected": True,
            "worker_state": "idle",
            "oldest_unprocessed_event_age_sec": 0.4,
            "events_topic": "metis.otlp.events",
            "dlq_topic": "metis.otlp.dlq",
            "table_storage": [
                {"table_name": "api_events", "total_bytes": 248_512_000, "approx_rows": 412_800},
                {"table_name": "tool_events", "total_bytes": 114_294_784, "approx_rows": 286_400},
                {"table_name": "activity_metrics", "total_bytes": 62_914_560, "approx_rows": 198_200},
                {"table_name": "daily_user_stats", "total_bytes": 28_311_552, "approx_rows": 34_100},
                {"table_name": "ingest_event_identities", "total_bytes": 19_922_944, "approx_rows": 524_000},
                {"table_name": "platform_http_hourly", "total_bytes": 4_194_304, "approx_rows": 4_320},
            ],
        }
    else:
        worker = getattr(request.app.state, "ingest_worker", None)
        runtime = await collect_live_runtime(request.app.state.pool, worker)

    return await repo.get_platform_health(
        org_id,
        days=days,
        start_date=start_date,
        end_date=end_date,
        runtime=runtime,
    )


@router.patch("/system/dlq/{event_id}")
async def update_dlq_event_status(
    request: Request,
    event_id: int,
    payload: UpdateDlqStatusRequest,
) -> dict:
    org_id = _get_org_id(request)
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        updated = await repo.update_dlq_event_status(
            org_id, event_id, payload.status, connection=conn
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="DLQ event not found")

        if updated["prev_status"] != updated["status"]:
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="system",
                action="dlq.updated",
                entity_type="dlq_event",
                entity_id=f"dlq-{event_id}",
                summary=(
                    f'Updated DLQ event #{event_id} ({updated["error_type"]}): '
                    f'status "{updated["prev_status"]}" → "{updated["status"]}"'
                ),
                changes={"status": {"from": updated["prev_status"], "to": updated["status"]}},
                connection=conn,
            )

    return {
        "id": updated["id"],
        "status": updated["status"],
    }


@router.get("/changes")
async def get_changes(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    category: str | None = Query(None, max_length=48),
    actor: str | None = Query(None, max_length=120),
    search: str | None = Query(None, max_length=512),
    limit: int = Query(200, ge=1, le=500),
) -> dict:
    _validate_date_range(start_date, end_date)
    repo = _get_repo(request)
    return await repo.get_audit_logs(
        _get_org_id(request),
        days=days,
        start_date=start_date,
        end_date=end_date,
        category=category or None,
        actor=actor or None,
        search=search or None,
        limit=limit,
    )
