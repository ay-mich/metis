from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from functools import lru_cache, partial
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from google.protobuf import json_format
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsPartialSuccess,
    ExportLogsServiceResponse,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsPartialSuccess,
    ExportMetricsServiceResponse,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTracePartialSuccess,
    ExportTraceServiceResponse,
)
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from metis.auth import (
    IngestKeyCache,
    IngestKeyLookupBusy,
    ResolvedKey,
    extract_bearer_token,
)
from metis.config import settings
from metis.db import safe_key_prefix
from metis.ingest.allowlist import safe_metadata_text
from metis.ingest.otlp import (
    InvalidEventTimestampError,
    MetricsParseResult,
    PayloadTooLargeError,
    _SourceItems,
    decompress_body,
    event_time_window,
    parse_otlp_logs_with_observations,
    parse_otlp_metrics_with_status,
    parse_otlp_traces_with_observations,
)
from metis.ingest.stream import (
    StreamRecordTooLargeError,
    normalize_stream_item,
    prepare_stream_item,
)
from metis.ingest.worker import IngestWorker
from metis.models import ContentCapture, IngestItem, KeyUsageEvent
from metis.tenant import control_connection, tenant_connection

logger = logging.getLogger("metis.ingest.router")

class SlidingWindowRateLimiter:
    """Bound the number of live buckets as well as the size of each bucket."""

    def __init__(
        self, max_requests: int, window_seconds: float = 60.0, max_buckets: int = 4096
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_buckets = max_buckets
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def can_allow(self, key: str, *, reserve: int = 0) -> bool:
        if self.max_requests <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._buckets.get(key)
        if bucket is None:
            while self._buckets:
                oldest = next(iter(self._buckets.values()))
                if oldest[-1] > cutoff:
                    break
                self._buckets.popitem(last=False)
            return len(self._buckets) < self.max_buckets
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return len(bucket) < self.max_requests - reserve

    def allow(self, key: str) -> bool:
        if self.max_requests <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._buckets.get(key)
        if bucket is None:
            while self._buckets:
                oldest = next(iter(self._buckets.values()))
                if oldest[-1] > cutoff:
                    break
                self._buckets.popitem(last=False)
            if len(self._buckets) >= self.max_buckets:
                return False
            bucket = deque()
            self._buckets[key] = bucket
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        self._buckets.move_to_end(key)
        return True


def _parse_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return None
    return getattr(addr, "ipv4_mapped", None) or addr


@lru_cache(maxsize=4)
def _trusted_proxy_networks(
    value: str,
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(
        ipaddress.ip_network(cidr.strip(), strict=True)
        for cidr in value.split(",")
        if cidr.strip()
    )


def _client_ip(request: Request) -> str:
    peer = request.client.host if (request.client and request.client.host) else ""
    peer_addr = _parse_ip(peer) if peer else None
    try:
        networks = _trusted_proxy_networks(settings.trusted_proxy_cidrs)
    except ValueError:
        networks = ()
    if peer_addr is None or not any(peer_addr in network for network in networks):
        return str(peer_addr) if peer_addr is not None else "unknown"
    forwarded = request.headers.getlist("x-forwarded-for")
    if len(forwarded) != 1 or len(forwarded[0]) > 1024:
        return str(peer_addr)
    hops = forwarded[0].split(",")
    if len(hops) > 16:
        return str(peer_addr)
    for hop in reversed(hops):
        address = _parse_ip(hop.strip())
        if address is None:
            break
        if not any(address in network for network in networks):
            return str(address)
    return str(peer_addr)


class _IngestAdmission:
    def __init__(self) -> None:
        self.replay_ip = SlidingWindowRateLimiter(settings.ingest_rate_limit_per_min)
        self.by_key = SlidingWindowRateLimiter(settings.ingest_key_rate_limit_per_min)
        self.by_org = SlidingWindowRateLimiter(settings.ingest_org_rate_limit_per_min)
        self.by_org_replay = SlidingWindowRateLimiter(settings.ingest_org_replay_rate_limit_per_min)
        self.global_limit = SlidingWindowRateLimiter(settings.ingest_global_rate_limit_per_min)
        self.concurrent = asyncio.Semaphore(settings.ingest_max_concurrent_requests)
        self.in_flight: int = 0


def _ingest_admission(request: Request) -> _IngestAdmission:
    state = request.app.state
    admission = getattr(state, "ingest_admission", None)
    if admission is None:
        admission = state.ingest_admission = _IngestAdmission()
    return admission


def _rate_limit_response() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Rate limit exceeded for OTLP ingestion",
        headers={"Retry-After": "60"},
    )


async def _limit_concurrent_ingest(request: Request) -> AsyncIterator[None]:
    replay = request.headers.get("x-metis-traffic-class", "").strip().lower() == "replay"
    admission = _ingest_admission(request)
    if replay:
        # Bound unauthenticated retries without charging rejected replays to live clients.
        if not admission.replay_ip.allow(_client_ip(request)):
            raise _rate_limit_response()
    else:
        _enforce_rate_limit(request)
    resolved = await _authenticate_otlp(request)
    request.state.resolved_ingest_key = resolved
    budgets = [
        (admission.by_key, str(resolved.key_id)),
        (admission.by_org, str(resolved.org_id)),
        (admission.global_limit, "ingest"),
    ]
    if replay:
        limiter = getattr(request.app.state, "ingest_rate_limiter", None)
        if limiter is not None:
            budgets.append((limiter, _client_ip(request)))
        if not admission.by_org_replay.can_allow(str(resolved.org_id)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Workspace replay rate limit exceeded; live telemetry prioritized",
                headers={"Retry-After": "15"},
            )
        available_slots = settings.ingest_max_concurrent_requests - admission.in_flight
        if (
            settings.ingest_replay_concurrency_reserve > 0
            and settings.ingest_replay_concurrency_reserve < settings.ingest_max_concurrent_requests
            and available_slots <= settings.ingest_replay_concurrency_reserve
        ):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Replay throttled to prioritize live telemetry",
                headers={"Retry-After": "5"},
            )
    if admission.concurrent.locked():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many concurrent OTLP requests",
            headers={"Retry-After": "5"},
        )
    # No await between checking and charging. Reserve the last quarter of
    # each shared minute budget for live traffic whenever capacity permits.
    for limit, bucket in budgets:
        reserve = (limit.max_requests + 3) // 4 if replay and limit.max_requests > 1 else 0
        if not limit.can_allow(bucket, reserve=reserve):
            raise _rate_limit_response()
    if replay:
        admission.by_org_replay.allow(str(resolved.org_id))
    for limit, bucket in budgets:
        limit.allow(bucket)
    async with admission.concurrent:
        admission.in_flight += 1
        try:
            yield
        finally:
            admission.in_flight -= 1


