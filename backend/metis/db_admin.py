"""Run schema upgrades and retention from a dedicated database administration job."""

from __future__ import annotations

import argparse
import asyncio

import asyncpg

from metis.config import settings
from metis.db import PartitionManager, run_alembic_migrations


async def maintain_partitions(database_url: str) -> None:
    async with asyncpg.create_pool(
        dsn=database_url,
        min_size=1,
        max_size=1,
        server_settings={"timezone": "UTC", "search_path": "public", "lock_timeout": "5s"},
    ) as pool:
        manager = PartitionManager(pool)
        await manager.ensure_partitions()
        await manager.drop_expired_partitions()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("migrate", "maintain"))
    operation = parser.parse_args().operation
    if operation == "migrate":
        if not settings.migration_database_url:
            parser.error("MIGRATION_DATABASE_URL is required")
        run_alembic_migrations(settings.migration_database_url)
    else:
        if not settings.maintenance_database_url:
            parser.error("MAINTENANCE_DATABASE_URL is required")
        asyncio.run(maintain_partitions(settings.maintenance_database_url))


if __name__ == "__main__":
    main()
