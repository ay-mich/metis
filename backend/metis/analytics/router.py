from __future__ import annotations

import asyncio
import csv
import io
import math
import secrets
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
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
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, field_validator

from metis import __version__
from metis.analytics.exchange_rates import (
    SUPPORTED_DISPLAY_CURRENCIES,
    SupportedCurrency,
    get_display_exchange_rate,
)
from metis.analytics.exports import (
    ADMIN_ONLY_REPORT_SECTIONS,
    DeveloperReportNotFound,
    ReportExportCatalog,
    ReportExportRequest,
    ReportExportTooLarge,
    build_report_archive,
    report_export_catalog,
)
from metis.analytics.report_calendar import report_zone
from metis.analytics.report_imports import (
    MAX_IMPORT_BYTES,
    ImportDataset,
    ReportImportValidationError,
    delete_report_import,
    get_report_import_summary,
    parse_report_import,
    store_report_import,
)
from metis.analytics.repository import (
    AdoptionInterval,
    AnalyticsRepository,
    InsightSection,
    ToolEventOutcome,
    _resolve_date_window,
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
from metis.ingest.otlp import SCHEMA_OBSERVED_NAMES, registered_otlp_metrics
from metis.ingest.providers import PROVIDER_SPECS, run_provider_test_scenario
from metis.ingest.router import SlidingWindowRateLimiter, _client_ip
from metis.platform_telemetry import collect_live_runtime, collect_workspace_runtime
from metis.tenant import control_connection, tenant_connection
from metis.usage_telemetry import UsageTelemetryClient

_CANCELLABLE_REPORTS = frozenset({
    "/adoption", "/cache", "/changes", "/content-captures", "/deep-insights", "/seats",
    "/setup", "/spend", "/system/health", "/pricing", "/tool-events",
})
_CANCELLABLE_REPORT_PREFIXES = ("/clients/", "/models/", "/providers/", "/tools/", "/users/")


class AnalyticsRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()
        path = self.path.removeprefix("/api/v1")
        if self.methods != {"GET"} or not (
            path in _CANCELLABLE_REPORTS or path.startswith(_CANCELLABLE_REPORT_PREFIXES)
        ):
            return handler

        async def wait_for_disconnect(request: Request) -> None:
            while (await request.receive())["type"] != "http.disconnect":
                pass

        async def run_report(request: Request) -> Response:
            # These GET handlers never read a request body. Watching receive lets
            # asyncpg cancel work and release the connection when the client leaves.
            report = asyncio.create_task(handler(request))
            disconnect = asyncio.create_task(wait_for_disconnect(request))
            try:
                await asyncio.wait((report, disconnect), return_when=asyncio.FIRST_COMPLETED)
                if report.done():
                    return report.result()
                disconnect.result()
                return Response(status_code=499)
            finally:
                for task in (report, disconnect):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(report, disconnect, return_exceptions=True)

        return run_report


router = APIRouter(
    prefix="/api/v1", tags=["analytics"], dependencies=[Depends(require_dashboard_access)],
    route_class=AnalyticsRoute,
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
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.url.path != "/api/v1/exports":
            raise HTTPException(status_code=403, detail="Demo workspace is read-only")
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
    if start_date is not None and end_date is not None and (end_date - start_date).days >= 365:
        raise HTTPException(status_code=422, detail="Custom date range cannot exceed 365 days")


async def _report_scope(
    request: Request, start_date: date | None, end_date: date | None, *, settings_org_id: UUID | None = None,
) -> tuple[AnalyticsRepository, UUID, dict[str, Any]]:
    _validate_date_range(start_date, end_date)
    repo, org_id = _get_repo(request), _get_org_id(request)
    preferences = (await repo.get_app_settings(settings_org_id or org_id))["settings"]
    timezone = report_zone(str(preferences.get("timezone") or "UTC")).key
    if start_date is not None and end_date is None:
        today = datetime.now(report_zone(timezone)).date()
        _validate_date_range(start_date, max(today, start_date))
    return repo, org_id, {**preferences, "timezone": timezone}


class LoginRequest(BaseModel):
    password: str = Field(max_length=1024)


class UpdateProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)

    @field_validator("display_name")
    @classmethod
    def _display_name_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Display name cannot be blank")
        return cleaned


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
    privacy_mode: Literal["privacy_first", "full_capture"] | None = None
    content_retention_days: int | None = Field(default=None, ge=1, le=90)


class UpdateUserRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    team_name: str | None = Field(default=None, max_length=120)
    monthly_seat_cost: float | None = Field(
        default=None, allow_inf_nan=False, ge=0.0, le=99999999.99
    )
    use_provider_pricing: bool | None = None
    is_licensed: bool | None = None


class BulkDeveloperUpdateRequest(BaseModel):
    identifiers: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        min_length=1, max_length=1000
    )
    team_name: str | None = Field(default=None, max_length=120)
    monthly_seat_cost: Decimal | None = Field(
        default=None, ge=0, le=Decimal("99999999.99"), decimal_places=2,
    )
    use_provider_pricing: bool | None = None
    is_licensed: bool | None = None


class UpdateAppSettingsRequest(BaseModel):
    org_name: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = Field(default=None, max_length=128)
    locale: Literal["auto", "en-US", "en-AU", "en-GB"] | None = None
    date_format: Literal["iso", "dmy", "mdy", "medium"] | None = None
    time_format: Literal["24h", "12h"] | None = None
    display_currency: Literal["auto"] | SupportedCurrency | None = None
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
    authenticated = principal is not None or role is not None
    oidc_enabled = settings.auth_mode in ("oidc", "hybrid")
    password_enabled = settings.auth_mode in ("password", "hybrid")
    user_payload = (
        {
            "id": str(principal.user_id),
            "email": principal.email,
            "display_name": principal.display_name or principal.email,
        }
        if principal is not None and principal.user_id is not None
        else None
    )
    return {
        "auth_mode": settings.auth_mode,
        "authenticated": authenticated,
        "role": role,
        "oidc_enabled": oidc_enabled,
        "oidc_provider_name": settings.oidc_provider_name if oidc_enabled else None,
        "password_enabled": password_enabled,
        "public_signup_enabled": settings.public_signup_enabled,
        "billing_enabled": settings.billing_enabled,
        "demo_mode": settings.metis_demo_mode if authenticated else False,
        **({"user": user_payload} if user_payload is not None else {}),
        **({"version": __version__} if authenticated else {}),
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


@router.get("/auth/me")
async def get_my_profile(request: Request) -> dict:
    principal = get_current_principal(request)
    role = getattr(request.state, "dashboard_role", None)
    auth_method = principal.auth_method if principal is not None else settings.auth_mode
    auth_provider_name = (
        settings.oidc_provider_name
        if auth_method == "oidc"
        else ("Password" if auth_method == "password" else "Local (no authentication)")
    )

    user_data: dict | None = None
    workspaces_data: list[dict] = []
    session_expires_at: str | None = None
    active_sessions = 0

    token_raw = request.cookies.get(DASHBOARD_SESSION_COOKIE)
    token_hash = hash_api_key(token_raw) if token_raw else None

    async with control_connection(request.app.state.pool) as conn:
        if principal is not None and principal.user_id is not None:
            user_row = await conn.fetchrow(
                """
                SELECT id, email, display_name, avatar_url, auth_provider,
                       email_verified, created_at, last_login_at
                FROM users
                WHERE id = $1
                """,
                principal.user_id,
            )
            if user_row is not None:
                user_data = {
                    "id": str(user_row["id"]),
                    "email": user_row["email"],
                    "display_name": user_row["display_name"] or user_row["email"],
                    "avatar_url": user_row["avatar_url"],
                    "auth_provider": user_row["auth_provider"],
                    "email_verified": bool(user_row["email_verified"]),
                    "created_at": user_row["created_at"].isoformat()
                    if user_row["created_at"]
                    else None,
                    "last_login_at": user_row["last_login_at"].isoformat()
                    if user_row["last_login_at"]
                    else None,
                }
            ws_rows = await conn.fetch(
                """
                SELECT o.id, o.name, o.slug, m.role, m.created_at
                FROM org_memberships m
                JOIN organizations o ON o.id = m.org_id
                WHERE m.user_id = $1 AND o.slug <> 'demo'
                ORDER BY m.created_at ASC
                """,
                principal.user_id,
            )
            workspaces_data = [
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "slug": r["slug"],
                    "role": r["role"],
                    "joined_at": r["created_at"].isoformat() if r["created_at"] else None,
                }
                for r in ws_rows
            ]
            sess_row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE expires_at > NOW()) AS active_count,
                    MAX(expires_at) FILTER (WHERE token_hash = $2) AS current_expires_at
                FROM dashboard_sessions
                WHERE user_id = $1
                """,
                principal.user_id,
                token_hash or "",
            )
            if sess_row is not None:
                active_sessions = int(sess_row["active_count"] or 0)
                if sess_row["current_expires_at"] is not None:
                    session_expires_at = sess_row["current_expires_at"].isoformat()
        elif token_hash is not None:
            sess_row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE expires_at > NOW()) AS active_count,
                    MAX(expires_at) FILTER (WHERE token_hash = $3) AS current_expires_at
                FROM dashboard_sessions
                WHERE org_id = $1 AND role = $2 AND user_id IS NULL
                """,
                request.app.state.default_org_id,
                role,
                token_hash,
            )
            if sess_row is not None:
                active_sessions = int(sess_row["active_count"] or 0)
                if sess_row["current_expires_at"] is not None:
                    session_expires_at = sess_row["current_expires_at"].isoformat()

    return {
        "authenticated": True,
        "auth_mode": settings.auth_mode,
        "auth_method": auth_method,
        "auth_provider_name": auth_provider_name,
        "role": role,
        "user": user_data,
        "session": {
            "expires_at": session_expires_at,
            "active_sessions": active_sessions,
        },
        "workspaces": workspaces_data,
    }