router = APIRouter(tags=["otlp"], dependencies=[Depends(_limit_concurrent_ingest)])


def _enforce_rate_limit(request: Request) -> None:
    limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "ingest_rate_limiter", None
    )
    if limiter is not None and not limiter.allow(_client_ip(request)):
        raise _rate_limit_response()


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
    try:
        async with asyncio.timeout(settings.ingest_body_timeout_seconds):
            async for chunk in request.stream():
                if len(chunks) + len(chunk) > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Payload exceeds maximum allowed size of {max_bytes} bytes",
                    )
                chunks.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(status_code=408, detail="OTLP request timed out") from exc
    return bytes(chunks)


async def _authenticate_otlp(request: Request):
    cached = getattr(request.state, "resolved_ingest_key", None)
    if cached is not None:
        return cached
    token = extract_bearer_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token or X-Metis-Key header",
        )
    key_cache: IngestKeyCache = request.app.state.key_cache
    try:
        resolved = await key_cache.resolve(token)
    except (IngestKeyLookupBusy, asyncpg.PostgresError, OSError, TimeoutError) as exc:
        if not isinstance(exc, IngestKeyLookupBusy):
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


def _content_type(request: Request) -> str:
    media_type = request.headers.get("content-type", "application/x-protobuf")
    mime = media_type.partition(";")[0].strip().lower()
    if mime not in ("application/json", "application/x-protobuf", "application/protobuf",
                    "application/octet-stream"):
        raise HTTPException(status_code=415, detail="Unsupported OTLP content type")
    return mime


