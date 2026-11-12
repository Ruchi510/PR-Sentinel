import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Self

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS handled_deliveries (
    delivery_id TEXT PRIMARY KEY,
    seen_at REAL NOT NULL
)
"""

MEMORY = ":memory:"


class DeliveryLog:
    """Remembers which webhook deliveries were handled, so GitHub can safely redeliver."""

    def __init__(self, connection: aiosqlite.Connection) -> None:
        self._connection = connection

    @classmethod
    @asynccontextmanager
    async def open(cls, path: str) -> AsyncIterator[Self]:
        if path != MEMORY:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(path) as connection:
            await connection.execute(SCHEMA)
            await connection.commit()
            yield cls(connection)

    async def seen(self, delivery_id: str) -> bool:
        """Record a delivery and report whether it had already been recorded.

        The insert and the check are one statement so a redelivery arriving while the first
        is still in flight cannot slip between a read and a write.
        """
        cursor = await self._connection.execute(
            "INSERT OR IGNORE INTO handled_deliveries (delivery_id, seen_at) VALUES (?, ?)",
            (delivery_id, time.time()),
        )
        await self._connection.commit()
        return cursor.rowcount == 0
