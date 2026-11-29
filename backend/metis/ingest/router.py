from __future__ import annotations

import ipaddress
import logging
import time
from collections import deque
from datetime import UTC, datetime

import asyncpg
from fastapi import APIRouter, HTTPException, Request, Response, status
from google.protobuf import json_format
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsPartialSuccess,
    ExportMetricsServiceResponse,
)

from metis.auth import IngestKeyCache, ResolvedKey, extract_bearer_token
from metis.config import settings
from metis.ingest.otlp import (
    PayloadTooLargeError,
    decompress_body,
    parse_otlp_logs,
    parse_otlp_metrics_with_status,
    parse_otlp_traces,
)
from metis.ingest.worker import IngestWorker
from metis.models import KeyUsageEvent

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


def _parse_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return None
    return getattr(addr, "ipv4_mapped", None) or addr


def _is_trusted_proxy(host: str) -> bool:
    addr = _parse_ip(host)
    return addr is not None and (addr.is_loopback or addr.is_private)


def _client_ip(request: Request) -> str:
    peer = request.client.host if (request.client and request.client.host) else ""
    peer_addr = _parse_ip(peer) if peer else None
    if peer_addr is not None and (peer_addr.is_loopback or peer_addr.is_private):
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            rightmost_valid: str | None = None
            for hop in reversed(hops):
                addr = _parse_ip(hop)
                if addr is None:
                    continue
                if rightmost_valid is None:
                    rightmost_valid = str(addr)
                if not (addr.is_private or addr.is_loopback):
                    return str(addr)
            if rightmost_valid is not None:
                return rightmost_valid
    return str(peer_addr) if peer_addr is not None else (peer or "unknown")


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
    try:
        resolved = await key_cache.resolve(token)
    except (asyncpg.PostgresError, OSError, TimeoutError) as exc:
        logger.warning(
            "Database unavailable during OTLP key verification (%s); returning 503",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication backend temporarily unavailable; retry shortly",
            headers={"Retry-After": "5"},
        ) from exc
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


def _otlp_metrics_response(
    content_type: str,
    *,
    rejected_data_points: int = 0,
    error_message: str = "",
) -> Response:
    if rejected_data_points <= 0:
        return _otlp_ok_response(content_type)
    msg = ExportMetricsServiceResponse(
        partial_success=ExportMetricsPartialSuccess(
            rejected_data_points=rejected_data_points,
            error_message=error_message,
        )
    )
    if "json" in content_type.lower():
        body = json_format.MessageToJson(msg, indent=None).encode("utf-8")
        return Response(content=body, media_type="application/json", status_code=200)
    return Response(
        content=msg.SerializeToString(),
        media_type="application/x-protobuf",
        status_code=200,
    )


def _ingest_rejection(worker: IngestWorker) -> tuple[int, str, dict[str, str]]:
    """Return retryable 503 when streaming broker is unavailable, or 429 when memory queue is full."""
    if getattr(worker, "uses_stream", False):
        return (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Telemetry stream temporarily unavailable; retry shortly",
            {"Retry-After": "5"},
        )
    return (
        status.HTTP_429_TOO_MANY_REQUESTS,
        "Ingest queue full; retry shortly",
        {"Retry-After": "5"},
    )


def _record_otlp_dlq(
    request: Request,
    resolved: ResolvedKey,
    *,
    signal: str,
    error_type: str,
    payload_bytes: int,
) -> None:
    collector = getattr(request.app.state, "platform_telemetry", None)
    if collector is None:
        return
    collector.record_pipeline(org_id=resolved.org_id, dlq_count=1)
    collector.record_dlq_event(
        org_id=resolved.org_id,
        error_type=error_type,
        signal=signal,
        source_topic=f"otlp.{signal}",
        payload_bytes=payload_bytes,
        payload_omitted=True,
    )


def _record_key_usage(
    request: Request,
    resolved: ResolvedKey,
    *,
    signal: str,
    started_at: float,
    status_code: int,
    bytes_received: int,
    events_count: int,
) -> None:
    worker = getattr(request.app.state, "ingest_worker", None)
    if worker is not None and hasattr(worker, "record_key_usage"):
        duration_ms = max(0, int((time.perf_counter() - started_at) * 1000))
        worker.record_key_usage(
            KeyUsageEvent(
                key_id=resolved.key_id,
                org_id=resolved.org_id,
                occurred_at=datetime.now(UTC),
                signal=signal,
                status_code=status_code,
                duration_ms=duration_ms,
                bytes_received=bytes_received,
                events_count=events_count,
                is_error=status_code >= 400,
            )
        )


