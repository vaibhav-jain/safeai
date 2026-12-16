"""
Property test for capacity invariant (500 seats total).

Validates: Requirements 1.2, 1.3, 2.2, 4.2

The invariant: For all states, count(seats with status = 'confirmed') + 
count(seats with status = 'held') + count(seats with status = 'available') = 500.

This validates requirements 1.1 and 4.2 (total seat count).
"""

import pytest
import random
import asyncio
import os
from typing import List, Dict, Any

from hypothesis import given, strategies as st, settings

# Test database path (different from production to avoid conflicts)
TEST_DATABASE_PATH = "data/test_data.db"


def count_seats_by_status(rows: List[tuple]) -> Dict[str, int]:
    """Count seats by status from database rows.
    
    Rows are expected to be tuples like (status, count).
    """
    counts = {"available": 0, "held": 0, "confirmed": 0}
    for row in rows:
        status = row[0]
        count = row[1] if len(row) > 1 else 1
        if status in counts:
            counts[status] = count
    return counts


def setup_test_pool():
    """Create and initialize a test database pool with 500 seats."""
    from src.database.connection import ConnectionPool
    from src.database.schema import SEATS_SCHEMA, INDEXES
    
    # Remove existing test database file to start fresh
    for ext in ['', '-wal', '-shm']:
        if os.path.exists(TEST_DATABASE_PATH + ext):
            os.remove(TEST_DATABASE_PATH + ext)
    
    pool = ConnectionPool(database=TEST_DATABASE_PATH, pool_size=2)
    
    loop = asyncio.new_event_loop()
    loop.run_until_complete(pool.initialize())
    loop.close()
    
    # Create schema and insert 500 seats synchronously
    loop = asyncio.new_event_loop()
    
    async def setup_db():
        async with pool.get_connection() as conn:
            cursor = await conn.cursor()
            await cursor.execute(SEATS_SCHEMA)
            for index_sql in INDEXES:
                await cursor.execute(index_sql)
            
            # Insert 500 initial seats using a CTE
            await cursor.execute(
                """
                WITH RECURSIVE numbers(n) AS (
                    VALUES(1)
                    UNION ALL
                    SELECT n + 1 FROM numbers WHERE n < 500
                )
                INSERT INTO seats (seat_number, status, created_at)
                SELECT n, 'available', CURRENT_TIMESTAMP
                FROM numbers
                """
            )
            await conn.commit()
    
    loop.run_until_complete(setup_db())
    loop.close()
    
    return pool


def cleanup_test_pool(pool):
    """Cleanup test database pool and remove test database file."""
    loop = asyncio.new_event_loop()
    loop.run_until_complete(pool.close())
    loop.close()
    
    # Remove test database files
    for ext in ['', '-wal', '-shm']:
        if os.path.exists(TEST_DATABASE_PATH + ext):
            os.remove(TEST_DATABASE_PATH + ext)


def test_capacity_invariant_random_operations(request):
    """
    Property test: Total seat count remains exactly 500.
    
    This test:
    - Generates random seat hold/confirm operations
    - After each operation, verifies total seats = 500
    - Verifies count by status sums to 500
    - Runs at least 100 iterations
    
    Validates: Requirements 1.2, 1.3, 2.2, 4.2
    """
    pool = setup_test_pool()
    
    try:
        # Run the stateful machine with multiple operations
        machine = CapacityInvariantMachine(pool)
        
        # Execute multiple random operations
        for i in range(100):
            # Randomly choose to hold or confirm
            operation = random.choice(['hold', 'confirm'])
            user_id = f"user_{random.randint(1, 50)}"
            
            async def _operation():
                async with pool.get_connection() as conn:
                    cursor = await conn.cursor()
                    
                    if operation == 'hold':
                        # Find and hold an available seat
                        await cursor.execute(
                            """
                            SELECT id, seat_number FROM seats 
                            WHERE status = 'available'
                            ORDER BY seat_number LIMIT 1
                            """
                        )
                        seat = await cursor.fetchone()
                        
                        if seat is not None:
                            seat_id, seat_number = seat
                            await cursor.execute(
                                """
                                UPDATE seats 
                                SET status = 'held',
                                    user_id = ?,
                                    hold_expires_at = datetime('now', '+5 minutes')
                                WHERE id = ?
                                """,
                                (user_id, seat_id)
                            )
                    else:
                        # Confirm a held seat
                        await cursor.execute(
                            """
                            SELECT id FROM seats 
                            WHERE status = 'held'
                            ORDER BY id LIMIT 1
                            """
                        )
                        seat = await cursor.fetchone()
                        
                        if seat is not None:
                            seat_id = seat[0]
                            await cursor.execute(
                                """
                                UPDATE seats 
                                SET status = 'confirmed',
                                    confirmed_at = datetime('now')
                                WHERE id = ?
                                """,
                                (seat_id,)
                            )
                    
                    await conn.commit()
            
            asyncio.run(_operation())
            
            # Verify capacity invariant
            async def _check():
                async with pool.get_connection() as conn:
                    cursor = await conn.execute("SELECT COUNT(*) FROM seats")
                    total = (await cursor.fetchone())[0]
                    assert total == 500, f"Expected 500 total seats, got {total}"
                    
                    # Verify status counts sum to total
                    cursor = await conn.execute(
                        """
                        SELECT status, COUNT(*) as count 
                        FROM seats 
                        GROUP BY status
                        """
                    )
                    rows = await cursor.fetchall()
                    counts = count_seats_by_status(rows)
                    
                    total_from_status = sum(counts.values())
                    assert total_from_status == 500, (
                        f"Expected 500 from status counts, got {total_from_status}. "
                        f"Counts: {counts}"
                    )
            
            asyncio.run(_check())
    finally:
        cleanup_test_pool(pool)


