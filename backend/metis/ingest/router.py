from __future__ import annotations

import logging
import time
from collections import deque

from fastapi import APIRouter, HTTPException, Request, Response, status

from metis.auth import IngestKeyCache, extract_bearer_token
from metis.config import settings
from metis.ingest.otlp import (
    PayloadTooLargeError,
    decompress_body,
    parse_otlp_logs,
    parse_otlp_metrics,
)
from metis.ingest.worker import IngestWorker

logger = logging.getLogger("metis.ingest.router")

router = APIRouter(tags=["otlp"])


class SlidingWindowRateLimiter:
    """Lightweight in-memory per-IP sliding-window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        if self.max_requests <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = deque()
            self._buckets[key] = bucket
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        # Opportunistic cleanup to keep memory bounded
        if len(self._buckets) > 10_000:
            stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
            for k in stale:
                self._buckets.pop(k, None)
        return True


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _enforce_rate_limit(request: Request) -> None:
    limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "ingest_rate_limiter", None
    )
    if limiter is not None and not limiter.allow(_client_ip(request)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded for OTLP ingestion",
            headers={"Retry-After": "60"},
        )


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Enforce max body size via both Content-Length and bounded streaming."""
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
        chunks.extend(chunk)
        if len(chunks) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Payload exceeds maximum allowed size of {max_bytes} bytes",
            )
    return bytes(chunks)


async def _authenticate_otlp(request: Request):
    token = extract_bearer_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token or X-Metis-Key header",
        )
    key_cache: IngestKeyCache = request.app.state.key_cache
    resolved = await key_cache.resolve(token)
    if resolved is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked ingest key",
        )
    return resolved


def _otlp_ok_response(content_type: str) -> Response:
    if "json" in content_type.lower():
        return Response(content=b"{}", media_type="application/json", status_code=200)
    return Response(content=b"", media_type="application/x-protobuf", status_code=200)


@router.post("/v1/logs")
async def ingest_logs(request: Request) -> Response:
    _enforce_rate_limit(request)
    resolved = await _authenticate_otlp(request)
    max_bytes = settings.ingest_max_body_bytes
    raw = await _read_bounded_body(request, max_bytes)
    content_type = request.headers.get("content-type", "application/x-protobuf")
    try:
        body = decompress_body(raw, request.headers.get("content-encoding"), max_bytes=max_bytes)
        items = parse_otlp_logs(
            body, content_type, org_id=resolved.org_id, default_team=resolved.default_team
        )
    except PayloadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.warning("Failed to parse OTLP logs payload: %s", exc)
        raise HTTPException(status_code=400, detail="Invalid OTLP logs payload") from exc

    if items:
        worker: IngestWorker = request.app.state.ingest_worker
        if not worker.enqueue_many(items):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Ingest queue full; retry shortly",
            )
    return _otlp_ok_response(content_type)


@router.post("/v1/metrics")
async def ingest_metrics(request: Request) -> Response:
    _enforce_rate_limit(request)
    resolved = await _authenticate_otlp(request)
    max_bytes = settings.ingest_max_body_bytes
    raw = await _read_bounded_body(request, max_bytes)
    content_type = request.headers.get("content-type", "application/x-protobuf")
    try:
        body = decompress_body(raw, request.headers.get("content-encoding"), max_bytes=max_bytes)
        items = parse_otlp_metrics(
            body, content_type, org_id=resolved.org_id, default_team=resolved.default_team
        )
    except PayloadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.warning("Failed to parse OTLP metrics payload: %s", exc)
        raise HTTPException(status_code=400, detail="Invalid OTLP metrics payload") from exc

    if items:
        worker: IngestWorker = request.app.state.ingest_worker
        if not worker.enqueue_many(items):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Ingest queue full; retry shortly",
            )
    return _otlp_ok_response(content_type)


@router.post("/v1/traces")
async def ingest_traces(request: Request) -> Response:
    """Gracefully accept traces as a privacy-preserving no-op so clients never error."""
    _enforce_rate_limit(request)
    await _authenticate_otlp(request)
    await _read_bounded_body(request, settings.ingest_max_body_bytes)
    content_type = request.headers.get("content-type", "application/x-protobuf")
    return _otlp_ok_response(content_type)
