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
from metis.logging_config import configure_logging
from metis.pipeline_monitor import emit_cloudwatch_metrics, monitor_pipeline
from metis.platform_telemetry import (
    PlatformTelemetryCollector,
    collect_live_runtime,
    render_prometheus_metrics,
)

configure_logging(settings.log_format)
logger = logging.getLogger("metis.worker_main")


def _prometheus_label_value(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _render_worker_metrics(worker: IngestWorker, runtime: dict[str, object]) -> str:
    base = render_prometheus_metrics(runtime)
    consumer = getattr(worker, "_consumer", None)
    progress = (
        consumer.progress_status()
        if consumer is not None
        else {"worker_state": "unhealthy", "healthy": False}
    )
    queue = getattr(worker, "queue", None)
    queue_capacity = queue.maxsize if queue is not None else settings.ingest_queue_size
    worker_healthy = 1 if progress.get("healthy") else 0
    worker_state = _prometheus_label_value(progress.get("worker_state") or "unknown")
    lag_sec = float(progress.get("oldest_unprocessed_event_age_sec") or 0.0)
    messages_consumed = int(progress.get("messages_consumed") or 0)
    dlq_count = int(progress.get("dlq_count") or 0)
    offset_commit_failures = int(progress.get("offset_commit_failures") or 0)
    retention_gap = int(bool(progress.get("retention_gap_detected")))

    extra = [
        "# HELP metis_worker_healthy 1 if the standalone ingest worker consumer is healthy, 0 otherwise.",
        "# TYPE metis_worker_healthy gauge",
        f"metis_worker_healthy {worker_healthy}",
        "# HELP metis_worker_state Current standalone ingest worker state.",
        "# TYPE metis_worker_state gauge",
        f'metis_worker_state{{state="{worker_state}"}} 1',
        "# HELP metis_ingest_queue_capacity Configured maximum in-memory ingest queue capacity.",
        "# TYPE metis_ingest_queue_capacity gauge",
        f"metis_ingest_queue_capacity {queue_capacity}",
        "# HELP metis_worker_lag_seconds Age in seconds of the oldest unprocessed stream event.",
        "# TYPE metis_worker_lag_seconds gauge",
        f"metis_worker_lag_seconds {lag_sec}",
        "# HELP metis_worker_messages_consumed_total Total stream messages consumed by this worker.",
        "# TYPE metis_worker_messages_consumed_total counter",
        f"metis_worker_messages_consumed_total {messages_consumed}",
        "# HELP metis_worker_dlq_events_total Total events routed to the DLQ by this worker.",
        "# TYPE metis_worker_dlq_events_total counter",
        f"metis_worker_dlq_events_total {dlq_count}",
        "# HELP metis_worker_offset_commit_failures_total Total stream offset commit failures in this worker.",
        "# TYPE metis_worker_offset_commit_failures_total counter",
        f"metis_worker_offset_commit_failures_total {offset_commit_failures}",
        "# HELP metis_worker_retention_gap_detected Whether the worker detected unavailable broker offsets.",
        "# TYPE metis_worker_retention_gap_detected gauge",
        f"metis_worker_retention_gap_detected {retention_gap}",
        "# HELP metis_worker_partition_lag_records Broker offsets remaining after the committed offset.",
        "# TYPE metis_worker_partition_lag_records gauge",
        "# HELP metis_worker_partition_stalled_seconds Time with backlog and no committed progress.",
        "# TYPE metis_worker_partition_stalled_seconds gauge",
        "# HELP metis_worker_partition_drain_seconds Estimated time to catch up at the latest net drain rate.",
        "# TYPE metis_worker_partition_drain_seconds gauge",
    ]
    if consumer is not None:
        for tp, sample in sorted(consumer.partition_progress.items()):
            labels = f'topic="{_prometheus_label_value(tp.topic)}",partition="{tp.partition}"'
            extra.append(f"metis_worker_partition_lag_records{{{labels}}} {sample.lag_records}")
            extra.append(f"metis_worker_partition_stalled_seconds{{{labels}}} {sample.stalled_seconds}")
            if sample.estimated_drain_seconds is not None:
                extra.append(f"metis_worker_partition_drain_seconds{{{labels}}} {sample.estimated_drain_seconds}")
    return base + "\n".join(extra) + "\n"


async def _sample_worker_pipeline(worker: IngestWorker) -> None:
    consumer = worker._consumer
    if consumer is None:
        return
    try:
        await consumer.sample_partition_progress()
    except Exception:
        consumer.partition_progress = {}
        emit_cloudwatch_metrics({"WorkerOffsetSampleReady": 0})
        raise
    emit_cloudwatch_metrics({
        "WorkerOffsetSampleReady": int(consumer.connected),
        "WorkerStalledSeconds": max(
            (sample.stalled_seconds for sample in consumer.partition_progress.values()), default=0
        ),
    })
    for tp, sample in consumer.partition_progress.items():
        metrics = {"WorkerLagRecords": sample.lag_records, "WorkerStalledSeconds": sample.stalled_seconds}
        if sample.estimated_drain_seconds is not None:
            metrics["WorkerDrainSeconds"] = sample.estimated_drain_seconds
        emit_cloudwatch_metrics(metrics, Topic=tp.topic, Partition=str(tp.partition))


async def _start_worker_health_server(worker: IngestWorker, port: int) -> asyncio.Server | None:
    """Expose lightweight HTTP /healthz, /livez, and /metrics for Docker/ECS worker supervision."""
    if port <= 0:
        return None

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            parts = raw_line.decode("ascii", errors="ignore").split()
            raw_target = parts[1] if len(parts) >= 2 else "/healthz"
            path = raw_target.split("?", 1)[0]

            if path == "/metrics":
                if not settings.metrics_enabled:
                    status_code = 404
                    reason = "Not Found"
                    content_type = "application/json"
                    body = json.dumps({"detail": "Not found"}).encode("utf-8")
                else:
                    pool = getattr(worker, "pool", None)
                    runtime = await collect_live_runtime(pool, worker)
                    status_code = 200
                    reason = "OK"
                    content_type = "text/plain; version=0.0.4; charset=utf-8"
                    body = _render_worker_metrics(worker, runtime).encode("utf-8")
            else:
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
                    status = "degraded" if progress.get("retention_gap_detected") else "ok"
                    payload = {"status": status if status_code == 200 else "unhealthy", **progress}

                reason = "OK" if status_code == 200 else "Service Unavailable"
                content_type = "application/json"
                body = json.dumps(payload).encode("utf-8")

            resp = (
                f"HTTP/1.1 {status_code} {reason}\r\n"
                f"Content-Type: {content_type}\r\n"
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
    monitor_task = asyncio.create_task(
        monitor_pipeline(lambda: _sample_worker_pipeline(worker)), name="metis-worker-pipeline-monitor"
    )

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
        monitor_task.cancel()
        await asyncio.gather(monitor_task, return_exceptions=True)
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