def _parse_payload[ParsedPayload: (list[IngestItem], MetricsParseResult)](
    parser: Callable[..., ParsedPayload],
    raw: bytes,
    content_type: str,
    encoding: str | None,
    max_bytes: int,
    resolved: ResolvedKey,
    encode_for_stream: bool = True,
) -> ParsedPayload:
    body = decompress_body(raw, encoding, max_bytes=max_bytes)
    team = safe_metadata_text(resolved.default_team or "")
    parsed = parser(body, content_type, org_id=resolved.org_id, default_team=team)
    items = parsed.items if isinstance(parsed, MetricsParseResult) else parsed
    min_time, max_time = event_time_window(datetime.now(UTC))

    valid_items: list[IngestItem] = []
    encoded_items: list[bytes] | None = [] if encode_for_stream else None
    rejections: dict[type[ValueError], str] = {}
    rejected_sources: set[int] = set()
    sources = items.source_indexes if isinstance(items, _SourceItems) else range(len(items))
    for source, item in zip(sources, items, strict=True):
        if not min_time <= item.occurred_at <= max_time:
            rejected_sources.add(source)
            rejections[InvalidEventTimestampError] = "Invalid OTLP event timestamp"
            continue
        if settings.ingest_lock_key_team:
            item.team_name = team or "Unassigned"
        if isinstance(item, ContentCapture):
            item.capture_generation = resolved.capture_generation
        try:
            if encoded_items is None:
                normalized = normalize_stream_item(item)
            else:
                normalized, encoded = prepare_stream_item(item)
                encoded_items.append(encoded)
        except StreamRecordTooLargeError:
            rejected_sources.add(source)
            rejections[PayloadTooLargeError] = "OTLP record exceeds maximum stream envelope size"
            continue
        except (TypeError, ValueError):
            rejected_sources.add(source)
            rejections[ValueError] = "Invalid OTLP record fields"
            continue
        valid_items.append(normalized)

    if items and not valid_items:
        error_type = next((error for error in rejections if error is not PayloadTooLargeError), PayloadTooLargeError)
        raise error_type(rejections[error_type])

    if isinstance(parsed, MetricsParseResult):
        parsed.rejected_data_points += len(rejected_sources - parsed.rejected_source_indexes)
        if rejections:
            parsed.error_message = "; ".join(filter(None, (parsed.error_message, *rejections.values())))
            parsed.rejected_error_types = tuple(error.__name__ for error in rejections)
        parsed.items = valid_items
        parsed.encoded_items = encoded_items
    else:
        parsed[:] = valid_items
    return parsed


def _otlp_ok_response(content_type: str) -> Response:
    if "json" in content_type.lower():
        return Response(content=b"{}", media_type="application/json", status_code=200)
    return Response(content=b"", media_type="application/x-protobuf", status_code=200)