@router.post("/v1/logs")
async def ingest_logs(request: Request) -> Response:
    _enforce_rate_limit(request)
    resolved = await _authenticate_otlp(request)
    t0 = time.perf_counter()
    max_bytes = settings.ingest_max_body_bytes
    raw_len = 0
    try:
        raw = await _read_bounded_body(request, max_bytes)
        raw_len = len(raw)
    except HTTPException as exc:
        _record_key_usage(
            request,
            resolved,
            signal="logs",
            started_at=t0,
            status_code=exc.status_code,
            bytes_received=raw_len,
            events_count=0,
        )
        raise

    content_type = request.headers.get("content-type", "application/x-protobuf")
    try:
        body = decompress_body(raw, request.headers.get("content-encoding"), max_bytes=max_bytes)
        items = parse_otlp_logs(
            body, content_type, org_id=resolved.org_id, default_team=resolved.default_team
        )
    except PayloadTooLargeError as exc:
        _record_otlp_dlq(
            request, resolved, signal="logs", error_type="PayloadTooLargeError", payload_bytes=raw_len
        )
        _record_key_usage(
            request,
            resolved,
            signal="logs",
            started_at=t0,
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            bytes_received=raw_len,
            events_count=0,
        )
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.warning("Failed to parse OTLP logs payload: %s", type(exc).__name__)
        _record_otlp_dlq(
            request, resolved, signal="logs", error_type=type(exc).__name__, payload_bytes=raw_len
        )
        _record_key_usage(
            request,
            resolved,
            signal="logs",
            started_at=t0,
            status_code=400,
            bytes_received=raw_len,
            events_count=0,
        )
        raise HTTPException(status_code=400, detail="Invalid OTLP logs payload") from exc

    if items:
        worker: IngestWorker = request.app.state.ingest_worker
        accepted = (
            await worker.publish_many(items)
            if hasattr(worker, "publish_many")
            else worker.enqueue_many(items)
        )
        if not accepted:
            err_status, err_detail, err_headers = _ingest_rejection(worker)
            _record_key_usage(
                request,
                resolved,
                signal="logs",
                started_at=t0,
                status_code=err_status,
                bytes_received=raw_len,
                events_count=0,
            )
            raise HTTPException(
                status_code=err_status,
                detail=err_detail,
                headers=err_headers,
            )
    _record_key_usage(
        request,
        resolved,
        signal="logs",
        started_at=t0,
        status_code=200,
        bytes_received=raw_len,
        events_count=len(items),
    )
    return _otlp_ok_response(content_type)


