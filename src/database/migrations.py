"""
Database migrations for the Event Seating Reservation System.

Creates the seats table with required indexes and seeds 500 seats.
"""

import sqlite3
import asyncio
from datetime import datetime
from typing import Optional
import aiosqlite

# SQL schema for the seats table
SEATS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS seats (
    id INTEGER PRIMARY KEY,
    seat_number INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('available', 'held', 'confirmed')),
    user_id TEXT,
    hold_expires_at TIMESTAMP,
    confirmed_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(seat_number)
);
"""

# Indexes for performance (separate statements)
INDEXES_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_status_seat_number ON seats(status, seat_number);",
    "CREATE INDEX IF NOT EXISTS idx_hold_expires ON seats(hold_expires_at);",
    "CREATE INDEX IF NOT EXISTS idx_user_id ON seats(user_id);",
]

# Enable WAL mode for better concurrent reads
WAL_MODE_SQL = "PRAGMA journal_mode = WAL;"

# Seed SQL for 500 seats
SEED_SQL = """
INSERT OR IGNORE INTO seats (seat_number, status, created_at)
VALUES (?, 'available', ?);
"""


async def create_tables(db_path: str = "data/data.db") -> None:
    """Create the seats table and indexes."""
    async with aiosqlite.connect(db_path) as db:
        await db.execute(WAL_MODE_SQL)
        await db.execute(SEATS_TABLE_SQL)
        for index_sql in INDEXES_SQL:
            await db.execute(index_sql)
        await db.commit()


async def seed_seats(db_path: str = "data/data.db", seat_count: int = 500) -> int:
    """Seed the database with seats in 'available' status."""
    async with aiosqlite.connect(db_path) as db:
        current_time = datetime.utcnow().isoformat()
        seats_data = [(i, current_time) for i in range(1, seat_count + 1)]

        await db.executemany(SEED_SQL, seats_data)
        await db.commit()

        return seat_count


async def run_migrations(db_path: str = "data/data.db") -> dict:
    """
    Run all migrations and seed data.

    Returns a dict with migration results including counts and timestamps.
    """
    start_time = datetime.utcnow()

    # Enable WAL mode at connection level
    async with aiosqlite.connect(db_path) as db:
        await db.execute(WAL_MODE_SQL)
        await db.commit()

    # Create tables
    await create_tables(db_path)

    # Seed seats
    seeded_count = await seed_seats(db_path)

    # Verify the seed
    async with aiosqlite.connect(db_path) as db:
        async with db.execute("SELECT COUNT(*) FROM seats") as cursor:
            count = await cursor.fetchone()
            actual_count = count[0] if count else 0

    end_time = datetime.utcnow()

    return {
        "status": "completed",
        "db_path": db_path,
        "tables_created": ["seats"],
        "indexes_created": [
            "idx_status_seat_number",
            "idx_hold_expires",
            "idx_user_id",
        ],
        "seats_seeded": seeded_count,
        "seats_verified": actual_count,
        "duration_ms": (end_time - start_time).total_seconds() * 1000,
    }


async def ensure_database_initialized(db_path: str = "data/data.db") -> bool:
    """
    Ensure the database exists and is initialized.
    
    Creates the database, tables, indexes, and seeds seats if not already done.
    
    Returns True if initialization was performed, False if already initialized.
    """
    # Check if database exists and has seats
    try:
        status = await get_migration_status(db_path)
        if status["total_seats"] == 500:
            return False  # Already initialized
    except Exception:
        pass  # Database doesn't exist yet
    
    # Run migrations
    await run_migrations(db_path)
    return True


async def get_migration_status(db_path: str = "data/data.db") -> dict:
    """Check current migration status."""
    async with aiosqlite.connect(db_path) as db:
        # Check if seats table exists
        async with db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='seats'"
        ) as cursor:
            table_exists = await cursor.fetchone() is not None

        # Check indexes
        indexes = ["idx_status_seat_number", "idx_hold_expires", "idx_user_id"]
        found_indexes = []
        for idx in indexes:
            async with db.execute(
                f"SELECT name FROM sqlite_master WHERE type='index' AND name='{idx}'"
            ) as cursor:
                if await cursor.fetchone():
                    found_indexes.append(idx)

        # Get seat counts by status
        status_counts = {"available": 0, "held": 0, "confirmed": 0}
        if table_exists:
            async with db.execute(
                "SELECT status, COUNT(*) as count FROM seats GROUP BY status"
            ) as cursor:
                async for row in cursor:
                    status, count = row
                    if status in status_counts:
                        status_counts[status] = count

        # Total seats
        total_seats = sum(status_counts.values())

        # Check WAL mode
        async with db.execute("PRAGMA journal_mode") as cursor:
            wal_mode = await cursor.fetchone()
            wal_enabled = wal_mode[0] == "wal" if wal_mode else False

    return {
        "tables": {"seats": table_exists},
        "indexes": found_indexes,
        "missing_indexes": [idx for idx in indexes if idx not in found_indexes],
        "seats_by_status": status_counts,
        "total_seats": total_seats,
        "wal_enabled": wal_enabled,
    }


def main(db_path: str = "data/data.db") -> None:
    """CLI entry point for running migrations."""
    import asyncio

    print(f"Event Seating Reservation System - Database Migration")
    print(f"DB Path: {db_path}")
    print("-" * 50)

    result = asyncio.run(run_migrations(db_path))

    print(f"Status: {result['status']}")
    print(f"Tables created: {', '.join(result['tables_created'])}")
    print(f"Indexes created: {', '.join(result['indexes_created'])}")
    print(f"Seats seeded: {result['seats_seeded']}")
    print(f"Seats verified: {result['seats_verified']}")
    print(f"Duration: {result['duration_ms']:.2f}ms")


if __name__ == "__main__":
    import sys

    db_path = sys.argv[1] if len(sys.argv) > 1 else "data/data.db"
    main(db_path)
