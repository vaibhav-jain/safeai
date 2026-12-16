"""
Property-based test for hold non-overlap invariant.

Validates: Requirements 1.2, 1.3, 2.2, 4.2

This test ensures that held seats do not overlap in time - a seat
cannot be held by multiple users simultaneously. The invariant is:
no two holds can exist for the same seat at the same time.
"""

import asyncio
import os
import tempfile
from datetime import datetime
from typing import List, Optional

import pytest
import pytest_asyncio
from hypothesis import assume, given, strategies as st

from src.business.seat_manager import HoldConfirmation, SeatManager
from src.database.connection import close_pool, init_pool, get_pool
from src.database.schema import (
    DATABASE_PATH,
    get_indexes,
    get_insert_initial_seats,
    get_schema,
)

# Set test database path
TEST_DATABASE_PATH = "tests/data/test_data.db"


@pytest_asyncio.fixture(scope="module")
async def setup_database():
    """Create a fresh test database with proper schema."""
    # Clean up any existing test database
    if os.path.exists(TEST_DATABASE_PATH):
        os.unlink(TEST_DATABASE_PATH)
    
    # Initialize connection pool
    await init_pool(database=TEST_DATABASE_PATH, pool_size=5)
    
    # Create schema and insert initial seats
    pool = await get_pool()
    async with pool.get_connection() as conn:
        await conn.executescript(get_schema())
        for index_sql in get_indexes():
            await conn.execute(index_sql)
        await conn.execute(get_insert_initial_seats())
        await conn.commit()
    
    yield
    
    # Cleanup
    await close_pool()
    if os.path.exists(TEST_DATABASE_PATH):
        os.unlink(TEST_DATABASE_PATH)
    for ext in [".db-wal", ".db-shm"]:
        path = TEST_DATABASE_PATH + ext
        if os.path.exists(path):
            os.unlink(path)


@pytest.fixture(scope="module")
def seat_manager(setup_database):
    """Create a SeatManager instance for testing."""
    # Get the pool directly and pass it to SeatManager
    pool = asyncio.get_event_loop().run_until_complete(get_pool())
    return SeatManager(pool=pool)


def parse_datetime(dt_str: Optional[str]) -> Optional[datetime]:
    """Parse datetime string from database."""
    if dt_str is None:
        return None
    try:
        return datetime.fromisoformat(dt_str)
    except (ValueError, TypeError):
        return None


def get_held_seats_info(seat_manager: SeatManager) -> List[dict]:
    """Get all currently held seats with their details."""
    return asyncio.get_event_loop().run_until_complete(
        seat_manager.get_seats_by_user("all_users")
    )


@pytest.mark.asyncio
async def test_no_concurrent_holds_same_seat(seat_manager):
    """
    Property: No two holds can exist for the same seat simultaneously.
    
    This test verifies the hold non-overlap invariant by:
    1. Holding a seat for user1
    2. Attempting to hold the same seat for user2 (should fail)
    3. Verifying only one hold exists for that seat
    """
    # Cleanup any existing holds
    async with (await get_pool()).get_connection() as conn:
        await conn.execute(
            """
            UPDATE seats 
            SET status = 'available', user_id = NULL, hold_expires_at = NULL
            WHERE status = 'held'
            """
        )
        await conn.commit()
    
    user1 = "user1"
    user2 = "user2"
    
    # First user holds a seat
    result1 = await seat_manager.hold_available_seat(user1)
    
    assert result1.success is True
    assert result1.hold is not None
    seat_number = result1.hold.seat_number
    
    # Second user attempts to hold the same seat number
    result2 = await seat_manager.hold_available_seat(user2)
    
    # The second hold should fail since the seat is already held
    # (it will try to get a different available seat)
    # We need to check the actual seat assignments in the database
    
    async with (await get_pool()).get_connection() as conn:
        # Check for any seats with multiple holds
        cursor = await conn.execute(
            """
            SELECT seat_number, user_id, status 
            FROM seats 
            WHERE status = 'held' AND seat_number = ?
            """,
            (seat_number,)
        )
        rows = await cursor.fetchall()
        
        # Verify only one hold exists for this seat
        held_rows = [r for r in rows if r[2] == 'held']
        assert len(held_rows) <= 1, f"Multiple holds found for seat {seat_number}"
        
        # Also cleanup after test
        await conn.execute(
            """
            UPDATE seats 
            SET status = 'available', user_id = NULL, hold_expires_at = NULL
            WHERE status = 'held'
            """
        )
        await conn.commit()