@router.patch("/auth/me")
async def update_my_profile(request: Request, payload: UpdateProfileRequest) -> dict:
    principal = get_current_principal(request)
    if principal is None or principal.user_id is None:
        raise HTTPException(
            status_code=400,
            detail="Profile display name can only be edited for named user accounts.",
        )

    from metis.workspaces import _extract_requested_workspace

    try:
        requested = _extract_requested_workspace(request)
    except HTTPException:
        requested = "live"

    async with control_connection(request.app.state.pool, transaction=True) as conn:
        prev = await conn.fetchrow(
            "SELECT email, display_name FROM users WHERE id = $1",
            principal.user_id,
        )
        if prev is None:
            raise HTTPException(status_code=404, detail="User account not found")

        old_name = prev["display_name"] or ""
        new_name = payload.display_name
        if old_name != new_name:
            await conn.execute(
                "UPDATE users SET display_name = $2 WHERE id = $1",
                principal.user_id,
                new_name,
            )
            audit_org_id: UUID | None = None
            if requested.lower() not in ("live", "demo"):
                parsed_uuid: UUID | None = None
                try:
                    parsed_uuid = UUID(requested)
                except ValueError:
                    parsed_uuid = None
                if parsed_uuid is not None:
                    row = await conn.fetchrow(
                        """
                        SELECT m.org_id
                        FROM org_memberships m
                        JOIN organizations o ON o.id = m.org_id
                        WHERE m.user_id = $1 AND m.org_id = $2
                        """,
                        principal.user_id,
                        parsed_uuid,
                    )
                else:
                    row = await conn.fetchrow(
                        """
                        SELECT m.org_id
                        FROM org_memberships m
                        JOIN organizations o ON o.id = m.org_id
                        WHERE m.user_id = $1 AND o.slug = $2
                        """,
                        principal.user_id,
                        requested.lower(),
                    )
                if row is not None:
                    audit_org_id = row["org_id"]
            if audit_org_id is None:
                row = await conn.fetchrow(
                    """
                    SELECT m.org_id
                    FROM org_memberships m
                    JOIN organizations o ON o.id = m.org_id
                    WHERE m.user_id = $1
                    ORDER BY (m.role = 'owner') DESC, m.created_at ASC
                    LIMIT 1
                    """,
                    principal.user_id,
                )
                if row is not None:
                    audit_org_id = row["org_id"]
            repo = getattr(request.app.state, "analytics_repo", None)
            if audit_org_id is not None and repo is not None:
                if settings.deployment_mode == "shared":
                    await conn.execute(
                        "SELECT set_config('metis.tenant_id', $1, true)",
                        str(audit_org_id),
                    )
                await repo.record_audit_log(
                    org_id=audit_org_id,
                    actor=get_current_actor(request),
                    category="account",
                    action="profile.updated",
                    entity_type="user",
                    entity_id=prev["email"],
                    summary=f'Updated profile display name for {prev["email"]}',
                    changes={"display_name": {"from": old_name or None, "to": new_name}},
                    connection=conn,
                )

    return await get_my_profile(request)


@router.post("/auth/logout-all")
async def logout_all_sessions(request: Request, response: Response) -> dict:
    principal = get_current_principal(request)
    role = getattr(request.state, "dashboard_role", None) or (
        principal.role if principal is not None else "admin"
    )
    revoked = 0
    if settings.auth_mode != "none":
        async with request.app.state.pool.acquire() as conn:
            if principal is not None and principal.user_id is not None:
                rows = await conn.fetch(
                    "DELETE FROM dashboard_sessions WHERE user_id = $1 RETURNING token_hash",
                    principal.user_id,
                )
                revoked = len(rows)
            else:
                rows = await conn.fetch(
                    """
                    DELETE FROM dashboard_sessions
                    WHERE org_id = $1 AND role = $2 AND user_id IS NULL
                    RETURNING token_hash
                    """,
                    request.app.state.default_org_id,
                    role,
                )
                revoked = len(rows)

    response.delete_cookie(
        DASHBOARD_SESSION_COOKIE,
        httponly=True,
        secure=settings.public_url.startswith("https://"),
        samesite="lax",
    )
    return {"authenticated": False, "revoked_sessions": revoked}


@router.get("/teams")
async def get_teams(request: Request) -> dict:
    repo = _get_repo(request)
    teams = await repo.get_teams(_get_org_id(request))
    return {"teams": teams}


