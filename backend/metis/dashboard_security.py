from __future__ import annotations

import asyncio
import ipaddress
from urllib.parse import urlsplit

import asyncpg
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from metis.auth import extract_bearer_token, resolve_dashboard_role
from metis.config import settings
from metis.ingest.router import _client_ip

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_PUBLIC_API = frozenset({
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/auth/status"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/logout"),
    ("GET", "/api/v1/auth/oidc/start"),
    ("GET", "/api/v1/auth/oidc/callback"),
})
_WEBHOOK_API = frozenset({
    ("POST", "/api/v1/billing/webhook"),
})
_VIEWER_API = frozenset({
    "/api/v1/teams", "/api/v1/seats", "/api/v1/spend", "/api/v1/cache", "/api/v1/adoption",
    "/api/v1/deep-insights", "/api/v1/setup", "/api/v1/settings", "/api/v1/workspaces",
    "/api/v1/billing/status", "/api/v1/tool-events",
})
_VIEWER_API_PREFIXES = (
    "/api/v1/users/",
    "/api/v1/providers/",
    "/api/v1/tools/",
    "/api/v1/models/",
    "/api/v1/clients/",
)
_ACCOUNT_API = frozenset({
    ("GET", "/api/v1/workspaces"),
    ("POST", "/api/v1/auth/logout-all"),
    ("POST", "/api/v1/workspaces"),
    ("POST", "/api/v1/workspaces/invitations/accept"),
})
_PROFILE_API = frozenset({
    ("GET", "/api/v1/auth/status"),
    ("GET", "/api/v1/auth/me"),
    ("PATCH", "/api/v1/auth/me"),
})
_PUBLIC_PROBES = frozenset({"/livez", "/healthz", "/readyz/ingest", "/readyz/dashboard"})
_DEVELOPMENT_DOCS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_LOCAL_ORIGINS = tuple(
    f"http://{host}:{port}" for host in ("localhost", "127.0.0.1", "[::1]") for port in (5173, 8000)
)
_SENSITIVE_DOWNLOADS = frozenset({"/api/v1/exports", "/api/v1/seats/import", "/api/v1/pricing/recalculate"})
MAX_CSV_UPLOAD_BYTES = 5 * 1024 * 1024
_MAX_JSON_REQUEST_BYTES = 1024 * 1024
_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)


def dashboard_local_origins() -> tuple[str, ...]:
    if settings.deployment_mode != "local":
        return ()
    public_url = urlsplit(settings.public_url)
    local_origins = _LOCAL_ORIGINS
    if public_url.hostname in _LOOPBACK_HOSTS:
        port = f":{public_url.port}" if public_url.port else ""
        local_origins += tuple(
            f"{public_url.scheme}://{host}{port}" for host in ("localhost", "127.0.0.1", "[::1]")
        )
    return local_origins


def _is_loopback_client(request: Request) -> bool:
    try:
        return ipaddress.ip_address(_client_ip(request)).is_loopback
    except ValueError:
        return False


def _trusted_host(request: Request) -> bool:
    values = request.headers.getlist("host")
    if len(values) != 1:
        return False
    public_url = urlsplit(settings.public_url)
    try:
        authority = urlsplit(f"{public_url.scheme}://{values[0]}")
        if authority.netloc != values[0] or authority.username or authority.password:
            return False
        if settings.deployment_mode == "local" and authority.hostname in _LOOPBACK_HOSTS:
            return True
        default_port = 443 if public_url.scheme == "https" else 80
        return authority.hostname == public_url.hostname and (
            authority.port or default_port
        ) == (public_url.port or default_port)
    except ValueError:
        return False


async def require_dashboard_access(request: Request) -> None:
    if getattr(request.state, "dashboard_access_checked", False):
        return
    await _check_dashboard_access(request)
    request.state.dashboard_access_checked = True


