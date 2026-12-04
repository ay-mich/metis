from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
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
from starlette.concurrency import run_in_threadpool

from metis.auth import (
    IngestKeyCache,
    IngestKeyLookupBusy,
    ResolvedKey,
    extract_bearer_token,
)
from metis.config import settings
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
from metis.tenant import control_connection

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

    def can_allow(self, key: str) -> bool:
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
        return len(bucket) < self.max_requests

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
        self.by_key = SlidingWindowRateLimiter(settings.ingest_key_rate_limit_per_min)
        self.global_limit = SlidingWindowRateLimiter(settings.ingest_global_rate_limit_per_min)
        self.concurrent = asyncio.Semaphore(settings.ingest_max_concurrent_requests)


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
    _enforce_rate_limit(request)
    request.state.resolved_ingest_key = await _authenticate_otlp(request)
    admission = _ingest_admission(request)
    if not admission.global_limit.allow("ingest"):
        raise _rate_limit_response()
    if admission.concurrent.locked():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many concurrent OTLP requests",
            headers={"Retry-After": "5"},
        )
    async with admission.concurrent:
        yield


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
    if not _ingest_admission(request).by_key.allow(str(resolved.key_id)):
        raise _rate_limit_response()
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
        "enabled_agents": enabled_agents,
        "privacy_mode": privacy_mode,
        "capture_content": privacy_mode == "full_capture",
        "default_team": resolved.default_team,
    }
