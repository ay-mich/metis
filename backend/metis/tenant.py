from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import asyncpg

from metis.config import settings


@asynccontextmanager
async def _scoped_connection(
    pool: asyncpg.Pool, setting: str, value: str, *, transaction: bool
) -> AsyncIterator[asyncpg.Connection]:
    async with pool.acquire() as conn:
        if settings.deployment_mode == "shared" or transaction:
            async with conn.transaction():
                if settings.deployment_mode == "shared":
                    await conn.execute("SELECT set_config($1, $2, true)", setting, value)
                yield conn
        else:
            yield conn


def tenant_connection(pool: asyncpg.Pool, org_id: UUID, *, transaction: bool = False):
    return _scoped_connection(pool, "metis.tenant_id", str(org_id), transaction=transaction)


def control_connection(pool: asyncpg.Pool, *, transaction: bool = False):
    """Only for lookups or provisioning before a tenant has been identified."""
    return _scoped_connection(pool, "metis.control_plane", "on", transaction=transaction)