def _otlp_partial_response(
    signal: Literal["logs", "metrics", "traces"],
    content_type: str,
    *,
    rejected_count: int = 0,
    error_message: str = "",
) -> Response:
    if rejected_count <= 0:
        return _otlp_ok_response(content_type)
    if signal == "logs":
        msg = ExportLogsServiceResponse(
            partial_success=ExportLogsPartialSuccess(
                rejected_log_records=rejected_count,
                error_message=error_message,
            )
        )
    elif signal == "traces":
        msg = ExportTraceServiceResponse(
            partial_success=ExportTracePartialSuccess(
                rejected_spans=rejected_count,
                error_message=error_message,
            )
        )
    else:
        msg = ExportMetricsServiceResponse(
            partial_success=ExportMetricsPartialSuccess(
                rejected_data_points=rejected_count,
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


async def _record_otlp_dlq(
    request: Request,
    resolved: ResolvedKey,
    *,
    signal: str,
    error_type: str,
    payload_bytes: int,
) -> None:
    worker = getattr(request.app.state, "ingest_worker", None)
    if (
        worker is not None
        and hasattr(worker, "publish_edge_dlq")
        and await worker.publish_edge_dlq(
            org_id=resolved.org_id,
            signal=signal,
            error_type=error_type,
            payload_bytes=payload_bytes,
        )
    ):
        return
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


async def _publish_parsed_signal(
    request: Request,
    resolved: ResolvedKey,
    *,
    signal: Literal["logs", "metrics", "traces"],
    content_type: str,
    started_at: float,
    raw_len: int,
    parsed: MetricsParseResult,
) -> Response:
    """Publish parsed items or return a retryable HTTP error / OTLP partial_success response."""
    items = parsed.items
    if items:
        worker: IngestWorker = request.app.state.ingest_worker
        try:
            accepted = (
                await worker.publish_many(items, encoded_items=parsed.encoded_items)
                if hasattr(worker, "publish_many")
                else worker.enqueue_many(items)
            )
        except StreamRecordTooLargeError as exc:
            await _record_otlp_dlq(
                request,
                resolved,
                signal=signal,
                error_type=PayloadTooLargeError.__name__,
                payload_bytes=raw_len,
            )
            _record_key_usage(
                request,
                resolved,
                signal=signal,
                started_at=started_at,
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                bytes_received=raw_len,
                events_count=0,
            )
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=str(exc),
            ) from exc
        if not accepted:
            err_status, err_detail, err_headers = _ingest_rejection(worker)
            _record_key_usage(
                request,
                resolved,
                signal=signal,
                started_at=started_at,
                status_code=err_status,
                bytes_received=raw_len,
                events_count=0,
            )
            raise HTTPException(
                status_code=err_status,
                detail=err_detail,
                headers=err_headers,
            )

    for err_type in parsed.rejected_error_types:
        await _record_otlp_dlq(
            request,
            resolved,
            signal=signal,
            error_type=err_type,
            payload_bytes=raw_len,
        )

    _record_key_usage(
        request,
        resolved,
        signal=signal,
        started_at=started_at,
        status_code=200,
        bytes_received=raw_len,
        events_count=len(items),
    )
    return _otlp_partial_response(
        signal,
        content_type,
        rejected_count=parsed.rejected_data_points,
        error_message=parsed.error_message,
    )


@router.post("/v1/logs")
async def ingest_logs(request: Request) -> Response:
    resolved = await _authenticate_otlp(request)
    content_type = _content_type(request)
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

    try:
        parser = partial(
            parse_otlp_logs_with_observations,
            capture_content=(resolved.privacy_mode == "full_capture"),
        )
        parsed = await run_in_threadpool(
            _parse_payload, parser, raw, content_type,
            request.headers.get("content-encoding"), max_bytes, resolved,
            settings.ingest_backend != "memory",
        )
        if parsed.observations:
            worker = getattr(request.app.state, "ingest_worker", None)
            if worker is not None and hasattr(worker, "record_schema_observations"):
                worker.record_schema_observations(parsed.observations)
    except PayloadTooLargeError as exc:
        await _record_otlp_dlq(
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
        await _record_otlp_dlq(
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

    return await _publish_parsed_signal(
        request,
        resolved,
        signal="logs",
        content_type=content_type,
        started_at=t0,
        raw_len=raw_len,
        parsed=parsed,
    )


@router.post("/v1/metrics")
async def ingest_metrics(request: Request) -> Response:
    resolved = await _authenticate_otlp(request)
    content_type = _content_type(request)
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

    try:
        parsed = await run_in_threadpool(
            _parse_payload, parse_otlp_metrics_with_status, raw, content_type,
            request.headers.get("content-encoding"), max_bytes, resolved,
            settings.ingest_backend != "memory",
        )
        if parsed.observations:
            worker = getattr(request.app.state, "ingest_worker", None)
            if worker is not None and hasattr(worker, "record_schema_observations"):
                worker.record_schema_observations(parsed.observations)
    except PayloadTooLargeError as exc:
        await _record_otlp_dlq(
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
        await _record_otlp_dlq(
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

    return await _publish_parsed_signal(
        request,
        resolved,
        signal="metrics",
        content_type=content_type,
        started_at=t0,
        raw_len=raw_len,
        parsed=parsed,
    )


@router.post("/v1/traces")
async def ingest_traces(request: Request) -> Response:
    """Ingest privacy-filtered GenAI / OpenRouter OTLP trace spans; ignore non-GenAI spans."""
    resolved = await _authenticate_otlp(request)
    content_type = _content_type(request)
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

    if raw:
        try:
            parser = partial(
                parse_otlp_traces_with_observations,
                codex_timing_only=request.headers.get("x-metis-codex-timing") == "1",
                capture_content=(resolved.privacy_mode == "full_capture"),
            )
            parsed = await run_in_threadpool(
                _parse_payload, parser, raw, content_type,
                request.headers.get("content-encoding"), max_bytes, resolved,
                settings.ingest_backend != "memory",
            )
            worker = getattr(request.app.state, "ingest_worker", None)
            if parsed.observations and worker is not None and hasattr(worker, "record_schema_observations"):
                worker.record_schema_observations(parsed.observations)
        except PayloadTooLargeError as exc:
            await _record_otlp_dlq(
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
            await _record_otlp_dlq(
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

        return await _publish_parsed_signal(
            request,
            resolved,
            signal="traces",
            content_type=content_type,
            started_at=t0,
            raw_len=raw_len,
            parsed=parsed,
        )

    _record_key_usage(
        request,
        resolved,
        signal="traces",
        started_at=t0,
        status_code=200,
        bytes_received=raw_len,
        events_count=0,
    )
    return _otlp_ok_response(content_type)


@router.get("/v1/agent-config")
async def get_agent_config(
    request: Request,
    resolved: Annotated[ResolvedKey, Depends(_authenticate_otlp)],
) -> dict:
    """Return workspace agent selections and privacy mode for installer sync."""
    async with control_connection(request.app.state.pool) as conn:
        row = await conn.fetchrow(
            "SELECT enabled_agents, privacy_mode FROM organizations WHERE id = $1",
            resolved.org_id,
        )

    raw_agents = row["enabled_agents"] if row and "enabled_agents" in row else None
    if isinstance(raw_agents, str):
        try:
            raw_agents = json.loads(raw_agents)
        except ValueError:
            raw_agents = []
    enabled_agents = (
        [str(a) for a in raw_agents if isinstance(a, str) and a.strip()]
        if isinstance(raw_agents, list)
        else []
    )
    raw_privacy = row["privacy_mode"] if row and "privacy_mode" in row else resolved.privacy_mode
    privacy_mode = "full_capture" if raw_privacy == "full_capture" else "privacy_first"
    return {
        "workspace_id": str(resolved.org_id),
        "enabled_agents": enabled_agents,
        "privacy_mode": privacy_mode,
        "capture_content": privacy_mode == "full_capture",
        "default_team": resolved.default_team,
    }


_COLLECTOR_ID_RE = re.compile(r"^[A-Za-z0-9._:-]+$")


class CollectorHeartbeatRequest(BaseModel):
    collector_id: str = Field(min_length=1, max_length=128)
    hostname: str = Field(default="", max_length=255)
    developer_identifier: str | None = Field(default=None, max_length=320)
    collector_version: str = Field(default="", max_length=64)
    os_platform: str = Field(default="", max_length=64)
    deployment_mode: Literal["local", "gateway"] = "local"
    status: Literal["healthy", "degraded", "offline", "paused", "auth_error", "recovering"] = "healthy"
    pending_events: int = Field(default=0, ge=0)
    pending_bytes: int = Field(default=0, ge=0)
    max_buffer_bytes: int = Field(default=536_870_912, gt=0)
    dropped_events: int = Field(default=0, ge=0)
    rejected_events: int = Field(default=0, ge=0)
    oldest_pending_event_at: datetime | None = None
    last_successful_delivery_at: datetime | None = None

    @field_validator("collector_id")
    @classmethod
    def _validate_collector_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 128 or not _COLLECTOR_ID_RE.fullmatch(cleaned):
            raise ValueError("collector_id must contain only [A-Za-z0-9._:-]")
        return cleaned

    @field_validator("oldest_pending_event_at", "last_successful_delivery_at")
    @classmethod
    def _normalize_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


@router.post("/v1/collectors/heartbeat")
async def collector_heartbeat(
    request: Request,
    payload: CollectorHeartbeatRequest,
    resolved: Annotated[ResolvedKey, Depends(_authenticate_otlp)],
) -> dict:
    """Register or refresh health status for a local or gateway Metis collector."""
    hostname = (safe_metadata_text(payload.hostname) or "")[:255] if payload.hostname else ""
    developer_identifier = (
        safe_metadata_text(payload.developer_identifier, identifier=True)
        if payload.developer_identifier
        else None
    )
    if developer_identifier is not None:
        developer_identifier = developer_identifier[:320]
    collector_version = (
        (safe_metadata_text(payload.collector_version) or "")[:64]
        if payload.collector_version
        else ""
    )
    os_platform = (
        (safe_metadata_text(payload.os_platform) or "")[:64]
        if payload.os_platform
        else ""
    )
    key_prefix = getattr(resolved, "key_prefix", None)
    if not key_prefix:
        raw_token = extract_bearer_token(request)
        key_prefix = safe_key_prefix(raw_token) if raw_token else ""

    async with tenant_connection(request.app.state.pool, resolved.org_id, transaction=True) as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO collectors (
                org_id,
                collector_id,
                hostname,
                developer_identifier,
                collector_version,
                os_platform,
                deployment_mode,
                status,
                pending_events,
                pending_bytes,
                max_buffer_bytes,
                dropped_events,
                rejected_events,
                oldest_pending_event_at,
                last_successful_delivery_at,
                last_heartbeat_at,
                first_seen_at,
                key_prefix
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8,
                $9, $10, $11, $12, $13, $14, $15, NOW(), NOW(), $16
            )
            ON CONFLICT (org_id, collector_id) DO UPDATE SET
                hostname = EXCLUDED.hostname,
                developer_identifier = EXCLUDED.developer_identifier,
                collector_version = EXCLUDED.collector_version,
                os_platform = EXCLUDED.os_platform,
                deployment_mode = EXCLUDED.deployment_mode,
                status = EXCLUDED.status,
                pending_events = EXCLUDED.pending_events,
                pending_bytes = EXCLUDED.pending_bytes,
                max_buffer_bytes = EXCLUDED.max_buffer_bytes,
                dropped_events = EXCLUDED.dropped_events,
                rejected_events = EXCLUDED.rejected_events,
                oldest_pending_event_at = EXCLUDED.oldest_pending_event_at,
                last_successful_delivery_at = EXCLUDED.last_successful_delivery_at,
                last_heartbeat_at = NOW(),
                key_prefix = EXCLUDED.key_prefix
            RETURNING (xmax = 0) AS inserted
            """,
            resolved.org_id,
            payload.collector_id,
            hostname,
            developer_identifier,
            collector_version,
            os_platform,
            payload.deployment_mode,
            payload.status,
            payload.pending_events,
            payload.pending_bytes,
            payload.max_buffer_bytes,
            payload.dropped_events,
            payload.rejected_events,
            payload.oldest_pending_event_at,
            payload.last_successful_delivery_at,
            key_prefix,
        )
        inserted = bool(row["inserted"]) if row is not None else False
        repo = getattr(request.app.state, "analytics_repo", None)
        if inserted and repo is not None:
            await repo.record_audit_log(
                org_id=resolved.org_id,
                actor="system (collector)",
                category="collector",
                action="collector.registered",
                entity_type="collector",
                entity_id=payload.collector_id,
                summary=(
                    f'Collector "{payload.collector_id}" registered '
                    f'({hostname or "unknown host"}, {payload.deployment_mode})'
                ),
                changes={
                    "hostname": {"from": None, "to": hostname},
                    "deployment_mode": {"from": None, "to": payload.deployment_mode},
                    "key_prefix": {"from": None, "to": key_prefix},
                },
                connection=conn,
            )

    return {
        "status": "ok",
        "collector_id": payload.collector_id,
        "server_time": datetime.now(UTC).isoformat(),
        "workspace_id": str(resolved.org_id),
        "recommended_heartbeat_interval_sec": 60,
    }