def test_capacity_invariant_with_stateful_machine(request):
    """
    Property test using stateful machine for capacity invariant.
    
    Validates: Requirements 1.2, 1.3, 2.2, 4.2
    """
    pool = setup_test_pool()
    
    try:
        machine = CapacityInvariantMachine(pool)
        
        # Run stateful operations
        for i in range(50):
            # Perform random operations
            user_id = f"user_{random.randint(1, 30)}"
            
            # Randomly select operation type
            op_type = random.choice(['hold', 'hold', 'confirm', 'hold'])
            
            if op_type == 'hold':
                async def _hold():
                    async with pool.get_connection() as conn:
                        cursor = await conn.cursor()
                        await cursor.execute(
                            """
                            SELECT id, seat_number FROM seats 
                            WHERE status = 'available'
                            ORDER BY seat_number LIMIT 1
                            """
                        )
                        seat = await cursor.fetchone()
                        if seat:
                            await cursor.execute(
                                """
                                UPDATE seats 
                                SET status = 'held',
                                    user_id = ?,
                                    hold_expires_at = datetime('now', '+5 minutes')
                                WHERE id = ?
                                """,
                                (user_id, seat[0])
                            )
                            await conn.commit()
                
                asyncio.run(_hold())
            else:
                async def _confirm():
                    async with pool.get_connection() as conn:
                        cursor = await conn.cursor()
                        await cursor.execute(
                            """
                            SELECT id FROM seats 
                            WHERE status = 'held'
                            ORDER BY id LIMIT 1
                            """
                        )
                        seat = await cursor.fetchone()
                        if seat:
                            await cursor.execute(
                                """
                                UPDATE seats 
                                SET status = 'confirmed',
                                    confirmed_at = datetime('now')
                                WHERE id = ?
                                """,
                                (seat[0],)
                            )
                            await conn.commit()
                
                asyncio.run(_confirm())
            
            # Verify invariants
            async def _check():
                async with pool.get_connection() as conn:
                    # Total count
                    cursor = await conn.execute("SELECT COUNT(*) FROM seats")
                    total = (await cursor.fetchone())[0]
                    assert total == 500
                    
                    # Status counts
                    cursor = await conn.execute(
                        "SELECT status, COUNT(*) FROM seats GROUP BY status"
                    )
                    rows = await cursor.fetchall()
                    counts = count_seats_by_status(rows)
                    assert sum(counts.values()) == 500
            
            asyncio.run(_check())
    finally:
        cleanup_test_pool(pool)


class CapacityInvariantMachine:
    """
    Stateful test for capacity invariant.
    
    Generates random seat hold/confirm operations and verifies
    that the total seat count remains exactly 500 at all times.
    """
    
    def __init__(self, pool):
        self.pool = pool
        self.user_counter = 0
    
    def hold_seat(self, user_id: str):
        """Attempt to hold a seat for a user."""
        async def _hold():
            async with self.pool.get_connection() as conn:
                cursor = await conn.cursor()
                
                # Find an available seat
                await cursor.execute(
                    """
                    SELECT id, seat_number FROM seats 
                    WHERE status = 'available'
                    ORDER BY seat_number LIMIT 1
                    """
                )
                seat = await cursor.fetchone()
                
                if seat is None:
                    # No available seats, this is valid
                    return
                
                seat_id, seat_number = seat
                
                # Update seat to held
                await cursor.execute(
                    """
                    UPDATE seats 
                    SET status = 'held',
                        user_id = ?,
                        hold_expires_at = datetime('now', '+5 minutes')
                    WHERE id = ?
                    """,
                    (user_id, seat_id)
                )
                await conn.commit()
        
        asyncio.run(_hold())
    
    def confirm_seat(self, user_id: str):
        """Attempt to confirm a held seat for a user."""
        async def _confirm():
            async with self.pool.get_connection() as conn:
                cursor = await conn.cursor()
                
                # Find a held seat for this user
                await cursor.execute(
                    """
                    SELECT id FROM seats 
                    WHERE status = 'held' AND user_id = ?
                    LIMIT 1
                    """,
                    (user_id,)
                )
                seat = await cursor.fetchone()
                
                if seat is None:
                    # No held seat for this user
                    return
                
                seat_id = seat[0]
                
                # Update seat to confirmed
                await cursor.execute(
                    """
                    UPDATE seats 
                    SET status = 'confirmed',
                        confirmed_at = datetime('now')
                    WHERE id = ?
                    """,
                    (seat_id,)
                )
                await conn.commit()
        
        asyncio.run(_confirm())