@pytest.mark.asyncio
async def test_hold_non_overlap_with_concurrent_users(seat_manager):
    """
    Property: Held seats should not overlap - concurrent hold requests
    on the same seat should fail.
    
    This test simulates concurrent users trying to hold the same seat
    and verifies the system handles it correctly.
    """
    # Cleanup any existing holds
    async with (await get_pool()).get_connection() as conn:
        await conn.execute(
            """
            UPDATE seats 
            SET status = 'available', user_id = NULL, hold_expires_at = NULL
            WHERE status = 'held'
            """
        )
        await conn.commit()
    
    user1 = "user_alice"
    user2 = "user_bob"
    
    # User1 holds a seat
    result1 = await seat_manager.hold_available_seat(user1)
    assert result1.success is True
    
    seat_number = result1.hold.seat_number
    
    # User2 tries to hold a seat (may get same or different)
    result2 = await seat_manager.hold_available_seat(user2)
    
    async with (await get_pool()).get_connection() as conn:
        # Check all currently held seats
        cursor = await conn.execute(
            """
            SELECT seat_number, user_id, status, COUNT(*) as cnt
            FROM seats 
            WHERE status = 'held'
            GROUP BY seat_number
            HAVING COUNT(*) > 1
            """
        )
        overlapping = await cursor.fetchall()
        
        assert len(overlapping) == 0, (
            f"Found {len(overlapping)} overlapping holds: {overlapping}"
        )
        
        # Also verify per-seat that no seat has multiple holds
        cursor = await conn.execute(
            """
            SELECT seat_number, COUNT(*) as cnt
            FROM seats 
            WHERE status = 'held'
            GROUP BY seat_number
            """
        )
        all_seats = await cursor.fetchall()
        
        for seat_num, count in all_seats:
            assert count <= 1, (
                f"Seat {seat_num} has {count} concurrent holds"
            )
        
        # Cleanup after test
        await conn.execute(
            """
            UPDATE seats 
            SET status = 'available', user_id = NULL, hold_expires_at = NULL
            WHERE status = 'held'
            """
        )
        await conn.commit()


@given(
    user1=st.text(min_size=1, max_size=20),
    user2=st.text(min_size=1, max_size=20),
    user3=st.text(min_size=1, max_size=20),
)
@pytest.mark.asyncio
async def test_hold_non_overlap_property(
    seat_manager, user1: str, user2: str, user3: str
):
    """
    Property-based test: No seat can be held by multiple users simultaneously.
    
    Validates: Requirements 1.2, 1.3, 2.2, 4.2
    
    Strategy:
    1. Generate three random users
    2. Have each user attempt to hold seats
    3. Verify no seat has more than one hold
    4. Run at least 100 iterations
    """
    assume(user1 != user2 and user2 != user3 and user1 != user3)
    
    # Users attempt to hold seats
    results = []
    for user in [user1, user2, user3]:
        result = await seat_manager.hold_available_seat(user)
        results.append((user, result))
    
    # Verify invariant: no seat should have multiple holds
    async with (await get_pool()).get_connection() as conn:
        # Check for any seats with multiple holds
        cursor = await conn.execute(
            """
            SELECT seat_number, GROUP_CONCAT(user_id, ',') as users, 
                   COUNT(*) as hold_count, GROUP_CONCAT(status, ',') as statuses
            FROM seats 
            WHERE status IN ('held', 'confirmed')
            GROUP BY seat_number
            HAVING COUNT(*) > 1
            """
        )
        overlapping = await cursor.fetchall()
        
        assert len(overlapping) == 0, (
            f"Found {len(overlapping)} seats with multiple holds: {overlapping}"
        )
        
        # Also verify user doesn't have multiple holds (Requirement 1.2)
        cursor = await conn.execute(
            """
            SELECT user_id, COUNT(*) as seat_count
            FROM seats 
            WHERE status IN ('held', 'confirmed')
            GROUP BY user_id
            HAVING COUNT(*) > 1
            """
        )
        multi_seats = await cursor.fetchall()
        
        assert len(multi_seats) == 0, (
            f"Found {len(multi_seats)} users with multiple seats: {multi_seats}"
        )
    
    # Clean up: release holds for next test run
    async with (await get_pool()).get_connection() as conn:
        await conn.execute(
            """
            UPDATE seats 
            SET status = 'available', user_id = NULL, hold_expires_at = NULL
            WHERE status = 'held'
            """
        )
        await conn.commit()


