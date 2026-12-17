"""Local FastAPI OTLP listener and loopback control API for the Metis collector."""

from __future__ import annotations

import ipaddress
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from metis import __version__
from metis.collector.config import (
    AGENT_CONFIG_CACHE_FILENAME,
    CollectorConfig,
    chmod_private,
    ensure_queue_key,
    is_loopback_host,
    write_private_file,
)
from metis.collector.forwarder import CollectorForwarder
from metis.collector.sanitizer import UnsupportedContentTypeError, sanitize_otlp_payload
from metis.collector.storage import EncryptedDiskQueue
from metis.ingest.otlp import (
    DEFAULT_MAX_BODY_BYTES,
    PayloadTooLargeError,
    UnsupportedContentEncodingError,
)


class ResumeRequest(BaseModel):
    """Optional payload for POST /_metis/v1/resume."""

    ingest_key: str | None = None


class FlushRequest(BaseModel):
    """Optional payload for POST /_metis/v1/flush."""

    timeout_sec: float = Field(default=15.0, ge=0.1, le=120.0)


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    cl_header = request.headers.get("content-length")
    if cl_header:
        try:
            if int(cl_header) > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Payload exceeds maximum allowed size of {max_bytes} bytes",
                )
        except ValueError:
            pass

    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Payload exceeds maximum allowed size of {max_bytes} bytes",
            )
        chunks.extend(chunk)
    return bytes(chunks)


def _otlp_ok_response(content_type: str | None) -> Response:
    if content_type and "json" in content_type.lower():
        return Response(content=b"{}", media_type="application/json", status_code=200)
    return Response(content=b"", media_type="application/x-protobuf", status_code=200)


def _is_loopback_peer(host: str | None) -> bool:
    if not host or host == "testclient":
        return True
    cleaned = host.strip().strip("[]")
    if cleaned.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    mapped = getattr(addr, "ipv4_mapped", None)
    return bool(mapped is not None and mapped.is_loopback)


