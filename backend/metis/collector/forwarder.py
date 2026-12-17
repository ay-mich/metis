"""Resilient async forwarder, state machine, and heartbeat loop for the Metis collector."""

from __future__ import annotations

import asyncio
import logging
import platform
import random
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

import httpx
from pydantic import BaseModel

from metis import __version__
from metis.collector.config import (
    AGENT_CONFIG_CACHE_FILENAME,
    INGEST_KEY_FILENAME,
    CollectorConfig,
    ingest_key_prefix,
    store_secret,
)
from metis.collector.sanitizer import SanitizedBatch
from metis.collector.storage import EncryptedDiskQueue, QueuedBatch

logger = logging.getLogger("metis.collector.forwarder")

CollectorState = Literal[
    "healthy", "retrying", "degraded", "recovering", "auth_error", "paused"
]


class CollectorHeartbeatRequest(BaseModel):
    """JSON payload posted to POST /v1/collectors/heartbeat."""

    collector_id: str
    hostname: str = ""
    developer_identifier: str | None = None
    collector_version: str = ""
    os_platform: str = ""
    deployment_mode: Literal["local", "gateway"] = "local"
    status: Literal[
        "healthy", "degraded", "offline", "paused", "auth_error", "recovering"
    ] = "healthy"
    pending_events: int = 0
    pending_bytes: int = 0
    max_buffer_bytes: int = 536_870_912
    dropped_events: int = 0
    rejected_events: int = 0
    oldest_pending_event_at: datetime | None = None
    last_successful_delivery_at: datetime | None = None


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _parse_retry_after(header_val: str | None) -> float | None:
    if not header_val:
        return None
    try:
        parsed = float(header_val.strip())
    except ValueError:
        return None
    return parsed if parsed > 0 else None