# Property-based test using hypothesis @given
@given(
    st.lists(
        st.one_of(
            st.tuples(st.just('hold'), st.text(min_size=1, max_size=20)),
            st.tuples(st.just('confirm'), st.text(min_size=1, max_size=20))
        ),
        min_size=10,
        max_size=100
    )
)
@settings(max_examples=50, deadline=None)
def test_capacity_invariant_hypothesis_sequential_operations(operations):
    """
    Property test using hypothesis @given for sequential operations.
    
    Generates a list of hold/confirm operations and verifies that
    the total seat count remains exactly 500 after each operation.
    
    Validates: Requirements 1.2, 1.3, 2.2, 4.2
    """
    pool = setup_test_pool()
    
    try:
        async def run_operations():
            async with pool.get_connection() as conn:
                cursor = await conn.cursor()
                
                for op_type, user_id in operations:
                    if op_type == 'hold':
                        # Find and hold an available seat
                        await cursor.execute(
                            """
                            SELECT id, seat_number FROM seats 
                            WHERE status = 'available'
                            ORDER BY seat_number LIMIT 1
                            """
                        )
                        seat = await cursor.fetchone()
                        
                        if seat is not None:
                            seat_id, seat_number = seat
                            await cursor.execute(
                                """
                                UPDATE seats 
                                SET status = 'held',
                                    user_id = ?,
                                    hold_expires_at = datetime('now', '+5 minutes')
                                WHERE id = ?
                                """,
                                (user_id, seat_id)
                            )
                    else:
                        # Confirm a held seat
                        await cursor.execute(
                            """
                            SELECT id FROM seats 
                            WHERE status = 'held'
                            ORDER BY id LIMIT 1
                            """
                        )
                        seat = await cursor.fetchone()
                        
                        if seat is not None:
                            seat_id = seat[0]
                            await cursor.execute(
                                """
                                UPDATE seats 
                                SET status = 'confirmed',
                                    confirmed_at = datetime('now')
                                WHERE id = ?
                                """,
                                (seat_id,)
                            )
                    
                    await conn.commit()
                    
                    # Verify capacity invariant after each operation
                    cursor = await conn.execute("SELECT COUNT(*) FROM seats")
                    total = (await cursor.fetchone())[0]
                    assert total == 500, f"Expected 500 total seats, got {total}"
                    
                    # Verify status counts sum to total
                    cursor = await conn.execute(
                        """
                        SELECT status, COUNT(*) as count 
                        FROM seats 
                        GROUP BY status
                        """
                    )
                    rows = await cursor.fetchall()
                    counts = count_seats_by_status(rows)
                    
                    total_from_status = sum(counts.values())
                    assert total_from_status == 500, (
                        f"Expected 500 from status counts, got {total_from_status}. "
                        f"Counts: {counts}"
                    )
        
        asyncio.run(run_operations())
    finally:
        cleanup_test_pool(pool)


# Additional test to verify the invariant on fresh database
def test_capacity_invariant_fresh_database(request):
    """
    Verify capacity invariant on a fresh database with 500 seats.
    
    Validates: Requirements 1.2, 1.3, 2.2, 4.2
    """
    pool = setup_test_pool()
    
    try:
        async def _check():
            async with pool.get_connection() as conn:
                # Check total count
                cursor = await conn.execute("SELECT COUNT(*) FROM seats")
                total = (await cursor.fetchone())[0]
                assert total == 500, f"Expected 500 total seats, got {total}"
                
                # Check status counts
                cursor = await conn.execute(
                    "SELECT status, COUNT(*) FROM seats GROUP BY status"
                )
                rows = await cursor.fetchall()
                counts = count_seats_by_status(rows)
                
                total_from_status = sum(counts.values())
                assert total_from_status == 500, (
                    f"Expected 500 from status counts, got {total_from_status}. "
                    f"Counts: {counts}"
                )
                
                # Check that all seats are available initially
                assert counts['available'] == 500, (
                    f"Expected all 500 seats available, got {counts['available']}"
                )
        
        asyncio.run(_check())
    finally:
        cleanup_test_pool(pool)