async def _check_dashboard_access(request: Request) -> None:
    path, method = request.url.path, request.method
    if (method, path) in _WEBHOOK_API:
        return
    if extract_bearer_token(request) is not None:
        raise HTTPException(status_code=403, detail="Ingest keys are write-only")

    if method not in _SAFE_METHODS:
        origin = request.headers.getlist("origin")
        allowed_origins = (settings.public_url, *dashboard_local_origins())
        if (origin and (len(origin) != 1 or origin[0] not in allowed_origins)) or (
            request.headers.get("sec-fetch-site") == "cross-site"
        ):
            raise HTTPException(status_code=403, detail="Request origin is not allowed")
        if (
            settings.auth_mode != "none" or origin or "sec-fetch-site" in request.headers
        ) and request.headers.getlist("x-metis-csrf") != ["1"]:
            raise HTTPException(status_code=403, detail="Dashboard CSRF header is required")

    if method == "OPTIONS" or (method, path) in {
        ("GET", "/api/v1/health"),
        ("POST", "/api/v1/auth/login"),
        ("GET", "/api/v1/auth/oidc/start"),
        ("GET", "/api/v1/auth/oidc/callback"),
    }:
        return

    try:
        role = await resolve_dashboard_role(request)
    except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Dashboard authentication is unavailable",
            headers={"Retry-After": "5"},
        ) from exc
    request.state.dashboard_role = role
    route = (method, path)
    if role is None:
        if route in _PUBLIC_API:
            return
        raise HTTPException(status_code=401, detail="Authentication required")

    # The delete handler checks ownership of the workspace in the URL.
    workspace_parent, _, workspace_target = path.rpartition("/")
    account_route = route in _ACCOUNT_API or (
        method == "DELETE" and workspace_parent == "/api/v1/workspaces" and workspace_target
    )
    profile_route = route in _PROFILE_API
    principal = getattr(request.state, "dashboard_principal", None)
    if principal is not None and principal.user_id is not None and not account_route and (
        profile_route or route not in _PUBLIC_API
    ):
        from metis.workspaces import resolve_user_workspace

        try:
            ws_org_id, ws_role = await resolve_user_workspace(request, principal.user_id)
        except HTTPException as exc:
            if not profile_route or exc.status_code not in (403, 404):
                raise
            role = None
        except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Workspace access check is unavailable",
                headers={"Retry-After": "5"},
            ) from exc
        else:
            request.state.resolved_org_id = ws_org_id
            role = "admin" if ws_role in ("owner", "admin") else "viewer"
        request.state.dashboard_role = role

    demo_export = False
    if route in {("GET", "/api/v1/exports/catalog"), ("POST", "/api/v1/exports")}:
        if getattr(request.state, "resolved_org_id", None) is None:
            from metis.analytics.router import _get_org_id

            # Password sessions have no membership lookup. Resolve the exact
            # export target before making the viewer authorization decision.
            request.state.resolved_org_id = _get_org_id(request)
        demo_export = getattr(request.state, "resolved_workspace", None) == "demo"
    viewer_allowed = account_route or profile_route or route in _PUBLIC_API or demo_export or (
        method in _SAFE_METHODS
        and (path in _VIEWER_API or path.startswith(_VIEWER_API_PREFIXES))
    )
    if role != "admin" and not viewer_allowed:
        raise HTTPException(status_code=403, detail="Administrator access required")


class DashboardSecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._heavy_requests = asyncio.BoundedSemaphore(value=4)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        path = scope["path"]
        is_dashboard_api = path.startswith("/api/")

        async def secure_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                if not (settings.deployment_mode == "local" and path in {"/docs", "/redoc"}):
                    headers["Content-Security-Policy"] = _CSP
                if settings.deployment_mode == "shared":
                    headers["Strict-Transport-Security"] = "max-age=31536000"
                if is_dashboard_api or path in ("/setup/install.sh", "/setup/install-collector.ps1"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if (
            path not in _PUBLIC_PROBES
            and not (path == "/metrics" and _is_loopback_client(request))
            and not _trusted_host(request)
        ):
            response = JSONResponse({"detail": "Request host is not allowed"}, status_code=400)
            await response(scope, receive, secure_send)
            return

        if settings.deployment_mode == "shared" and path.rstrip("/") in _DEVELOPMENT_DOCS:
            response = JSONResponse({"detail": "Not found"}, status_code=404)
            await response(scope, receive, secure_send)
            return

        if is_dashboard_api:
            try:
                await require_dashboard_access(request)
            except HTTPException as exc:
                response = JSONResponse({"detail": exc.detail}, exc.status_code, headers=exc.headers)
                await response(scope, receive, secure_send)
                return
            if request.method not in _SAFE_METHODS:
                if (request.method, path) in _WEBHOOK_API:
                    from metis.cloud.billing import check_billing_webhook_rate_limit

                    try:
                        check_billing_webhook_rate_limit(request)
                    except HTTPException as exc:
                        response = JSONResponse(
                            {"detail": exc.detail}, exc.status_code, headers=exc.headers
                        )
                        await response(scope, receive, secure_send)
                        return
                if path in _SENSITIVE_DOWNLOADS:
                    if self._heavy_requests.locked():
                        response = JSONResponse(
                            {"detail": "Too many active reports or uploads"},
                            429,
                            headers={"Retry-After": "5"},
                        )
                        await response(scope, receive, secure_send)
                        return
                    async with self._heavy_requests:
                        await self._bounded_body(scope, receive, secure_send, request)
                    return
                await self._bounded_body(scope, receive, secure_send, request)
                return

        await self.app(scope, receive, secure_send)

    async def _bounded_body(
        self, scope: Scope, receive: Receive, send: Send, request: Request,
    ) -> None:
        match request.url.path:
            case "/api/v1/seats/import":
                limit = MAX_CSV_UPLOAD_BYTES + 64 * 1024
            case "/api/v1/auth/login":
                limit = 16 * 1024
            case _:
                limit = _MAX_JSON_REQUEST_BYTES
        body = bytearray()
        try:
            async with asyncio.timeout(15):
                async for chunk in request.stream():
                    if len(chunk) > limit - len(body):
                        response = JSONResponse({"detail": "Request body is too large"}, 413)
                        await response(scope, receive, send)
                        return
                    body.extend(chunk)
        except ClientDisconnect:
            response = JSONResponse({"detail": "Client disconnected"}, 499)
            await response(scope, receive, send)
            return
        except TimeoutError:
            response = JSONResponse({"detail": "Request body timed out"}, 408)
            await response(scope, receive, send)
            return

        sent = False

        async def replay_body() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay_body, send)