class CollectorForwarder:
    """Delivers sanitized OTLP batches from EncryptedDiskQueue to Metis upstream."""

    def __init__(
        self,
        config: CollectorConfig,
        storage: EncryptedDiskQueue,
        ingest_key: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._config = config.model_copy(deep=True)
        self._storage = storage
        self._ingest_key = ingest_key
        storage.bind_destination(config.upstream_url, ingest_key)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=5.0),
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=60.0),
        )
        self._clock = clock or time.time
        self._sleep = sleep_fn or asyncio.sleep
        self._rng = rng or random.Random()

        backlog = storage.restore_backlog(self._clock())
        self._state: CollectorState = "recovering" if backlog else "healthy"
        self._replay_interval = 1.0 / config.replay_max_batches_per_sec
        self._next_replay_at = self._clock() + (
            self._rng.uniform(0, config.recovery_jitter_max_sec) if backlog else 0
        )
        self._consecutive_failures = 0
        self._next_probe_at = 0.0
        self._started_at = self._clock()
        self._last_success_at: float | None = None
        self._last_error: str | None = None
        self._outage_started_at: float | None = None
        self._degraded_logged = False
        self._auth_error_logged = False
        self._last_offline_log_ts = 0.0
        self._last_buffer_warn_ts = 0.0
        self._recovery_delivered_events = 0
        self._rejected_events = 0

        self._wake_event = asyncio.Event()
        self._delivery_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._delivery_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None

    @property
    def state(self) -> CollectorState:
        return self._state

    @property
    def ingest_key(self) -> str:
        return self._ingest_key

    @property
    def http_client(self) -> httpx.AsyncClient:
        return self._client

    def start(self) -> None:
        """Start background delivery and heartbeat tasks if not already running."""
        self._stop_event.clear()
        if self._delivery_task is None or self._delivery_task.done():
            self._delivery_task = asyncio.create_task(self._delivery_loop())
        if self._heartbeat_task is None or self._heartbeat_task.done():
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    async def stop(self) -> None:
        """Stop background tasks and close owned HTTP client."""
        self._stop_event.set()
        self._wake_event.set()
        tasks = [
            t for t in (self._delivery_task, self._heartbeat_task) if t is not None
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._delivery_task = None
        self._heartbeat_task = None
        if self._owns_client:
            await self._client.aclose()

    def pause(self) -> CollectorState:
        """Pause upstream delivery while continuing local buffering."""
        self._state = "paused"
        return self._state

    async def _verified_workspace(self, token: str) -> str:
        try:
            response = await self._client.get(
                f"{self._config.upstream_url}/v1/agent-config",
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            return str(UUID(response.json()["workspace_id"]))
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            raise ValueError("Cannot verify workspace for credential rotation") from exc

    async def resume(self, new_ingest_key: str | None = None) -> CollectorState:
        """Resume delivery, optionally updating and persisting a new ingest key."""
        if new_ingest_key is not None:
            cleaned = new_ingest_key.strip()
            if not cleaned:
                raise ValueError("ingest_key must not be empty")
            async with self._delivery_lock:
                original = await asyncio.to_thread(
                    self._storage.workspace
                ) or await self._verified_workspace(self._ingest_key)
                if await self._verified_workspace(cleaned) != original:
                    raise ValueError("Replacement key belongs to another workspace")
                await asyncio.to_thread(self._storage.workspace, original)
                old = self._ingest_key
                await asyncio.to_thread(
                    self._storage.bind_destination,
                    self._config.upstream_url,
                    cleaned,
                    previous_key=old,
                )
                try:
                    store_secret(self._config, INGEST_KEY_FILENAME, cleaned)
                except Exception:
                    await asyncio.to_thread(
                        self._storage.bind_destination,
                        self._config.upstream_url,
                        old,
                        previous_key=cleaned,
                    )
                    raise
                self._ingest_key = cleaned
                (self._config.data_dir / AGENT_CONFIG_CACHE_FILENAME).unlink(
                    missing_ok=True
                )

        now = self._clock()
        self._consecutive_failures = 0
        self._next_probe_at = 0.0
        await asyncio.to_thread(self._storage.reset_backoff, now=now)
        self._auth_error_logged = False
        self._degraded_logged = False
        self._last_error = None
        stats = await asyncio.to_thread(self._storage.stats, now=now)
        if stats.queued_batches > 0:
            self._state = "recovering"
            self._recovery_delivered_events = 0
        else:
            self._state = "healthy"
        self._wake_event.set()
        return self._state

    async def ingest_async(
        self,
        batch: SanitizedBatch,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[bool, int]:
        result = await asyncio.to_thread(
            self._enqueue, batch, extra_headers=extra_headers
        )
        if result[0]:
            self._wake_event.set()
        return result

    def ingest_batch(
        self,
        batch: SanitizedBatch,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[bool, int]:
        accepted, dropped = self._enqueue(batch, extra_headers=extra_headers)
        if accepted:
            self._wake_event.set()
        return accepted, dropped

    def _enqueue(
        self,
        batch: SanitizedBatch,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[bool, int]:
        """Enqueue a sanitized batch with live priority when healthy/recovering."""
        now = self._clock()
        priority = 0 if self._state in ("healthy", "recovering") else 1
        accepted, dropped = self._storage.enqueue(
            batch, priority=priority, extra_headers=extra_headers, now=now
        )
        if not accepted:
            self._rejected_events += batch.event_count
        stats = self._storage.stats(now=now)
        if (
            stats.buffer_utilization_pct >= self._config.buffer_warning_pct
            and now - self._last_buffer_warn_ts >= self._config.offline_log_interval_sec
        ):
            logger.warning(
                "Collector buffer at %.1f%% capacity (%s/%s bytes).",
                stats.buffer_utilization_pct,
                stats.queued_bytes,
                stats.max_buffer_bytes,
            )
            self._last_buffer_warn_ts = now
        return accepted, dropped

    async def flush_now(self, timeout_sec: float = 15.0) -> dict[str, Any]:
        """Attempt immediate delivery of queued batches up to *timeout_sec*."""
        if self._state in ("paused", "auth_error"):
            stats = await asyncio.to_thread(self._storage.stats, now=self._clock())
            return {
                "flushed": False,
                "reason": self._state,
                "remaining_batches": stats.queued_batches,
                "remaining_events": stats.queued_events,
                "state": self._state,
            }

        now = self._clock()
        self._next_probe_at = 0.0
        await asyncio.to_thread(self._storage.reset_backoff, now=now)
        deadline = now + max(0.1, float(timeout_sec))
        while self._clock() < deadline:
            if self._state in ("paused", "auth_error"):
                break
            processed = await self.step_once()
            stats = await asyncio.to_thread(self._storage.stats, now=self._clock())
            if stats.queued_batches == 0:
                return {
                    "flushed": True,
                    "remaining_batches": 0,
                    "remaining_events": 0,
                    "state": self._state,
                }
            if not processed and self._next_replay_at > self._clock():
                await self._sleep(
                    max(0, min(deadline, self._next_replay_at) - self._clock())
                )
                continue
            if not processed or self._state in (
                "retrying",
                "degraded",
                "auth_error",
                "paused",
            ):
                break

        stats = await asyncio.to_thread(self._storage.stats, now=self._clock())
        return {
            "flushed": stats.queued_batches == 0,
            "reason": None if stats.queued_batches == 0 else self._state,
            "remaining_batches": stats.queued_batches,
            "remaining_events": stats.queued_events,
            "state": self._state,
        }

    def _compute_backoff(self, retry_after: float | None) -> float:
        exponent = max(0, self._consecutive_failures - 1)
        base = min(
            self._config.max_retry_delay_sec,
            self._config.initial_retry_delay_sec * (2**exponent),
        )
        delay = base * self._rng.uniform(0.5, 1.0)
        if retry_after is not None:
            delay = min(self._config.max_retry_delay_sec, max(delay, retry_after))
        return delay

    async def _handle_transient_failure(
        self,
        item: QueuedBatch,
        now: float,
        *,
        error_label: str,
        retry_after: float | None,
    ) -> None:
        self._consecutive_failures += 1
        self._last_error = error_label

        if self._consecutive_failures >= self._config.degraded_failure_threshold:
            if self._state != "degraded":
                self._state = "degraded"
                if self._outage_started_at is None:
                    self._outage_started_at = now
                    await asyncio.to_thread(self._storage.set_outage_started, now)
                if not self._degraded_logged:
                    self._degraded_logged = True
                    self._last_offline_log_ts = now
                    logger.warning("Metis unavailable. Buffering locally.")

            delay = self._config.degraded_probe_interval_sec
            if retry_after is not None:
                delay = min(self._config.max_retry_delay_sec, max(delay, retry_after))
            if now - self._last_offline_log_ts >= self._config.offline_log_interval_sec:
                stats = await asyncio.to_thread(self._storage.stats, now=now)
                outage_start = self._outage_started_at or now
                logger.warning(
                    "Offline for %s. %s events queued.",
                    _format_duration(now - outage_start),
                    stats.queued_events,
                )
                self._last_offline_log_ts = now
        else:
            self._state = "retrying"
            delay = self._compute_backoff(retry_after)

        next_at = now + delay
        self._next_probe_at = next_at
        await asyncio.to_thread(self._storage.nack, item.id, next_attempt_at=next_at)

    async def step_once(self) -> bool:
        """Lease and attempt to deliver a single batch. Returns True if a batch was attempted."""
        async with self._delivery_lock:
            now = self._clock()
            if self._state in ("paused", "auth_error"):
                return False
            if now < self._next_probe_at:
                return False

            item = await asyncio.to_thread(
                self._storage.lease_next, now=now, live_only=now < self._next_replay_at
            )
            if item is None:
                if (
                    self._state == "recovering"
                    and not (
                        await asyncio.to_thread(self._storage.stats, now=now)
                    ).queued_batches
                ):
                    logger.info(
                        "Recovery complete. %s events delivered.",
                        self._recovery_delivered_events,
                    )
                    self._recovery_delivered_events = 0
                    self._state = "healthy"
                return False

            is_replay = item.priority != 0 or (
                self._state in ("degraded", "recovering") and item.attempts > 1
            )
            headers = {
                **item.extra_headers,
                "Authorization": f"Bearer {self._ingest_key}",
                "Content-Type": item.content_type,
                "Content-Encoding": "gzip",
                "X-Metis-Collector-Id": self._config.collector_id,
                "X-Metis-Traffic-Class": "replay" if is_replay else "live",
            }
            url = f"{self._config.upstream_url}/v1/{item.signal}"
            try:
                resp = await self._client.post(
                    url, content=item.payload_gzip, headers=headers
                )
            except (httpx.HTTPError, OSError, TimeoutError) as exc:
                await self._handle_transient_failure(
                    item,
                    now,
                    error_label=type(exc).__name__,
                    retry_after=None,
                )
                return True

            if 200 <= resp.status_code < 300:
                await self._handle_delivery_success(item, now)
                return True

            if resp.status_code in (401, 403):
                await asyncio.to_thread(self._storage.record_auth_error)
                await asyncio.to_thread(
                    self._storage.nack, item.id, next_attempt_at=now
                )
                self._state = "auth_error"
                self._last_error = f"HTTP {resp.status_code}"
                if not self._auth_error_logged:
                    self._auth_error_logged = True
                    logger.error(
                        "Authentication failed with ingest key %s (HTTP %s). "
                        "Delivery suspended; run 'metis collector resume' with a valid key.",
                        ingest_key_prefix(self._ingest_key),
                        resp.status_code,
                    )
                return True

            if resp.status_code in (400, 413, 415):
                await asyncio.to_thread(
                    self._storage.drop_invalid, item.id, item.event_count
                )
                self._rejected_events += item.event_count
                self._last_error = f"HTTP {resp.status_code}"
                logger.warning(
                    "Upstream rejected %s batch with HTTP %s; dropped %s events.",
                    item.signal,
                    resp.status_code,
                    item.event_count,
                )
                return True

            retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
            if is_replay and resp.status_code == 429:
                # A replay-specific throttle must never suspend live delivery.
                self._replay_interval = min(60.0, self._replay_interval * 2)
                self._next_replay_at = (
                    self._clock()
                    + max(retry_after or 0, self._replay_interval)
                    + self._rng.random()
                )
                await asyncio.to_thread(
                    self._storage.nack, item.id, next_attempt_at=self._next_replay_at
                )
                return True
            await self._handle_transient_failure(
                item,
                now,
                error_label=f"HTTP {resp.status_code}",
                retry_after=retry_after,
            )
            return True

    async def _handle_delivery_success(self, item: QueuedBatch, now: float) -> None:
        await asyncio.to_thread(self._storage.ack, item.id, item.event_count, now=now)
        if item.priority:
            self._next_replay_at = self._clock() + self._replay_interval
            self._replay_interval = max(
                1 / self._config.replay_max_batches_per_sec,
                self._replay_interval * 0.95,
            )
        self._last_success_at = now
        self._last_error = None
        prev_state = self._state
        self._consecutive_failures = 0
        self._next_probe_at = 0.0
        self._degraded_logged = False
        self._outage_started_at = None

        if prev_state == "degraded":
            jitter = (
                self._rng.uniform(0.0, self._config.recovery_jitter_max_sec)
                if self._config.recovery_jitter_max_sec > 0
                else 0.0
            )
            if jitter > 0:
                self._next_replay_at = max(self._next_replay_at, self._clock() + jitter)
            if self._state == "paused":
                return
            self._state = "recovering"
            self._recovery_delivered_events = item.event_count
            await asyncio.to_thread(self._storage.clear_outage_started)
            logger.info("Connection restored. Replaying backlog.")
        elif prev_state == "recovering":
            self._recovery_delivered_events += item.event_count
        elif prev_state == "retrying":
            await asyncio.to_thread(self._storage.clear_outage_started)
            if (
                await asyncio.to_thread(self._storage.stats, now=now)
            ).queued_batches > 0:
                self._state = "recovering"
                self._recovery_delivered_events = item.event_count
                logger.info("Connection restored. Replaying backlog.")
            else:
                self._state = "healthy"

        if (
            self._state == "recovering"
            and not (
                await asyncio.to_thread(self._storage.stats, now=now)
            ).queued_batches
        ):
            logger.info(
                "Recovery complete. %s events delivered.",
                self._recovery_delivered_events,
            )
            self._recovery_delivered_events = 0
            self._state = "healthy"

    async def send_heartbeat_once(self) -> bool:
        """Send a single heartbeat to POST /v1/collectors/heartbeat if permitted."""
        if self._state == "auth_error":
            return False
        now = self._clock()
        stats = await asyncio.to_thread(self._storage.stats, now=now)
        heartbeat_status: Literal[
            "healthy", "degraded", "offline", "paused", "auth_error", "recovering"
        ] = "degraded" if self._state == "retrying" else self._state
        oldest_pending = (
            datetime.fromtimestamp(stats.oldest_event_ts, tz=UTC)
            if stats.oldest_event_ts is not None and stats.queued_events > 0
            else None
        )
        last_delivery = (
            datetime.fromtimestamp(stats.last_delivery_at, tz=UTC)
            if stats.last_delivery_at is not None
            else None
        )
        payload = CollectorHeartbeatRequest(
            collector_id=self._config.collector_id,
            hostname=self._config.hostname,
            developer_identifier=self._config.developer_identifier,
            collector_version=__version__,
            os_platform=platform.system().lower() or "unknown",
            deployment_mode=self._config.deployment_mode,
            status=heartbeat_status,
            pending_events=stats.queued_events,
            pending_bytes=stats.queued_bytes,
            max_buffer_bytes=stats.max_buffer_bytes,
            dropped_events=stats.total_dropped_events,
            rejected_events=self._rejected_events,
            oldest_pending_event_at=oldest_pending,
            last_successful_delivery_at=last_delivery,
        )
        headers = {
            "Authorization": f"Bearer {self._ingest_key}",
            "X-Metis-Collector-Id": self._config.collector_id,
        }
        try:
            resp = await self._client.post(
                f"{self._config.upstream_url}/v1/collectors/heartbeat",
                json=payload.model_dump(mode="json"),
                headers=headers,
            )
        except (httpx.HTTPError, OSError, TimeoutError):
            return False
        if resp.status_code in (401, 403):
            await asyncio.to_thread(self._storage.record_auth_error)
            self._state = "auth_error"
            self._last_error = f"HTTP {resp.status_code}"
            if not self._auth_error_logged:
                self._auth_error_logged = True
                logger.error(
                    "Heartbeat authentication failed with ingest key %s (HTTP %s). "
                    "Delivery suspended; run 'metis collector resume' with a valid key.",
                    ingest_key_prefix(self._ingest_key),
                    resp.status_code,
                )
            return False
        if resp.is_success and resp.content:
            data = resp.json()
            workspace = data.get("workspace_id") if isinstance(data, dict) else None
            if workspace:
                try:
                    await asyncio.to_thread(
                        self._storage.workspace, str(UUID(workspace))
                    )
                except ValueError:
                    self._state = "auth_error"
                    self._last_error = "Workspace mismatch"
                    return False
        return resp.is_success

    async def _delivery_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                processed = await self.step_once()
                if processed:
                    continue
                now = self._clock()
                wait_sec = 1.0
                if self._next_replay_at > now:
                    wait_sec = min(wait_sec, self._next_replay_at - now)
                if self._next_probe_at > now and self._state in (
                    "retrying",
                    "degraded",
                ):
                    wait_sec = min(5.0, max(0.05, self._next_probe_at - now))
                self._wake_event.clear()
                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=wait_sec)
                except TimeoutError:
                    pass
            except asyncio.CancelledError:
                raise
            except (
                httpx.HTTPError,
                OSError,
                TimeoutError,
                ValueError,
                RuntimeError,
            ) as exc:
                logger.warning(
                    "Unexpected error in collector delivery loop (%s)",
                    type(exc).__name__,
                )
                await self._sleep(1.0)

    async def _heartbeat_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.send_heartbeat_once()
                await self._sleep(self._config.heartbeat_interval_sec)
            except asyncio.CancelledError:
                raise
            except (
                httpx.HTTPError,
                OSError,
                TimeoutError,
                ValueError,
                RuntimeError,
            ) as exc:
                logger.debug("Heartbeat loop error (%s)", type(exc).__name__)
                await self._sleep(self._config.heartbeat_interval_sec)

    def status_snapshot(self) -> dict[str, Any]:
        """Return sanitized collector status and queue metrics."""
        now = self._clock()
        stats = self._storage.stats(now=now)
        return {
            "collector_id": self._config.collector_id,
            "collector_version": __version__,
            "daemon_running": True,
            "state": self._state,
            "deployment_mode": self._config.deployment_mode,
            "upstream_url": self._config.upstream_url,
            "listen_host": self._config.listen_host,
            "listen_port": self._config.listen_port,
            "key_prefix": ingest_key_prefix(self._ingest_key),
            "consecutive_failures": self._consecutive_failures,
            "last_success_at": self._last_success_at,
            "last_error": self._last_error,
            "uptime_sec": round(max(0.0, now - self._started_at), 3),
            "queue": {
                "queued_batches": stats.queued_batches,
                "queued_events": stats.queued_events,
                "queued_bytes": stats.queued_bytes,
                "max_buffer_bytes": stats.max_buffer_bytes,
                "buffer_utilization_pct": stats.buffer_utilization_pct,
                "oldest_queued_at": stats.oldest_queued_at,
                "oldest_event_ts": stats.oldest_event_ts,
                "total_enqueued_events": stats.total_enqueued_events,
                "total_delivered_events": stats.total_delivered_events,
                "total_dropped_events": stats.total_dropped_events,
                "evictions_size": stats.evictions_size,
                "evictions_ttl": stats.evictions_ttl,
                "auth_errors": stats.auth_errors,
                "outage_started_at": stats.outage_started_at,
                "last_delivery_at": stats.last_delivery_at,
            },
        }

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Return extended non-sensitive diagnostics for troubleshooting."""
        snapshot = self.status_snapshot()
        cache_path = self._config.data_dir / AGENT_CONFIG_CACHE_FILENAME
        snapshot["config"] = {
            "data_dir": str(self._config.data_dir),
            "use_os_keyring": self._config.use_os_keyring,
            "eviction_policy": self._config.eviction_policy,
            "max_retention_days": self._config.max_retention_days,
            "buffer_warning_pct": self._config.buffer_warning_pct,
            "degraded_failure_threshold": self._config.degraded_failure_threshold,
            "degraded_probe_interval_sec": self._config.degraded_probe_interval_sec,
            "replay_max_batches_per_sec": self._config.replay_max_batches_per_sec,
            "heartbeat_interval_sec": self._config.heartbeat_interval_sec,
            "hostname": self._config.hostname,
            "developer_identifier": self._config.developer_identifier,
        }
        snapshot["storage"] = {
            "db_size_bytes": self._storage.db_size_bytes(),
            "agent_config_cached": cache_path.exists(),
        }
        return snapshot