@router.get("/seats")
async def get_seats(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    dormant_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    team: str | None = Query(None, max_length=5000),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    effective_dormant_days = (
        dormant_days
        if dormant_days is not None
        else int(preferences.get("default_dormant_days") or 14)
    )
    return await repo.get_seat_utilization(
        org_id,
        days=days,
        dormant_days=effective_dormant_days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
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
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_spend_and_tokens(
        org_id,
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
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
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_cache_efficiency(
        org_id,
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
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
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_weekly_adoption(
        org_id,
        weeks=weeks,
        days=days,
        interval=interval,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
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
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_deep_insights(
        org_id,
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
        section=section,
    )


@router.patch("/seats/bulk")
async def update_developer_seats(request: Request, payload: BulkDeveloperUpdateRequest) -> dict:
    """Update selected developer seats within the active workspace."""
    if payload.use_provider_pricing and payload.monthly_seat_cost is not None:
        raise HTTPException(
            status_code=422,
            detail="Cannot set a manual seat fee and automatic provider pricing together",
        )
    if (
        payload.team_name is None
        and payload.monthly_seat_cost is None
        and not payload.use_provider_pricing
        and payload.is_licensed is None
    ):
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
        use_provider_pricing=bool(payload.use_provider_pricing),
        is_licensed=payload.is_licensed,
        actor=get_current_actor(request),
    )
    if changed is None:
        raise HTTPException(status_code=404, detail="One or more selected developer seats were not found")
    return {"updated": changed, "selected": len(ids)}


class ToolEventRow(BaseModel):
    occurred_at: datetime
    user_identifier: str
    team_name: str
    agent_type: str
    success: bool | None
    decision: str | None
    duration_ms: int


class ToolEventPage(BaseModel):
    events: list[ToolEventRow]
    has_more: bool


@router.get("/tool-events", response_model=ToolEventPage)
async def get_tool_events(
    request: Request,
    tool_name: Annotated[str, Query(min_length=1, max_length=256)],
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None, max_length=5000),
    agent: str | None = Query(None, max_length=1500),
    user_identifier: str | None = Query(None, min_length=1, max_length=512),
    team_name: str | None = Query(None, min_length=1, max_length=512),
    agent_type: str | None = Query(None, min_length=1, max_length=120),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    outcome: ToolEventOutcome = "all",
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1_000_000),
) -> dict:
    """List execution metadata for one tool and outcome in the selected workspace and report window."""
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_tool_events(
        org_id,
        tool_name,
        days=days,
        team=team,
        agent=agent,
        user_identifier=user_identifier,
        team_name=team_name,
        agent_type=agent_type,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
        outcome=outcome,
        limit=limit,
        offset=offset,
    )


@router.get("/tools/{tool_name:path}")
async def get_tool_detail(
    request: Request,
    tool_name: Annotated[str, Path(min_length=1, max_length=256)],
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None, max_length=1500),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_tool_detail(
        org_id,
        tool_name=tool_name,
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
    )


@router.get("/models/{model_name:path}")
async def get_model_detail(
    request: Request,
    model_name: Annotated[str, Path(min_length=1, max_length=256)],
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None, max_length=1500),
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_model_detail(
        org_id,
        model_name=model_name,
        days=days,
        team=team or None,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
    )


@router.get("/clients/{agent_type}/{client_version:path}")
async def get_client_version_detail(
    request: Request,
    agent_type: Annotated[str, Path(min_length=1, max_length=64)],
    client_version: Annotated[str, Path(min_length=1, max_length=128)],
    days: int = Query(30, ge=1, le=365),
    team: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_client_version_detail(
        org_id,
        agent_type=agent_type,
        client_version=client_version,
        days=days,
        team=team or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
    )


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
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_user_events(
        org_id,
        user_identifier=user_identifier,
        days=days,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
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
    dormant_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    agent: str | None = Query(None, max_length=1500),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    effective_dormant_days = (
        dormant_days
        if dormant_days is not None
        else int(preferences.get("default_dormant_days") or 14)
    )
    detail = await repo.get_user_detail(
        org_id,
        user_identifier=user_identifier,
        days=days,
        dormant_days=effective_dormant_days,
        agent=agent or None,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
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
    if payload.use_provider_pricing and "monthly_seat_cost" in fields and payload.monthly_seat_cost is not None:
        raise HTTPException(
            status_code=422,
            detail="Cannot set a manual seat fee and automatic provider pricing together",
        )
    repo, org_id, preferences = await _report_scope(request, None, None)
    profile = await repo.update_user_profile(
        org_id,
        dormant_days=int(preferences.get("default_dormant_days") or 14),
        user_identifier=user_identifier,
        display_name=payload.display_name,
        display_name_set="display_name" in fields,
        team_name=payload.team_name,
        team_name_set="team_name" in fields,
        monthly_seat_cost=payload.monthly_seat_cost,
        monthly_seat_cost_set="monthly_seat_cost" in fields,
        use_provider_pricing=bool(payload.use_provider_pricing),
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
    keys = (
        await repo.list_ingest_keys(org_id)
        if getattr(request.state, "dashboard_role", None) == "admin"
        else []
    )
    async with tenant_connection(request.app.state.pool, org_id) as conn:
        org = await conn.fetchrow(
            """
            SELECT name, enabled_agents, onboarding_completed, privacy_mode, content_retention_days
            FROM organizations
            WHERE id = $1
            """,
            org_id,
        )
        observed_rows = await conn.fetch(
            "SELECT DISTINCT agent_type FROM daily_user_stats WHERE org_id = $1 ORDER BY agent_type",
            org_id,
        )
    enabled_agents = (
        list(org["enabled_agents"]) if org and org["enabled_agents"] else ["claude_code"]
    )
    onboarding_completed = bool(org["onboarding_completed"]) if org else False
    privacy_mode = (
        org["privacy_mode"]
        if org and "privacy_mode" in org and org["privacy_mode"] in ("privacy_first", "full_capture")
        else "privacy_first"
    )
    content_retention_days = (
        int(org["content_retention_days"])
        if org and "content_retention_days" in org and org["content_retention_days"] is not None
        else 14
    )
    return {
        "org_name": org["name"] if org else settings.default_org_name,
        "public_url": settings.public_url.rstrip("/"),
        "enabled_agents": enabled_agents,
        "onboarding_completed": onboarding_completed,
        "privacy_mode": privacy_mode,
        "content_retention_days": content_retention_days,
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

    privacy_changed = False
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        prev_org = await conn.fetchrow(
            """
            SELECT enabled_agents, onboarding_completed, privacy_mode, content_retention_days
            FROM organizations
            WHERE id = $1
            FOR UPDATE
            """,
            org_id,
        )
        prev_agents = (
            list(prev_org["enabled_agents"])
            if prev_org and prev_org["enabled_agents"]
            else ["claude_code"]
        )
        prev_onboarded = bool(prev_org["onboarding_completed"]) if prev_org else False
        prev_privacy = (
            prev_org["privacy_mode"]
            if prev_org and "privacy_mode" in prev_org and prev_org["privacy_mode"] in ("privacy_first", "full_capture")
            else "privacy_first"
        )
        prev_retention = (
            int(prev_org["content_retention_days"])
            if prev_org and "content_retention_days" in prev_org and prev_org["content_retention_days"] is not None
            else 14
        )

        target_onboarded = (
            prev_onboarded if payload.onboarding_completed is None else payload.onboarding_completed
        )
        target_privacy = payload.privacy_mode or prev_privacy
        target_retention = (
            payload.content_retention_days
            if payload.content_retention_days is not None
            else prev_retention
        )

        row = await conn.fetchrow(
            """
            UPDATE organizations
            SET enabled_agents = $2,
                onboarding_completed = $3,
                privacy_mode = $4,
                content_retention_days = $5
            WHERE id = $1
            RETURNING enabled_agents, onboarding_completed, privacy_mode, content_retention_days
            """,
            org_id,
            cleaned,
            target_onboarded,
            target_privacy,
            target_retention,
        )

        new_agents = list(row["enabled_agents"]) if row else cleaned
        new_onboarded = bool(row["onboarding_completed"]) if row else target_onboarded
        new_privacy = (
            str(row["privacy_mode"])
            if row and "privacy_mode" in row
            else target_privacy
        )
        new_retention = (
            int(row["content_retention_days"])
            if row and "content_retention_days" in row and row["content_retention_days"] is not None
            else target_retention
        )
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

        privacy_changes: dict[str, dict[str, object]] = {}
        if prev_privacy != new_privacy:
            privacy_changes["privacy_mode"] = {"from": prev_privacy, "to": new_privacy}
        if prev_retention != new_retention:
            privacy_changes["content_retention_days"] = {
                "from": prev_retention,
                "to": new_retention,
            }
        if privacy_changes:
            privacy_changed = True
            await repo.record_audit_log(
                org_id=org_id,
                actor=actor,
                category="system",
                action="privacy.updated",
                entity_type="organization",
                entity_id=str(org_id),
                summary=(
                    f'Updated telemetry privacy: mode "{new_privacy}"'
                    f" ({new_retention}d retention)"
                ),
                changes=privacy_changes,
                connection=conn,
            )

    if privacy_changed:
        key_cache = getattr(request.app.state, "key_cache", None)
        if key_cache is not None and hasattr(key_cache, "invalidate"):
            key_cache.invalidate()

    return {
        "enabled_agents": new_agents,
        "onboarding_completed": new_onboarded,
        "privacy_mode": new_privacy,
        "content_retention_days": new_retention,
    }


@router.get("/content-captures")
async def get_content_captures(
    request: Request,
    days: int = Query(14, ge=1, le=365),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    provider: str | None = Query(None, max_length=256),
    team: str | None = Query(None, max_length=256),
    capture_type: Literal["prompt", "response", "tool_call", "exchange"] | None = Query(None),
    search: str | None = Query(None, max_length=200),
    user_identifier: str | None = Query(None, max_length=255),
    session_id: str | None = Query(None, max_length=255),
    limit: int = Query(100, ge=0, le=200, description="Use 0 to return the report without individual captures."),
    offset: int = Query(0, ge=0, le=100000),
) -> dict:
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_content_captures(
        org_id=org_id,
        days=days,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
        provider=provider,
        team=team,
        capture_type=capture_type,
        search=search,
        user_identifier=user_identifier,
        session_id=session_id,
        limit=limit,
        offset=offset,
    )


@router.delete("/content-captures")
async def purge_content_captures(request: Request) -> dict:
    org_id = _get_org_id(request)
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        # Take the same policy lock as the writer before deleting. Separate statements
        # let the DELETE see a capture transaction that committed while we waited.
        await conn.execute(
            "UPDATE organizations SET capture_generation = capture_generation + 1 WHERE id = $1",
            org_id,
        )
        deleted = int(
            await conn.fetchval(
                """
                WITH del AS (
                    DELETE FROM content_captures WHERE org_id = $1 RETURNING 1
                )
                SELECT COUNT(*) FROM del
                """,
                org_id,
            )
            or 0
        )
        await repo.record_audit_log(
            org_id=org_id,
            actor=get_current_actor(request),
            category="system",
            action="content_captures.purged",
            entity_type="content_captures",
            entity_id=str(org_id),
            summary=f"Purged {deleted} stored captures and invalidated queued captures",
            changes={"deleted_count": {"from": deleted, "to": 0}} if deleted else None,
            connection=conn,
        )
    if key_cache := getattr(request.app.state, "key_cache", None):
        key_cache.invalidate()
    return {"deleted": deleted}


def _resolve_display_currency(preferences: dict[str, Any]) -> str:
    currency = str(preferences.get("display_currency", "auto"))
    if currency == "auto":
        return "AUD" if str(preferences.get("timezone", "")).startswith("Australia/") else "USD"
    return currency if currency in SUPPORTED_DISPLAY_CURRENCIES else "USD"


async def _settings_with_exchange_rate(result: dict) -> dict:
    active_currency = _resolve_display_currency(result["settings"])
    rate = (
        await get_display_exchange_rate(active_currency)
        if active_currency != "USD"
        else None
    )
    return {**result, "display_exchange_rate": rate}


@router.get("/exports/catalog")
async def get_report_export_catalog(request: Request) -> ReportExportCatalog:
    return report_export_catalog(is_admin=request.state.dashboard_role == "admin")


@router.post("/exports")
async def export_reports(request: Request, payload: ReportExportRequest) -> Response:
    if request.state.dashboard_role != "admin" and not ADMIN_ONLY_REPORT_SECTIONS.isdisjoint(payload.sections):
        raise HTTPException(status_code=403, detail="Administrator access required for the selected reports")
    if "developer" in payload.sections and not payload.developer_id:
        raise HTTPException(status_code=422, detail="Select a developer to export their report")
    try:
        async with asyncio.timeout(45):
            repo, org_id, preferences = await _report_scope(request, payload.start_date, payload.end_date)
            archive = await build_report_archive(repo, org_id, payload, preferences)
    except DeveloperReportNotFound as exc:
        raise HTTPException(status_code=404, detail="Developer not found") from exc
    except ReportExportTooLarge as exc:
        raise HTTPException(status_code=413, detail="Report is too large; narrow its scope") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Report took too long; narrow its scope") from exc
    if telemetry := _get_usage_telemetry(request):
        telemetry.record_export(
            is_demo=org_id == getattr(request.app.state, "demo_org_id", None)
        )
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


_ProviderWindow = tuple[datetime, datetime]


async def _provider_window(
    request: Request, days: int | None, start_date: date | None, end_date: date | None,
) -> _ProviderWindow | None:
    if days is None and start_date is None and end_date is None:
        return None  # Existing API callers without date filters get retained history.
    _, _, preferences = await _report_scope(request, start_date, end_date)
    _, _, start, end, _ = _resolve_date_window(days or 30, start_date, end_date, preferences["timezone"])
    return start, end


def _provider_time_filter(window: _ProviderWindow | None) -> str:
    return "AND occurred_at >= $3 AND occurred_at < $4" if window else ""


async def _load_provider_telemetry(
    conn: asyncpg.Connection, org_id: UUID, agent_id: str | None = None, window: _ProviderWindow | None = None,
) -> dict:
    """Read grouped coverage in the selected window plus retained receiver diagnostics."""
    bounds = _provider_time_filter(window)
    scoped_args = (org_id, agent_id, *(window or ()))
    api_stats = await conn.fetch(
        f"""
        SELECT agent_type,
            COUNT(*) FILTER (WHERE event_type = 'api_request') AS api_requests,
            COUNT(*) FILTER (WHERE event_type = 'api_error') AS api_errors,
            COUNT(*) FILTER (WHERE cache_read_tokens > 0) AS cache_events,
            COUNT(*) FILTER (WHERE event_type = 'api_request') AS cost_requests,
            COUNT(*) FILTER (WHERE event_type = 'api_request' AND cost_source = 'reported') AS reported_cost_count,
            COUNT(*) FILTER (WHERE event_type = 'api_request' AND cost_source = 'estimated') AS estimated_cost_count,
            COUNT(*) FILTER (WHERE event_type = 'api_request' AND cost_source = 'subscription') AS subscription_cost_count,
            COUNT(*) FILTER (
                WHERE event_type = 'api_request' AND cost_source IS NULL AND cost_usd > 0
            ) AS historical_cost_count,
            COUNT(*) FILTER (
                WHERE cost_source IN ('reported', 'estimated') OR cost_usd > 0
            ) AS cost_events,
            COALESCE(SUM(input_tokens::bigint + output_tokens + cache_read_tokens + cache_creation_tokens), 0) AS total_tokens,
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
        WHERE org_id = $1 AND ($2::text IS NULL OR agent_type = $2) {bounds}
        GROUP BY agent_type
        """,
        *scoped_args,
    )
    tool_stats = await conn.fetch(
        f"""
        SELECT agent_type, COUNT(*) AS tool_calls, MAX(occurred_at) AS last_tool_at
        FROM tool_events
        WHERE org_id = $1 AND ($2::text IS NULL OR agent_type = $2) {bounds}
        GROUP BY agent_type
        """,
        *scoped_args,
    )
    metric_rows = await conn.fetch(
        f"""
        SELECT agent_type, metric_name, COUNT(*) AS cnt, MAX(occurred_at) AS last_at
        FROM activity_metrics
        WHERE org_id = $1 AND ($2::text IS NULL OR agent_type = $2) {bounds}
        GROUP BY agent_type, metric_name
        """,
        *scoped_args,
    )
    schema_rows = await conn.fetch(
        """
        SELECT agent_type, signal, CASE WHEN item_name = ANY($3::text[]) THEN item_name ELSE 'other' END AS item_name,
               temporality, status, unit, point_kind,
               SUM(seen_count)::bigint AS observations, MAX(last_seen_at) AS last_seen_at
        FROM otlp_schema_observations
        WHERE org_id = $1 AND ($2::text IS NULL OR agent_type = $2)
        GROUP BY 1, 2, 3, 4, 5, 6, 7
        ORDER BY last_seen_at DESC, signal, item_name, status
        """,
        org_id, agent_id, sorted(SCHEMA_OBSERVED_NAMES),
    )
    exporter = await conn.fetch(
        f"""
        SELECT agent_type, COUNT(*) AS points, COUNT(DISTINCT source_metric) AS instruments, MAX(occurred_at) AS last_seen_at
        FROM genai_metric_points WHERE org_id = $1 AND ($2::text IS NULL OR agent_type = $2) {bounds}
        GROUP BY agent_type
        """,
        *scoped_args,
    )
    telemetry = {
        provider_id: {"api": {}, "tools": {}, "activity": {}, "exporter": {}, "schema": []}
        for provider_id in (*PROVIDER_SPECS, "unknown")
    }
    for kind, rows in (("api", api_stats), ("tools", tool_stats), ("exporter", exporter)):
        for row in rows:
            if row["agent_type"] in telemetry:
                telemetry[row["agent_type"]][kind] = {key: value for key, value in dict(row).items() if key != "agent_type"}
    for row in metric_rows:
        if row["agent_type"] in telemetry:
            telemetry[row["agent_type"]]["activity"][row["metric_name"]] = row
    for row in schema_rows:
        if row["agent_type"] in telemetry:
            telemetry[row["agent_type"]]["schema"].append({key: value for key, value in dict(row).items() if key != "agent_type"})
    return telemetry


def _last_provider_event(telemetry: dict) -> datetime | None:
    return max(
        filter(None, (
            telemetry["api"].get("last_seen_at"),
            telemetry["tools"].get("last_tool_at"),
            telemetry["exporter"].get("last_seen_at"),
            *(row["last_at"] for row in telemetry["activity"].values()),
        )),
        default=None,
    )


async def _retained_provider_activity(
    conn: asyncpg.Connection, org_id: UUID, agent_id: str | None = None,
) -> dict[str, datetime]:
    rows = await conn.fetch(
        """
        WITH agents AS (SELECT unnest($2::text[]) AS agent_type),
        activity AS (
            SELECT agent_type, MAX(occurred_at) AS last_at
            FROM activity_metrics WHERE org_id = $1 AND agent_type = ANY($2::text[])
            GROUP BY agent_type
        ), exporter AS (
            SELECT agent_type, MAX(occurred_at) AS last_at
            FROM genai_metric_points WHERE org_id = $1 AND agent_type = ANY($2::text[])
            GROUP BY agent_type
        )
        SELECT a.agent_type, GREATEST(activity.last_at, exporter.last_at, (
            SELECT occurred_at FROM api_events
            WHERE org_id = $1 AND agent_type = a.agent_type ORDER BY occurred_at DESC LIMIT 1
        ), (
            SELECT occurred_at FROM tool_events
            WHERE org_id = $1 AND agent_type = a.agent_type ORDER BY occurred_at DESC LIMIT 1
        )) AS last_at
        FROM agents a LEFT JOIN activity USING (agent_type) LEFT JOIN exporter USING (agent_type)
        """,
        org_id,
        [agent_id] if agent_id else list(PROVIDER_SPECS),
    )
    return {row["agent_type"]: row["last_at"] for row in rows if row["last_at"] is not None}



def _provider_signals(spec: dict, telemetry: dict) -> list[dict]:
    api_stats, tool_stats, metrics_by_name = telemetry["api"], telemetry["tools"], telemetry["activity"]

    def _signal_live(capture_key: str, support: str) -> tuple[str, int, str | None]:
        if support == "unsupported":
            return "unsupported", 0, None
        if capture_key == "api_requests":
            cnt = int(api_stats.get("api_requests") or 0)
            ts = api_stats.get("last_request_at")
        elif capture_key == "api_errors":
            cnt = int(api_stats.get("api_errors") or 0)
            ts = api_stats.get("last_error_at")
        elif capture_key == "cache_read":
            cnt = int(api_stats.get("cache_events") or 0)
            ts = api_stats.get("last_cache_at")
        elif capture_key == "cost":
            cnt = int(api_stats.get("cost_events") or 0)
            ts = api_stats.get("last_cost_at")
        elif capture_key == "tool_calls":
            cnt = int(tool_stats.get("tool_calls") or 0)
            ts = tool_stats.get("last_tool_at")
        elif capture_key == "sessions":
            m = metrics_by_name.get("sessions")
            cnt = int(m["cnt"]) if m else int(api_stats.get("distinct_sessions") or 0)
            ts = m["last_at"] if m else api_stats.get("last_seen_at")
        elif capture_key == "active_time":
            m = metrics_by_name.get("active_time_sec")
            cnt = int(m["cnt"]) if m else 0
            ts = m["last_at"] if m else None
        elif capture_key == "active_time_or_loc":
            activity = [metrics_by_name[key] for key in ("active_time_sec", "loc_added", "loc_removed")
                        if key in metrics_by_name]
            cnt = sum(row["cnt"] for row in activity)
            ts = max((row["last_at"] for row in activity), default=None)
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
    return enriched_signals


def _provider_exporter(telemetry: dict) -> dict:
    return {"points": 0, "instruments": 0, "last_seen_at": None, **telemetry["exporter"]}


@router.get("/providers/overview")
async def get_provider_overview(
    request: Request,
    days: Annotated[int | None, Query(ge=1, le=365)] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    window = await _provider_window(request, days, start_date, end_date)
    org_id = _get_org_id(request)
    async with tenant_connection(request.app.state.pool, org_id) as conn:
        enabled = await conn.fetchval("SELECT enabled_agents FROM organizations WHERE id = $1", org_id)
        telemetry = await _load_provider_telemetry(conn, org_id, window=window)
        retained = await _retained_provider_activity(conn, org_id) if window else {}
    enabled_agents = set(enabled or [])
    providers = []
    for agent_id, spec in PROVIDER_SPECS.items():
        scoped_last_seen = _last_provider_event(telemetry[agent_id])
        providers.append({
            "id": agent_id,
            "name": spec["name"],
            "enabled": agent_id in enabled_agents,
            "transport": spec["transport"],
            "endpoints": spec["endpoints"],
            "signals": _provider_signals(spec, telemetry[agent_id]),
            "exporter": _provider_exporter(telemetry[agent_id]),
            "schema_observations": telemetry[agent_id]["schema"],
            "last_seen_at": retained.get(agent_id) or scoped_last_seen,
            "last_seen_in_range_at": scoped_last_seen,
        })
    return {
        "metrics": registered_otlp_metrics(),
        "unattributed_observations": telemetry["unknown"]["schema"],
        "providers": providers,
        "collector_health": await _get_repo(request).get_collector_health(org_id, window=window),
    }


@router.get("/providers/{agent_id}")
async def get_provider_detail(
    request: Request,
    agent_id: str,
    days: Annotated[int | None, Query(ge=1, le=365)] = None,
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    if agent_id not in PROVIDER_SPECS:
        raise HTTPException(status_code=404, detail="Unknown provider")

    org_id = _get_org_id(request)
    spec = PROVIDER_SPECS[agent_id]
    window = await _provider_window(request, days, start_date, end_date)
    bounds = _provider_time_filter(window)
    scoped_args = (org_id, agent_id, *(window or ()))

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
        model_rows = await conn.fetch(
            f"""
            SELECT model, COUNT(*) AS requests
            FROM api_events
            WHERE org_id = $1 AND agent_type = $2 AND event_type = 'api_request' {bounds}
            GROUP BY model
            ORDER BY requests DESC
            LIMIT 10
            """,
            *scoped_args,
        )
        surface_rows = await conn.fetch(
            f"""
            SELECT client_surface,
                COUNT(*) FILTER (WHERE event_type = 'api_request') AS requests,
                COUNT(*) FILTER (WHERE event_type = 'api_request' AND input_tokens::bigint + output_tokens
                                 + cache_read_tokens + cache_creation_tokens + reasoning_tokens > 0) AS with_tokens,
                COUNT(*) FILTER (WHERE event_type = 'api_request' AND cache_read_tokens > 0) AS with_cache,
                MAX(occurred_at) FILTER (WHERE event_type = 'api_request') AS last_request_at
            FROM api_events
            WHERE org_id = $1 AND agent_type = $2 {bounds}
            GROUP BY client_surface
            ORDER BY client_surface
            """,
            *scoped_args,
        )
        telemetry = (await _load_provider_telemetry(conn, org_id, agent_id, window))[agent_id]
        retained = await _retained_provider_activity(conn, org_id, agent_id) if window else {}

    api_stats, tool_stats = telemetry["api"], telemetry["tools"]
    exporter = _provider_exporter(telemetry)

    is_enabled = bool(org and agent_id in (org["enabled_agents"] or []))
    first_seen = api_stats.get("first_seen_at")
    scoped_last_seen = _last_provider_event(telemetry)
    last_seen = retained.get(agent_id) or scoped_last_seen
    enabled_since = (
        (audit_added["enabled_at"] if audit_added and audit_added["enabled_at"] else None)
        or (first_seen if window is None else None)
        or (org["created_at"] if org and is_enabled else None)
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
        "last_seen_in_range_at": scoped_last_seen,
        "stats": {
            "active_seats": int(api_stats.get("active_seats") or 0),
            "requests": int(api_stats.get("api_requests") or 0),
            "errors": int(api_stats.get("api_errors") or 0),
            "tool_calls": int(tool_stats.get("tool_calls") or 0),
            "total_tokens": int(api_stats.get("total_tokens") or 0),
            "total_cost_usd": float(api_stats.get("total_cost_usd") or 0),
            "cost_coverage": cost_coverage(api_stats),
            "models_seen": [
                {"model": r["model"], "requests": int(r["requests"])} for r in model_rows
            ],
            "surfaces_seen": [r["client_surface"] for r in surface_rows],
        },
        "signals": _provider_signals(spec, telemetry),
        "request_surfaces": [dict(row) for row in surface_rows if row["requests"]],
        "exporter": exporter,
        "schema_observations": telemetry["schema"],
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

    if telemetry := _get_usage_telemetry(request):
        telemetry.notify_milestone(
            "first_ingest_key_created",
            is_demo=org_id == getattr(request.app.state, "demo_org_id", None),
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


class UpdateUsageTelemetryRequest(BaseModel):
    enabled: bool | None = None
    dismiss_prompt: bool = False


def _get_usage_telemetry(request: Request) -> UsageTelemetryClient | None:
    client = getattr(request.app.state, "usage_telemetry", None)
    if client is not None:
        return client
    pool = getattr(request.app.state, "pool", None)
    if pool is None:
        return None
    return UsageTelemetryClient(
        pool,
        demo_org_id=getattr(request.app.state, "demo_org_id", None),
    )


def _is_operator_health_context(request: Request) -> bool:
    """Return True when the caller is authorized to view instance-wide runtime metrics."""
    principal = get_current_principal(request)
    if settings.auth_mode == "none" or (principal is not None and principal.auth_method == "password"):
        return True
    operator_emails = {
        email.strip().lower()
        for email in settings.operator_emails.split(",")
        if email.strip()
    }
    return principal is not None and (principal.email or "").lower() in operator_emails


@router.get("/system/health")
async def get_system_health(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> dict:
    org_id = _get_org_id(request)
    is_demo = org_id == getattr(request.app.state, "demo_org_id", None)
    operator_context = not is_demo and _is_operator_health_context(request)
    instance_org_id = request.app.state.default_org_id if operator_context else None
    repo, _, preferences = await _report_scope(request, start_date, end_date, settings_org_id=instance_org_id)
    if is_demo:
        from metis.demo import demo_runtime_snapshot

        runtime = demo_runtime_snapshot()
    elif operator_context:
        worker = getattr(request.app.state, "ingest_worker", None)
        runtime = await collect_live_runtime(request.app.state.pool, worker)
    else:
        runtime = await collect_workspace_runtime(request.app.state.pool)

    is_operator = is_demo or operator_context
    return await repo.get_platform_health(
        org_id,
        days=days,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
        runtime=runtime,
        instance_org_id=instance_org_id,
        include_snapshots=is_operator,
        include_dlq_internals=is_operator,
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


@router.get("/system/telemetry")
async def get_usage_telemetry_status(request: Request) -> dict:
    org_id = _get_org_id(request)
    is_demo = org_id == getattr(request.app.state, "demo_org_id", None)
    if is_demo or not _is_operator_health_context(request):
        return {
            "can_manage": False,
            "effective_enabled": False,
            "ui_override": None,
            "env_locked": False,
            "env_locked_reason": None,
            "prompt_dismissed": True,
            "show_notice_banner": False,
            "instance_id": None,
            "installed_at": None,
            "last_heartbeat_at": None,
            "milestones_sent": [],
            "endpoint_configured": False,
        }
    telemetry = _get_usage_telemetry(request)
    if telemetry is None:
        raise HTTPException(status_code=503, detail="Usage telemetry unavailable")
    return await telemetry.get_state()


@router.put("/system/telemetry")
async def update_usage_telemetry_status(
    request: Request,
    payload: UpdateUsageTelemetryRequest,
) -> dict:
    org_id = _get_org_id(request)
    if org_id == getattr(request.app.state, "demo_org_id", None):
        raise HTTPException(status_code=403, detail="Demo telemetry settings are read-only")
    if not _is_operator_health_context(request):
        raise HTTPException(status_code=403, detail="Operator access required")

    telemetry = _get_usage_telemetry(request)
    if telemetry is None:
        raise HTTPException(status_code=503, detail="Usage telemetry unavailable")
    try:
        updated, prev_effective, new_effective = await telemetry.update_preference(
            enabled=payload.enabled,
            dismiss_prompt=payload.dismiss_prompt,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if prev_effective != new_effective:
        repo = _get_repo(request)
        state_label = "enabled" if new_effective else "disabled"
        await repo.record_audit_log(
            org_id=org_id,
            actor=get_current_actor(request),
            category="system",
            action="telemetry.updated",
            entity_type="instance_telemetry",
            entity_id="instance",
            summary=f"Anonymous usage telemetry {state_label}",
            changes={"usage_telemetry_enabled": {"from": prev_effective, "to": new_effective}},
        )
        if new_effective:
            telemetry.notify_milestone("instance_installed")

    return updated


@router.get("/system/telemetry-preview")
async def get_usage_telemetry_preview(request: Request) -> dict:
    org_id = _get_org_id(request)
    if org_id == getattr(request.app.state, "demo_org_id", None):
        raise HTTPException(status_code=403, detail="Demo telemetry preview is unavailable")
    if not _is_operator_health_context(request):
        raise HTTPException(status_code=403, detail="Operator access required")

    telemetry = _get_usage_telemetry(request)
    if telemetry is None:
        raise HTTPException(status_code=503, detail="Usage telemetry unavailable")
    state = await telemetry.get_state()
    payload = await telemetry.build_heartbeat_payload(
        instance_id=state["instance_id"],
        redact_api_key=True,
    )
    return {
        "endpoint": settings.metis_telemetry_endpoint,
        "payload": payload,
    }


@router.get("/changes")
async def get_changes(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
    category: str | None = Query(None, max_length=48),
    actor: str | None = Query(None, max_length=120),
    entity_type: str | None = Query(None, max_length=64),
    entity_id: str | None = Query(None, max_length=512),
    search: str | None = Query(None, max_length=512),
    sort_by: Literal["occurred_at", "actor", "category", "action"] = Query("occurred_at"),
    sort_dir: Literal["asc", "desc"] = Query("desc"),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0, le=100000),
) -> dict:
    repo, org_id, preferences = await _report_scope(request, start_date, end_date)
    return await repo.get_audit_logs(
        org_id,
        days=days,
        start_date=start_date,
        end_date=end_date,
        timezone=preferences["timezone"],
        category=category or None,
        actor=actor or None,
        entity_type=(entity_type.strip() or None) if entity_type else None,
        entity_id=(entity_id.strip() or None) if entity_id else None,
        search=search or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
        limit=limit,
        offset=offset,
    )


class ModelPricingRequest(BaseModel):
    agent_type: str = Field(min_length=1, max_length=40)
    model_pattern: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9%][A-Za-z0-9._:/+@%-]*$")
    input_per_1m: Decimal = Field(ge=0, le=10000, decimal_places=4)
    output_per_1m: Decimal = Field(ge=0, le=10000, decimal_places=4)
    cache_write_per_1m: Decimal = Field(ge=0, le=10000, decimal_places=4)
    cache_read_per_1m: Decimal = Field(ge=0, le=10000, decimal_places=4)
    billing_mode: Literal["per_token", "subscription"] = "per_token"
    replacement_model: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/+@-]*$")

    @field_validator("agent_type")
    @classmethod
    def _known_agent(cls, value: str) -> str:
        if value not in VALID_AGENTS:
            raise ValueError("Unknown coding agent")
        return value

    @field_validator("model_pattern")
    @classmethod
    def _valid_model_pattern(cls, value: str) -> str:
        if "%" not in value:
            if not value[0].isalnum():
                raise ValueError("Model ID must start with a letter or digit")
            return value
        if "%%" in value:
            raise ValueError("Wildcard pattern cannot contain consecutive '%' characters")
        if value.count("%") > 2:
            raise ValueError("Wildcard pattern may include at most two '%' wildcards")
        if not value[0].isalnum() and not value.startswith("%"):
            raise ValueError("Model pattern must start with a letter, digit, or '%'")
        literal = value.replace("%", "")
        if sum(ch.isalnum() for ch in literal) < 2:
            raise ValueError("Wildcard pattern must include at least two alphanumeric characters")
        return value


class ProviderSubscriptionRequest(BaseModel):
    agent_type: str = Field(min_length=1, max_length=40)
    plan_name: str = Field(default="", max_length=120)
    seat_cost_usd: Decimal = Field(ge=0, le=Decimal("99999999.99"), decimal_places=2)
    billing_cycle: Literal["monthly", "annual"] = "monthly"
    included_all_models: bool = True

    @field_validator("agent_type")
    @classmethod
    def _known_agent(cls, value: str) -> str:
        if value not in VALID_AGENTS:
            raise ValueError("Unknown coding agent")
        return value

    @field_validator("plan_name")
    @classmethod
    def _clean_plan_name(cls, value: str) -> str:
        return value.strip()


@router.get("/pricing")
async def get_model_pricing(request: Request) -> dict:
    repo = _get_repo(request)
    return await repo.get_model_pricing_overview(_get_org_id(request))


def _pricing_write_org(request: Request) -> UUID:
    org_id = _get_org_id(request)
    if org_id == getattr(request.app.state, "demo_org_id", None):
        raise HTTPException(status_code=403, detail="Demo pricing is read-only")
    return org_id


@router.post("/report-import/{dataset}", openapi_extra={
    "requestBody": {"required": True, "content": {"application/json": {
        "schema": {"type": "array", "items": {"type": "object"}, "minItems": 1, "maxItems": 2000},
        "example": [{"day": "2026-11-01", "source": "openrouter", "unit": "USD", "amount": "0.42"}],
    }}},
})
async def import_provider_report(request: Request, dataset: ImportDataset) -> Response:
    """Import normalized billing, adoption, or delivery records (JSON or CSV) for this workspace."""
    org_id = _get_org_id(request)
    if org_id == getattr(request.app.state, "demo_org_id", None):
        raise HTTPException(status_code=403, detail="Demo reports are read-only")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="Report file exceeds 1 MiB")
        body.extend(chunk)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    content_format = "csv" if content_type in ("text/csv", "application/csv") else "json"
    try:
        rows = parse_report_import(dataset, bytes(body), org_id, content_format=content_format)
    except ReportImportValidationError as exc:
        return JSONResponse(
            status_code=422,
            content={"detail": exc.detail, "errors": [e.to_dict() for e in exc.errors]},
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid report rows for this dataset") from exc
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        try:
            changed = await store_report_import(conn, org_id, dataset, rows)
        except ReportImportValidationError as exc:
            return JSONResponse(
                status_code=422,
                content={"detail": exc.detail, "errors": [e.to_dict() for e in exc.errors]},
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Use an existing team name or leave the team empty") from exc
        if changed:
            await _get_repo(request).record_audit_log(
                org_id=org_id, actor=get_current_actor(request), category="budget" if dataset == "billing" else "system",
                action="report.imported", entity_type="report", entity_id=dataset,
                summary=f"Imported {changed} {dataset} report records", connection=conn,
            )
    is_demo = org_id == getattr(request.app.state, "demo_org_id", None)
    if telemetry := _get_usage_telemetry(request):
        telemetry.record_report_import(is_demo=is_demo)
        if changed:
            telemetry.notify_milestone("first_report_imported", is_demo=is_demo)
    return JSONResponse({"processed": len(rows), "changed": changed})


@router.get("/report-import/{dataset}")
async def get_provider_report_summary(request: Request, dataset: ImportDataset) -> dict[str, Any]:
    """Return imported batch summaries grouped by day, source, provider, and team."""
    org_id = _get_org_id(request)
    async with tenant_connection(request.app.state.pool, org_id) as conn:
        return await get_report_import_summary(conn, org_id, dataset)


@router.delete("/report-import/{dataset}")
async def delete_provider_report_import(
    request: Request,
    dataset: ImportDataset,
    day: Annotated[date | None, Query()] = None,
    source: str | None = Query(None, max_length=64),
    kind: Literal["pull_request", "deployment"] | None = Query(None),
    agent_type: str | None = Query(None, max_length=40),
    team_name: str | None = Query(None, max_length=120),
) -> dict[str, int]:
    """Delete imported report records for this workspace, optionally scoped by day, source, or team."""
    org_id = _get_org_id(request)
    if org_id == getattr(request.app.state, "demo_org_id", None):
        raise HTTPException(status_code=403, detail="Demo reports are read-only")
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        deleted = await delete_report_import(
            conn,
            org_id,
            dataset,
            day=day,
            source=source,
            kind=kind,
            agent_type=agent_type,
            team_name=team_name,
        )
        if deleted:
            scope_parts = []
            if source or kind:
                scope_parts.append(f"source={kind or source}")
            if day is not None:
                scope_parts.append(f"day={day.isoformat()}")
            if agent_type is not None:
                scope_parts.append(f"provider={agent_type or 'unattributed'}")
            if team_name is not None:
                scope_parts.append(f"team={team_name or 'workspace-wide'}")
            scope_suffix = f" ({', '.join(scope_parts)})" if scope_parts else " (all batches)"
            await _get_repo(request).record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="budget" if dataset == "billing" else "system",
                action="report.deleted",
                entity_type="report",
                entity_id=dataset,
                summary=f"Deleted {deleted} {dataset} report records{scope_suffix}",
                changes={"deleted_records": {"from": deleted, "to": 0}},
                connection=conn,
            )
    return {"deleted": deleted}


@router.put("/pricing")
async def upsert_model_pricing(request: Request, payload: ModelPricingRequest) -> dict:
    org_id = _pricing_write_org(request)
    pattern = payload.model_pattern.lower()
    replacement = payload.replacement_model.lower() if payload.replacement_model else None
    if replacement == pattern:
        raise HTTPException(status_code=422, detail="Choose a different replacement model")
    agent = payload.agent_type
    target = f"{agent}/{pattern}"
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        saved, prev = await repo.upsert_model_pricing(
            org_id, agent, pattern,
            input_per_1m=Decimal(0) if payload.billing_mode == "subscription" else payload.input_per_1m,
            output_per_1m=Decimal(0) if payload.billing_mode == "subscription" else payload.output_per_1m,
            cache_write_per_1m=Decimal(0) if payload.billing_mode == "subscription" else payload.cache_write_per_1m,
            cache_read_per_1m=Decimal(0) if payload.billing_mode == "subscription" else payload.cache_read_per_1m,
            billing_mode=payload.billing_mode,
            replacement_model=replacement if payload.billing_mode == "per_token" else None,
            connection=conn,
        )
        changes: dict[str, Any] = {}
        for field in ("input_per_1m", "output_per_1m", "cache_write_per_1m", "cache_read_per_1m", "billing_mode", "replacement_model"):
            old_v = prev[field] if prev else None
            new_v = saved[field]
            if old_v != new_v:
                changes[field] = {"from": old_v, "to": new_v}
        if changes:
            action = "pricing.updated" if prev else "pricing.created"
            summary = (
                f'{"Updated" if prev else "Added"} pricing rule "{target}" ({saved["billing_mode"]})'
            )
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="budget",
                action=action,
                entity_type="model_pricing",
                entity_id=target,
                summary=summary,
                changes=changes,
                connection=conn,
            )

    return saved


@router.put("/pricing/subscriptions")
async def upsert_provider_subscription(
    request: Request, payload: ProviderSubscriptionRequest
) -> dict:
    org_id = _pricing_write_org(request)
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        saved, prev = await repo.upsert_provider_subscription(
            org_id,
            payload.agent_type,
            plan_name=payload.plan_name,
            seat_cost_usd=payload.seat_cost_usd,
            billing_cycle=payload.billing_cycle,
            included_all_models=payload.included_all_models,
            connection=conn,
        )
        changes: dict[str, Any] = {}
        for field in (
            "plan_name",
            "seat_cost_usd",
            "billing_cycle",
            "monthly_seat_cost_usd",
            "included_all_models",
        ):
            old_v = prev[field] if prev else None
            new_v = saved[field]
            if old_v != new_v:
                changes[field] = {"from": old_v, "to": new_v}
        if changes:
            action = "subscription.updated" if prev else "subscription.created"
            cycle_suffix = "/yr" if saved["billing_cycle"] == "annual" else "/mo"
            plan_label = f" ({saved['plan_name']})" if saved["plan_name"] else ""
            summary = (
                f'{"Updated" if prev else "Configured"} subscription for "{payload.agent_type}"'
                f"{plan_label}: ${saved['seat_cost_usd']:.2f}{cycle_suffix}"
            )
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="budget",
                action=action,
                entity_type="provider_subscription",
                entity_id=payload.agent_type,
                summary=summary,
                changes=changes,
                connection=conn,
            )
    return saved


@router.delete("/pricing/subscriptions/{agent_type}")
async def delete_provider_subscription(
    request: Request,
    agent_type: Annotated[str, Path(min_length=1, max_length=40)],
) -> dict:
    org_id = _pricing_write_org(request)
    if agent_type not in VALID_AGENTS:
        raise HTTPException(status_code=404, detail="Provider subscription rule not found")
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        deleted = await repo.delete_provider_subscription(
            org_id, agent_type, connection=conn
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Provider subscription rule not found")
        await repo.record_audit_log(
            org_id=org_id,
            actor=get_current_actor(request),
            category="budget",
            action="subscription.deleted",
            entity_type="provider_subscription",
            entity_id=agent_type,
            summary=f'Removed subscription pricing for "{agent_type}"',
            changes={"agent_type": {"from": agent_type, "to": None}},
            connection=conn,
        )
    return {"deleted": True, "agent_type": agent_type}


@router.delete("/pricing/{model_pattern:path}")
async def delete_model_pricing(request: Request, model_pattern: str, agent_type: str = Query(max_length=40)) -> dict:
    org_id = _pricing_write_org(request)
    pattern = model_pattern.lower()
    target = f"{agent_type}/{pattern}"
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        deleted = await repo.delete_model_pricing(org_id, agent_type, pattern, connection=conn)
        if not deleted:
            raise HTTPException(status_code=404, detail="Pricing rule not found")
        await repo.record_audit_log(
            org_id=org_id,
            actor=get_current_actor(request),
            category="budget",
            action="pricing.deleted",
            entity_type="model_pricing",
            entity_id=target,
            summary=f'Deleted pricing rule "{target}"',
            changes={"model_pattern": {"from": pattern, "to": None}},
            connection=conn,
        )
    return {"deleted": True, "model_pattern": pattern}


@router.post("/pricing/recalculate")
async def recalculate_pricing(request: Request) -> dict:
    org_id = _pricing_write_org(request)
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        counts = await repo.recalculate_historical_costs(org_id, connection=conn)
        if any(counts.values()):
            await repo.record_audit_log(
                org_id=org_id,
                actor=get_current_actor(request),
                category="budget",
                action="pricing.recalculated",
                entity_type="model_pricing",
                entity_id="historical_costs",
                summary=(
                    f"Recalculated historical costs ({counts['events_updated']:,} events, "
                    f"{counts['daily_rows_updated']:,} daily rollups updated)"
                ),
                changes={key: {"from": 0, "to": value} for key, value in counts.items() if value},
                connection=conn,
            )
    return counts


@router.delete("/collectors/{collector_id}")
async def delete_collector(
    request: Request,
    collector_id: Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")],
) -> dict:
    org_id = _get_org_id(request)
    repo = _get_repo(request)
    async with tenant_connection(request.app.state.pool, org_id, transaction=True) as conn:
        deleted = await repo.delete_collector(org_id, collector_id, connection=conn)
        if deleted is None:
            raise HTTPException(status_code=404, detail="Collector not found")
        await repo.record_audit_log(
            org_id=org_id,
            actor=get_current_actor(request),
            category="collector",
            action="collector.removed",
            entity_type="collector",
            entity_id=collector_id,
            summary=(
                f'Removed collector "{collector_id}" '
                f'({deleted["hostname"] or "unknown host"}, {deleted["deployment_mode"]})'
            ),
            changes={
                "hostname": {"from": deleted["hostname"], "to": None},
                "deployment_mode": {"from": deleted["deployment_mode"], "to": None},
            },
            connection=conn,
        )
    return {"deleted": True, "collector_id": collector_id}