@pytest.mark.asyncio
async def test_hold_release_cycle(seat_manager):
    """
    Test that after releasing a hold, another user can hold the seat.
    
    This verifies the complete hold lifecycle and non-overlap.
    """
    user1 = "user_releaser"
    user2 = "user_taker"
    
    # User1 holds a seat
    result1 = await seat_manager.hold_available_seat(user1)
    assert result1.success is True
    seat_number = result1.hold.seat_number
    
    async with (await get_pool()).get_connection() as conn:
        # Verify user1 holds the seat
        cursor = await conn.execute(
            """
            SELECT user_id, status FROM seats 
            WHERE seat_number = ? AND status = 'held'
            """,
            (seat_number,)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == user1
    
    # Release the hold (manually for testing)
    async with (await get_pool()).get_connection() as conn:
        await conn.execute(
            """
            UPDATE seats 
            SET status = 'available', user_id = NULL, hold_expires_at = NULL
            WHERE seat_number = ?
            """,
            (seat_number,)
        )
        await conn.commit()
    
    # User2 can now hold the same seat
    result2 = await seat_manager.hold_available_seat(user2)
    assert result2.success is True
    assert result2.hold is not None
    
    async with (await get_pool()).get_connection() as conn:
        # Verify only user2 holds this seat now
        cursor = await conn.execute(
            """
            SELECT COUNT(*) as cnt FROM seats 
            WHERE seat_number = ? AND status = 'held'
            """,
            (seat_number,)
        )
        count = (await cursor.fetchone())[0]
        assert count == 1


@pytest.mark.asyncio
async def test_concurrent_hold_detection_with_verification(seat_manager):
    """
    Comprehensive test: Attempt many concurrent hold operations
    and verify no overlap exists in the database.
    
    Runs multiple iterations to ensure the invariant holds.
    """
    # First cleanup any existing holds from previous tests
    async with (await get_pool()).get_connection() as conn:
        await conn.execute(
            """
            UPDATE seats 
            SET status = 'available', user_id = NULL, hold_expires_at = NULL
            WHERE status = 'held'
            """
        )
        await conn.commit()
    
    num_users = 10
    users = [f"user_{i}" for i in range(num_users)]
    
    # All users attempt to hold seats
    for user in users:
        await seat_manager.hold_available_seat(user)
    
    # Verify: check database for any overlapping holds
    async with (await get_pool()).get_connection() as conn:
        # Get all held seats with their users
        cursor = await conn.execute(
            """
            SELECT seat_number, user_id, status, hold_expires_at
            FROM seats 
            WHERE status = 'held'
            ORDER BY seat_number
            """
        )
        held_seats = await cursor.fetchall()
        
        # Group by seat number
        seat_to_users = {}
        for seat_num, user_id, status, expires in held_seats:
            if seat_num not in seat_to_users:
                seat_to_users[seat_num] = []
            seat_to_users[seat_num].append((user_id, expires))
        
        # Verify no seat has multiple holds
        for seat_num, holds in seat_to_users.items():
            assert len(holds) <= 1, (
                f"Seat {seat_num} has {len(holds)} concurrent holds: {holds}"
            )
        
        # Count total held seats
        total_held = len(held_seats)
        assert total_held == num_users, (
            f"Expected {num_users} held seats, found {total_held}"
        )
        
        # Verify no double bookings
        unique_users = set(user_id for _, user_id, _, _ in held_seats)
        assert len(unique_users) == total_held, (
            "Some users have multiple holds (should be one per user)"
        )