@router.post("/v1/metrics")
async def ingest_metrics(request: Request) -> Response:
    _enforce_rate_limit(request)
    resolved = await _authenticate_otlp(request)
    t0 = time.perf_counter()
    max_bytes = settings.ingest_max_body_bytes
    raw_len = 0
    try:
        raw = await _read_bounded_body(request, max_bytes)
        raw_len = len(raw)
    except HTTPException as exc:
        _record_key_usage(
            request,
            resolved,
            signal="metrics",
            started_at=t0,
            status_code=exc.status_code,
            bytes_received=raw_len,
            events_count=0,
        )
        raise

    content_type = request.headers.get("content-type", "application/x-protobuf")
    try:
        body = decompress_body(raw, request.headers.get("content-encoding"), max_bytes=max_bytes)
        parsed = parse_otlp_metrics_with_status(
            body, content_type, org_id=resolved.org_id, default_team=resolved.default_team
        )
        items = parsed.items
    except PayloadTooLargeError as exc:
        _record_otlp_dlq(
            request, resolved, signal="metrics", error_type="PayloadTooLargeError", payload_bytes=raw_len
        )
        _record_key_usage(
            request,
            resolved,
            signal="metrics",
            started_at=t0,
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            bytes_received=raw_len,
            events_count=0,
        )
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.warning("Failed to parse OTLP metrics payload: %s", type(exc).__name__)
        _record_otlp_dlq(
            request, resolved, signal="metrics", error_type=type(exc).__name__, payload_bytes=raw_len
        )
        _record_key_usage(
            request,
            resolved,
            signal="metrics",
            started_at=t0,
            status_code=400,
            bytes_received=raw_len,
            events_count=0,
        )
        raise HTTPException(status_code=400, detail="Invalid OTLP metrics payload") from exc

    if items:
        worker: IngestWorker = request.app.state.ingest_worker
        accepted = (
            await worker.publish_many(items)
            if hasattr(worker, "publish_many")
            else worker.enqueue_many(items)
        )
        if not accepted:
            err_status, err_detail, err_headers = _ingest_rejection(worker)
            _record_key_usage(
                request,
                resolved,
                signal="metrics",
                started_at=t0,
                status_code=err_status,
                bytes_received=raw_len,
                events_count=0,
            )
            raise HTTPException(
                status_code=err_status,
                detail=err_detail,
                headers=err_headers,
            )
    _record_key_usage(
        request,
        resolved,
        signal="metrics",
        started_at=t0,
        status_code=200,
        bytes_received=raw_len,
        events_count=len(items),
    )
    return _otlp_metrics_response(
        content_type,
        rejected_data_points=parsed.rejected_data_points,
        error_message=parsed.error_message,
    )


@router.post("/v1/traces")
async def ingest_traces(request: Request) -> Response:
    """Ingest privacy-filtered GenAI / OpenRouter OTLP trace spans; ignore non-GenAI spans."""
    _enforce_rate_limit(request)
    resolved = await _authenticate_otlp(request)
    t0 = time.perf_counter()
    max_bytes = settings.ingest_max_body_bytes
    raw_len = 0
    try:
        raw = await _read_bounded_body(request, max_bytes)
        raw_len = len(raw)
    except HTTPException as exc:
        _record_key_usage(
            request,
            resolved,
            signal="traces",
            started_at=t0,
            status_code=exc.status_code,
            bytes_received=raw_len,
            events_count=0,
        )
        raise

    content_type = request.headers.get("content-type", "application/x-protobuf")
    events_count = 0
    if raw:
        try:
            body = decompress_body(
                raw, request.headers.get("content-encoding"), max_bytes=max_bytes
            )
            items = parse_otlp_traces(
                body, content_type, org_id=resolved.org_id, default_team=resolved.default_team
            )
        except PayloadTooLargeError as exc:
            _record_otlp_dlq(
                request, resolved, signal="traces", error_type="PayloadTooLargeError", payload_bytes=raw_len
            )
            _record_key_usage(
                request,
                resolved,
                signal="traces",
                started_at=t0,
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                bytes_received=raw_len,
                events_count=0,
            )
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=str(exc),
            ) from exc
        except Exception as exc:
            logger.warning("Failed to parse OTLP traces payload: %s", type(exc).__name__)
            _record_otlp_dlq(
                request, resolved, signal="traces", error_type=type(exc).__name__, payload_bytes=raw_len
            )
            _record_key_usage(
                request,
                resolved,
                signal="traces",
                started_at=t0,
                status_code=400,
                bytes_received=raw_len,
                events_count=0,
            )
            raise HTTPException(status_code=400, detail="Invalid OTLP traces payload") from exc

        events_count = len(items)
        if items:
            worker: IngestWorker = request.app.state.ingest_worker
            accepted = (
                await worker.publish_many(items)
                if hasattr(worker, "publish_many")
                else worker.enqueue_many(items)
            )
            if not accepted:
                err_status, err_detail, err_headers = _ingest_rejection(worker)
                _record_key_usage(
                    request,
                    resolved,
                    signal="traces",
                    started_at=t0,
                    status_code=err_status,
                    bytes_received=raw_len,
                    events_count=0,
                )
                raise HTTPException(
                    status_code=err_status,
                    detail=err_detail,
                    headers=err_headers,
                )
    _record_key_usage(
        request,
        resolved,
        signal="traces",
        started_at=t0,
        status_code=200,
        bytes_received=raw_len,
        events_count=events_count,
    )
    return _otlp_ok_response(content_type)
