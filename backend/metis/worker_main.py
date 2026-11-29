"""Standalone Metis Redpanda consumer worker entrypoint.

Run dedicated horizontally-scaled ingest workers separate from the stateless
FastAPI OTLP edge:

    INGEST_BACKEND=redpanda METIS_RUN_MODE=worker python -m metis.worker_main
"""

from __future__ import annotations

import asyncio
import logging
import signal

import asyncpg

from metis.config import settings
from metis.db import PartitionManager, run_alembic_migrations
from metis.ingest.worker import IngestWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("metis.worker_main")


async def _run_worker() -> None:
    settings.ingest_backend = (
        settings.ingest_backend if settings.ingest_backend in ("redpanda", "kafka") else "redpanda"
    )
    settings.metis_run_mode = "worker"

    run_alembic_migrations()
    pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=2,
        max_size=15,
        server_settings={"timezone": "UTC"},
    )
    partition_mgr = PartitionManager(pool)
    await partition_mgr.ensure_partitions()

    worker = IngestWorker(pool)
    await worker.start()
    logger.info(
        "Standalone Metis Redpanda worker running (bootstrap=%s, group=%s, topic=%s)",
        settings.kafka_bootstrap_servers,
        settings.kafka_consumer_group,
        settings.kafka_events_topic,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)

    try:
        await stop_event.wait()
    finally:
        logger.info("Shutting down Metis Redpanda worker...")
        await worker.stop()
        await pool.close()


def main() -> None:
    asyncio.run(_run_worker())


if __name__ == "__main__":
    main()