def create_collector_app(
    config: CollectorConfig,
    *,
    ingest_key: str,
    control_token: str,
    storage: EncryptedDiskQueue | None = None,
    forwarder: CollectorForwarder | None = None,
    http_client: httpx.AsyncClient | None = None,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> FastAPI:
    """Create the FastAPI application for the local Metis OTLP collector."""
    owns_storage = storage is None
    if storage is None:
        queue_key = ensure_queue_key(config)
        storage = EncryptedDiskQueue(
            config.data_dir,
            queue_key,
            max_buffer_bytes=config.max_buffer_bytes,
            max_retention_days=config.max_retention_days,
            eviction_policy=config.eviction_policy,
        )

    if forwarder is None:
        try:
            forwarder = CollectorForwarder(
                config, storage, ingest_key, http_client=http_client
            )
        except Exception:
            if owns_storage:
                storage.close()
            raise

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        forwarder.start()
        try:
            yield
        finally:
            await forwarder.stop()
            if owns_storage:
                storage.close()

    app = FastAPI(
        title="Metis Local OTLP Collector",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.collector_config = config
    app.state.collector_storage = storage
    app.state.collector_forwarder = forwarder

    def _require_control_auth(request: Request) -> None:
        peer = request.client.host if request.client else None
        if not _is_loopback_peer(peer):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Control API is restricted to loopback clients",
            )
        provided = request.headers.get("x-metis-control-token") or ""
        if not provided or not secrets.compare_digest(provided, control_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-Metis-Control-Token",
            )

    def _require_receiver_auth(request: Request) -> None:
        if is_loopback_host(config.listen_host) and config.deployment_mode == "local":
            return
        supplied = request.headers.get("authorization", "").encode()
        expected = f"Bearer {forwarder.ingest_key}".encode()
        if not secrets.compare_digest(supplied, expected):
            raise HTTPException(
                status_code=401, detail="Collector authentication required"
            )

    async def _ingest_signal(
        signal: Literal["logs", "metrics", "traces"],
        request: Request,
    ) -> Response:
        _require_receiver_auth(request)
        raw_body = await _read_bounded_body(request, max_body_bytes)
        content_type = request.headers.get("content-type")
        content_encoding = request.headers.get("content-encoding")
        try:
            batch = await run_in_threadpool(
                sanitize_otlp_payload,
                signal,
                raw_body,
                content_type,
                content_encoding,
                max_bytes=max_body_bytes,
            )
        except PayloadTooLargeError as exc:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=str(exc),
            ) from exc
        except (UnsupportedContentTypeError, UnsupportedContentEncodingError) as exc:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        if batch.event_count > 0:
            extra_headers = (
                {"X-Metis-Codex-Timing": "1"}
                if signal == "traces" and request.headers.get("x-metis-codex-timing") == "1"
                else None
            )
            accepted, _ = await forwarder.ingest_async(
                batch, extra_headers=extra_headers
            )
            if not accepted:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Collector buffer is full",
                    headers={"Retry-After": "30"},
                )

        return _otlp_ok_response(content_type)

    @app.post("/v1/logs")
    async def ingest_logs(request: Request) -> Response:
        return await _ingest_signal("logs", request)

    @app.post("/v1/metrics")
    async def ingest_metrics(request: Request) -> Response:
        return await _ingest_signal("metrics", request)

    @app.post("/v1/traces")
    async def ingest_traces(request: Request) -> Response:
        return await _ingest_signal("traces", request)

    @app.get("/v1/agent-config")
    async def proxy_agent_config(request: Request) -> Response:
        _require_receiver_auth(request)
        cache_path = config.data_dir / AGENT_CONFIG_CACHE_FILENAME
        client = http_client or forwarder.http_client
        headers = {
            "Authorization": f"Bearer {forwarder.ingest_key}",
            "X-Metis-Collector-Id": config.collector_id,
        }
        try:
            resp = await client.get(
                f"{config.upstream_url}/v1/agent-config", headers=headers
            )
            if resp.status_code in (401, 403):
                raise HTTPException(
                    status_code=resp.status_code,
                    detail="Upstream rejected collector ingest key",
                )
            if 200 <= resp.status_code < 300:
                data = resp.json()
                if isinstance(data, dict):
                    write_private_file(
                        cache_path,
                        json.dumps(data, separators=(",", ":")),
                        mode=0o600,
                    )
                    return JSONResponse(content=data, status_code=200)
        except HTTPException:
            raise
        except (httpx.HTTPError, OSError, TimeoutError, ValueError):
            pass

        if cache_path.exists():
            chmod_private(cache_path, 0o600)
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict):
                    return JSONResponse(
                        content=cached,
                        status_code=200,
                        headers={"X-Metis-Config-Cache": "stale"},
                    )
            except (OSError, ValueError):
                pass

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Upstream unavailable and no cached agent-config exists",
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        stats = await run_in_threadpool(storage.stats)
        return {
            "status": "ok"
            if forwarder.state in ("healthy", "recovering")
            else forwarder.state,
            "collector_id": config.collector_id,
            "state": forwarder.state,
            "queued_batches": stats.queued_batches,
            "queued_events": stats.queued_events,
            "version": __version__,
        }

    @app.get("/_metis/v1/status", dependencies=[Depends(_require_control_auth)])
    async def control_status() -> dict[str, Any]:
        return await run_in_threadpool(forwarder.status_snapshot)

    @app.post("/_metis/v1/pause", dependencies=[Depends(_require_control_auth)])
    async def control_pause() -> dict[str, Any]:
        forwarder.pause()
        return await run_in_threadpool(forwarder.status_snapshot)

    @app.post("/_metis/v1/resume", dependencies=[Depends(_require_control_auth)])
    async def control_resume(request: Request) -> dict[str, Any]:
        raw = await request.body()
        new_key: str | None = None
        if raw.strip():
            try:
                parsed = ResumeRequest.model_validate_json(raw)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid resume payload",
                ) from exc
            new_key = parsed.ingest_key
        try:
            await forwarder.resume(new_ingest_key=new_key)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        return await run_in_threadpool(forwarder.status_snapshot)

    @app.post("/_metis/v1/flush", dependencies=[Depends(_require_control_auth)])
    async def control_flush(request: Request) -> dict[str, Any]:
        raw = await request.body()
        timeout_sec = 15.0
        if raw.strip():
            try:
                parsed = FlushRequest.model_validate_json(raw)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid flush payload",
                ) from exc
            timeout_sec = parsed.timeout_sec
        result = await forwarder.flush_now(timeout_sec=timeout_sec)
        return {**result, "status": await run_in_threadpool(forwarder.status_snapshot)}

    @app.get("/_metis/v1/diagnostics", dependencies=[Depends(_require_control_auth)])
    async def control_diagnostics() -> dict[str, Any]:
        return await run_in_threadpool(forwarder.diagnostics_snapshot)

    return app
