"""
Concurrent double booking prevention test.

Validates: Requirements 4.1, 4.2

This test suite verifies that no seat is allocated to multiple users
under concurrent load. It uses stress testing with high concurrency
to detect race conditions and database locking issues.
"""

import asyncio
import os
import tempfile

import pytest
import pytest_asyncio

from src.database.connection import ConnectionPool, init_pool, close_pool
from src.business.seat_manager import SeatManager
from src.database.schema import SEATS_SCHEMA, INSERT_INITIAL_SEATS


@pytest_asyncio.fixture
async def temp_database():
    """Create a temporary database file for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    yield db_path
    
    # Cleanup
    if os.path.exists(db_path):
        os.unlink(db_path)
    for ext in [".db-wal", ".db-shm"]:
        wal_path = db_path + ext
        if os.path.exists(wal_path):
            os.unlink(wal_path)


@pytest_asyncio.fixture
async def pool(temp_database):
    """Create a connection pool for testing."""
    await init_pool(database=temp_database, pool_size=10, timeout=30.0)
    
    # Initialize database schema
    async with await pool.get_connection() as conn:
        await conn.executescript(SEATS_SCHEMA)
        
        # Create indexes
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_status_seat_number ON seats(status, seat_number)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_hold_expires ON seats(hold_expires_at)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_user_id ON seats(user_id)")
        
        # Insert 500 initial seats
        await conn.executescript(INSERT_INITIAL_SEATS)
        
        await conn.commit()
    
    yield await pool
    
    await close_pool()


async def initialize_database(db_path: str) -> ConnectionPool:
    """
    Initialize database with schema and seats.
    
    Args:
        db_path: Path to the database file.
        
    Returns:
        Initialized ConnectionPool instance.
    """
    pool = ConnectionPool(database=db_path, pool_size=10, timeout=30.0)
    await pool.initialize()
    
    async with pool.get_connection() as conn:
        await conn.executescript(SEATS_SCHEMA)
        
        # Create indexes
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_status_seat_number ON seats(status, seat_number)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_hold_expires ON seats(hold_expires_at)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_user_id ON seats(user_id)")
        
        # Insert 500 initial seats
        await conn.executescript(INSERT_INITIAL_SEATS)
        
        await conn.commit()
    
    return pool


async def cleanup_database(pool: ConnectionPool, db_path: str) -> None:
    """
    Clean up database and connection pool.
    
    Args:
        pool: ConnectionPool instance to close.
        db_path: Path to the database file to delete.
    """
    await pool.close()
    
    if os.path.exists(db_path):
        os.unlink(db_path)
    for ext in [".db-wal", ".db-shm"]:
        wal_path = db_path + ext
        if os.path.exists(wal_path):
            os.unlink(wal_path)


async def verify_no_double_bookings(pool: ConnectionPool) -> tuple[bool, list]:
    """
    Verify that no seat has multiple users in the database.
    
    Args:
        pool: ConnectionPool instance.
        
    Returns:
        Tuple of (is_valid: bool, violations: list of problematic seats).
    """
    async with pool.get_connection() as conn:
        # Check for seats with multiple users
        cursor = await conn.execute(
            """
            SELECT seat_number, GROUP_CONCAT(DISTINCT user_id) as users, 
                   COUNT(DISTINCT user_id) as user_count,
                   status
            FROM seats
            WHERE status IN ('held', 'confirmed')
            GROUP BY seat_number
            HAVING COUNT(DISTINCT user_id) > 1
            """
        )
        violations = await cursor.fetchall()
        
        if violations:
            return False, [
                {
                    "seat_number": v[0],
                    "users": v[1],
                    "user_count": v[2],
                    "status": v[3]
                }
                for v in violations
            ]
        
        return True, []


async def verify_user_seat_limits(pool: ConnectionPool) -> tuple[bool, list]:
    """
    Verify that no user has multiple active seats.
    
    Args:
        pool: ConnectionPool instance.
        
    Returns:
        Tuple of (is_valid: bool, violations: list of users with multiple seats).
    """
    async with pool.get_connection() as conn:
        cursor = await conn.execute(
            """
            SELECT user_id, COUNT(*) as seat_count,
                   GROUP_CONCAT(DISTINCT seat_number) as seat_numbers,
                   GROUP_CONCAT(DISTINCT status) as statuses
            FROM seats
            WHERE status IN ('held', 'confirmed')
            GROUP BY user_id
            HAVING COUNT(*) > 1
            """
        )
        violations = await cursor.fetchall()
        
        if violations:
            return False, [
                {
                    "user_id": v[0],
                    "seat_count": v[1],
                    "seat_numbers": v[2],
                    "statuses": v[3]
                }
                for v in violations
            ]
        
        return True, []


@pytest.mark.asyncio
async def test_concurrent_hold_stress_test(temp_database):
    """
    Stress test: 100 concurrent hold requests.
    
    Validates: Requirements 4.1, 4.2
    
    This test simulates 100 users attempting to hold seats simultaneously
    to verify that the system correctly prevents double bookings.
    """
    pool = await initialize_database(temp_database)
    
    try:
        seat_manager = SeatManager(pool)
        
        # Generate 100 concurrent hold requests
        async def hold_seat_for_user(user_id: str) -> dict:
            result = await seat_manager.hold_available_seat(user_id)
            return {
                "user_id": user_id,
                "success": result.success,
                "hold_id": result.hold.hold_id if result.hold else None,
                "seat_id": result.hold.seat_id if result.hold else None,
                "seat_number": result.hold.seat_number if result.hold else None,
                "error": result.error
            }
        
        # Run concurrent holds
        tasks = [hold_seat_for_user(f"user_{i}") for i in range(100)]
        results = await asyncio.gather(*tasks)
        
        # Count successful holds
        successful = [r for r in results if r["success"]]
        failed = [r for r in results if not r["success"]]
        
        print(f"\nConcurrent hold results:")
        print(f"  Successful: {len(successful)}")
        print(f"  Failed: {len(failed)}")
        
        # Verify no double bookings in database
        is_valid, violations = await verify_no_double_bookings(pool)
        assert is_valid, (
            f"Found {len(violations)} seats with multiple users under concurrent load. "
            f"Violations: {violations}"
        )
        
        # Verify user seat limits
        is_valid, user_violations = await verify_user_seat_limits(pool)
        assert is_valid, (
            f"Found {len(user_violations)} users with multiple seats. "
            f"Violations: {user_violations}"
        )
        
        # All successful holds should have unique seat_ids
        seat_ids = [r["seat_id"] for r in successful]
        unique_seats = set(seat_ids)
        assert len(seat_ids) == len(unique_seats), (
            f"Found {len(seat_ids) - len(unique_seats)} duplicate seat assignments. "
            f"Total successful holds: {len(successful)}, Unique seats: {len(unique_seats)}"
        )
        
        # Check database state
        async with pool.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'held'"
            )
            held_count = (await cursor.fetchone())[0]
            assert held_count == len(successful), (
                f"Database held count ({held_count}) doesn't match successful holds ({len(successful)})"
            )
            
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'available'"
            )
            available_count = (await cursor.fetchone())[0]
            assert available_count == 500 - held_count - len(
                [r for r in successful if r.get("seat_id") is None]
            ), "Total seat count should equal 500"
            
    finally:
        await cleanup_database(pool, temp_database)


@pytest.mark.asyncio
async def test_concurrent_hold_high_concurrency(temp_database):
    """
    High concurrency test: 500 concurrent hold requests.
    
    Validates: Requirements 4.1, 4.2
    
    This test pushes the system to its limits with 500 concurrent requests
    to detect any race conditions or locking issues.
    """
    pool = await initialize_database(temp_database)
    
    try:
        seat_manager = SeatManager(pool)
        
        async def hold_seat_for_user(user_id: str) -> dict:
            result = await seat_manager.hold_available_seat(user_id)
            return {
                "user_id": user_id,
                "success": result.success,
                "seat_id": result.hold.seat_id if result.hold else None,
            }
        
        # Run 500 concurrent holds
        tasks = [hold_seat_for_user(f"user_{i}") for i in range(500)]
        results = await asyncio.gather(*tasks)
        
        successful = [r for r in results if r["success"]]
        
        print(f"\nHigh concurrency results (500 requests):")
        print(f"  Successful: {len(successful)}")
        
        # Verify no double bookings
        is_valid, violations = await verify_no_double_bookings(pool)
        assert is_valid, (
            f"Found {len(violations)} seats with multiple users under high concurrency. "
            f"This indicates a race condition in the implementation."
        )
        
        # All successful holds should have unique seat_ids
        seat_ids = [r["seat_id"] for r in successful]
        assert len(seat_ids) == len(set(seat_ids)), (
            f"Found duplicate seat assignments in high concurrency test"
        )
        
    finally:
        await cleanup_database(pool, temp_database)


@pytest.mark.asyncio
async def test_concurrent_hold_verification(temp_database):
    """
    Verify concurrent holds using database queries.
    
    Validates: Requirements 4.1, 4.2
    
    This test performs database-level verification after concurrent operations
    to ensure data integrity at the persistence layer.
    """
    pool = await initialize_database(temp_database)
    
    try:
        seat_manager = SeatManager(pool)
        
        # Run concurrent holds
        async def hold_seat(user_id: str) -> None:
            await seat_manager.hold_available_seat(user_id)
        
        tasks = [hold_seat(f"user_{i}") for i in range(200)]
        await asyncio.gather(*tasks)
        
        # Database-level verification
        async with pool.get_connection() as conn:
            # Check 1: Total seats should equal 500
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats"
            )
            total_seats = (await cursor.fetchone())[0]
            assert total_seats == 500, f"Expected 500 seats, found {total_seats}"
            
            # Check 2: Sum of all seat statuses should equal 500
            total_count = 0
            for status in ['available', 'held', 'confirmed']:
                cursor = await conn.execute(
                    f"SELECT COUNT(*) FROM seats WHERE status = '{status}'"
                )
                count = (await cursor.fetchone())[0]
                total_count += count
            assert total_count == 500, (
                f"Seat status counts don't sum to 500: {total_count}"
            )
            
            # Check 3: No seat should have multiple users
            cursor = await conn.execute(
                """
                SELECT seat_number, COUNT(DISTINCT user_id) as user_count
                FROM seats
                WHERE status IN ('held', 'confirmed')
                GROUP BY seat_number
                """
            )
            seat_users = await cursor.fetchall()
            
            for seat_num, user_count in seat_users:
                assert user_count <= 1, (
                    f"Seat {seat_num} has {user_count} users (expected <= 1)"
                )
            
            # Check 4: No user should have multiple seats
            cursor = await conn.execute(
                """
                SELECT user_id, COUNT(*) as seat_count
                FROM seats
                WHERE status IN ('held', 'confirmed')
                GROUP BY user_id
                """
            )
            user_seats = await cursor.fetchall()
            
            for user_id, seat_count in user_seats:
                assert seat_count <= 1, (
                    f"User {user_id} has {seat_count} seats (expected <= 1)"
                )
            
    finally:
        await cleanup_database(pool, temp_database)


@pytest.mark.asyncio
async def test_concurrent_hold_multiple_runs(temp_database):
    """
    Run the test multiple times to catch intermittent issues.
    
    Validates: Requirements 4.1, 4.2
    
    Some concurrency bugs only appear intermittently. Running the test
    multiple times increases the likelihood of detecting race conditions.
    """
    for run_num in range(3):
        pool = await initialize_database(temp_database)
        
        try:
            seat_manager = SeatManager(pool)
            
            async def hold_seat(user_id: str) -> dict:
                result = await seat_manager.hold_available_seat(user_id)
                return {
                    "user_id": user_id,
                    "success": result.success,
                    "seat_id": result.hold.seat_id if result.hold else None,
                }
            
            tasks = [hold_seat(f"user_{i}") for i in range(100)]
            results = await asyncio.gather(*tasks)
            
            successful = [r for r in results if r["success"]]
            
            # Verify no double bookings
            is_valid, violations = await verify_no_double_bookings(pool)
            assert is_valid, (
                f"Run {run_num + 1}: Found {len(violations)} double bookings"
            )
            
            # Verify seat uniqueness
            seat_ids = [r["seat_id"] for r in successful]
            assert len(seat_ids) == len(set(seat_ids)), (
                f"Run {run_num + 1}: Duplicate seat assignments found"
            )
            
            print(f"  Run {run_num + 1}: {len(successful)} successful holds, no double bookings")
            
        finally:
            await cleanup_database(pool, temp_database)


@pytest.mark.asyncio
async def test_concurrent_hold_with_mixed_operations(temp_database):
    """
    Test concurrent holds and confirmations together.
    
    Validates: Requirements 4.1, 4.2
    
    This test simulates a more realistic scenario where users are both
    holding and confirming seats concurrently.
    """
    pool = await initialize_database(temp_database)
    
    try:
        seat_manager = SeatManager(pool)
        
        # Phase 1: Hold seats
        async def hold_seat(user_id: str) -> dict:
            result = await seat_manager.hold_available_seat(user_id)
            return {
                "user_id": user_id,
                "success": result.success,
                "hold": result.hold,
            }
        
        hold_tasks = [hold_seat(f"user_{i}") for i in range(100)]
        hold_results = await asyncio.gather(*hold_tasks)
        
        successful_holds = [r for r in hold_results if r["success"]]
        
        # Phase 2: Confirm half of the holds
        async def confirm_hold(hold_result: dict) -> dict:
            if hold_result["success"] and hold_result["hold"]:
                hold_id = f"hold_{hold_result['hold'].seat_id}_0"
                result = await seat_manager.confirm_hold(hold_id, hold_result["user_id"])
                return {
                    "user_id": hold_result["user_id"],
                    "success": result.success,
                    "hold_id": hold_id,
                }
            return {"user_id": hold_result["user_id"], "success": False}
        
        confirm_tasks = [confirm_hold(r) for r in successful_holds[:50]]
        confirm_results = await asyncio.gather(*confirm_tasks)
        
        # Verify no double bookings after mixed operations
        is_valid, violations = await verify_no_double_bookings(pool)
        assert is_valid, (
            f"Found {len(violations)} double bookings after mixed operations"
        )
        
        # Verify database counts
        async with pool.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'held'"
            )
            held_count = (await cursor.fetchone())[0]
            
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'confirmed'"
            )
            confirmed_count = (await cursor.fetchone())[0]
            
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'available'"
            )
            available_count = (await cursor.fetchone())[0]
            
            # Verify counts
            assert held_count + confirmed_count + available_count == 500, (
                f"Seat counts don't sum to 500: {held_count} + {confirmed_count} + {available_count}"
            )
            
            print(f"\nMixed operations results:")
            print(f"  Held: {held_count}, Confirmed: {confirmed_count}, Available: {available_count}")
            
    finally:
        await cleanup_database(pool, temp_database)
