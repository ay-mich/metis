"""Standalone Metis Redpanda consumer worker entrypoint.

Run dedicated horizontally-scaled ingest workers separate from the stateless
FastAPI OTLP edge:

    INGEST_BACKEND=redpanda METIS_RUN_MODE=worker python -m metis.worker_main
"""

from __future__ import annotations

import asyncio
import json
import logging
import signal
import sys

from metis.config import settings
from metis.db import (
    PartitionManager,
    bootstrap_default_org,
    create_runtime_pool,
    get_default_org_id,
    manage_schema_on_startup,
    run_alembic_migrations,
)
from metis.ingest.worker import IngestWorker
from metis.platform_telemetry import PlatformTelemetryCollector

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("metis.worker_main")


async def _start_worker_health_server(worker: IngestWorker, port: int) -> asyncio.Server | None:
    """Expose lightweight HTTP /healthz and /livez for Docker/ECS worker supervision."""
    if port <= 0:
        return None

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            parts = raw_line.decode("ascii", errors="ignore").split()
            path = parts[1] if len(parts) >= 2 else "/healthz"
            if path == "/livez":
                status_code = 200
                payload = {"status": "ok"}
            else:
                consumer = worker._consumer
                progress = (
                    consumer.progress_status()
                    if consumer is not None
                    else {"worker_state": "unhealthy", "healthy": False}
                )
                status_code = 200 if progress.get("healthy") else 503
                payload = {"status": "ok" if status_code == 200 else "unhealthy", **progress}

            body = json.dumps(payload).encode("utf-8")
            reason = "OK" if status_code == 200 else "Service Unavailable"
            resp = (
                f"HTTP/1.1 {status_code} {reason}\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("ascii") + body
            writer.write(resp)
            await writer.drain()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Worker health request error (%s)", type(exc).__name__)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Worker health close error (%s)", type(exc).__name__)

    server = await asyncio.start_server(_handle, host="127.0.0.1", port=port, limit=1024)
    logger.info("Worker health server listening on loopback port %d", port)
    return server


async def _run_worker() -> int:
    if settings.deployment_mode == "shared" and settings.metis_run_mode != "worker":
        raise RuntimeError("Shared workers must set METIS_RUN_MODE=worker")
    settings.ingest_backend = (
        settings.ingest_backend if settings.ingest_backend in ("redpanda", "kafka") else "redpanda"
    )
    settings.metis_run_mode = "worker"
    settings.validate_stream_security()

    manage_schema = manage_schema_on_startup()
    if manage_schema:
        await asyncio.to_thread(run_alembic_migrations)
    pool = await create_runtime_pool("worker")
    if manage_schema:
        await PartitionManager(pool).ensure_partitions()
        default_org_id = await bootstrap_default_org(pool)
    else:
        default_org_id = await get_default_org_id(pool)
    platform_telemetry = PlatformTelemetryCollector(
        pool,
        default_org_id,
        snapshot_interval_sec=86400.0 * 365,
    )
    worker = IngestWorker(pool, telemetry=platform_telemetry)
    platform_telemetry.worker = worker
    await worker.start()
    await platform_telemetry.start()
    health_server = await _start_worker_health_server(worker, settings.worker_health_port)

    logger.info(
        "Standalone Metis Redpanda worker running (bootstrap=%s, group=%s, topics=%s,%s,%s)",
        settings.kafka_bootstrap_servers,
        settings.kafka_consumer_group,
        settings.kafka_usage_topic,
        settings.kafka_metrics_topic,
        settings.kafka_content_topic,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)

    exit_code = 0
    stop_task = asyncio.create_task(stop_event.wait(), name="metis-worker-stop-wait")
    consumer_task = worker._consumer.task if worker._consumer is not None else None

    try:
        wait_tasks = [stop_task]
        if consumer_task is not None:
            wait_tasks.append(consumer_task)

        done, _pending = await asyncio.wait(wait_tasks, return_when=asyncio.FIRST_COMPLETED)
        if consumer_task is not None and consumer_task in done and not stop_event.is_set():
            exc = consumer_task.exception() if not consumer_task.cancelled() else None
            logger.error(
                "Supervised Redpanda consumer task exited unexpectedly (%s); exiting worker process",
                type(exc).__name__ if exc is not None else "cancelled",
            )
            exit_code = 1
    finally:
        stop_task.cancel()
        timeout = max(2.0, float(settings.worker_shutdown_timeout_sec))
        logger.info("Shutting down Metis Redpanda worker (timeout=%.1fs)...", timeout)
        if health_server is not None:
            health_server.close()
            try:
                await asyncio.wait_for(health_server.wait_closed(), timeout=2.0)
            except TimeoutError:
                pass
        try:
            await asyncio.wait_for(worker.stop(), timeout=timeout)
        except TimeoutError:
            logger.error("Bounded worker shutdown timed out after %.1fs", timeout)
        try:
            await asyncio.wait_for(platform_telemetry.stop(), timeout=5.0)
        except TimeoutError:
            logger.error("Bounded telemetry flush timed out")
        try:
            await asyncio.wait_for(pool.close(), timeout=min(5.0, timeout))
        except TimeoutError:
            logger.error("Bounded DB pool close timed out")

    return exit_code


def main() -> None:
    sys.exit(asyncio.run(_run_worker()))


if __name__ == "__main__":
    main()
