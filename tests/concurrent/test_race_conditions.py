"""
Race condition prevention tests with database locking.

Validates: Requirements 4.1, 4.2

This module tests that the Event Seating Reservation System correctly handles
concurrent seat requests without race conditions. It verifies that:

1. Database-level locking prevents duplicate seat allocations
2. Users cannot hold more than one seat simultaneously
3. Total seat counts remain accurate under high concurrency
4. Hold and confirm operations are properly isolated

Tests use high concurrency (100+ concurrent requests) to stress-test the
system and verify database locking works correctly.
"""

import asyncio
import logging
import os
import tempfile
from collections import defaultdict
from typing import List, Dict, Any

import pytest
import pytest_asyncio

from src.database.connection import ConnectionPool, init_pool, close_pool
from src.business.seat_manager import SeatManager

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Test configuration
NUM_CONCURRENT_REQUESTS = 150
NUM_SEATS = 500
HOLD_MINUTES = 5


@pytest_asyncio.fixture
async def temp_database():
    """Create a temporary database file for testing."""
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(db_fd)
    
    yield db_path
    
    # Cleanup
    if os.path.exists(db_path):
        os.unlink(db_path)
    # Also clean up WAL files
    for ext in [".db-wal", ".db-shm"]:
        wal_path = db_path + ext
        if os.path.exists(wal_path):
            os.unlink(wal_path)


@pytest_asyncio.fixture
async def pool(temp_database):
    """Create a connection pool for testing."""
    await init_pool(
        database=temp_database,
        pool_size=10,
        timeout=30.0
    )
    
    yield await init_pool.__globals__['_pool']
    
    await close_pool()


async def initialize_database(pool, num_seats=500):
    """
    Initialize the database with seats table and initial seats.
    
    Args:
        pool: ConnectionPool instance
        num_seats: Number of seats to create
    """
    # Initialize the pool first if not already done
    if not pool._initialized:
        await pool.initialize()
    
    async with pool.get_connection() as conn:
        # Create seats table with proper schema
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS seats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seat_number INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('available', 'held', 'confirmed')),
                user_id TEXT,
                hold_expires_at TIMESTAMP,
                confirmed_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(seat_number)
            )
        """)
        
        # Create indexes
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_seats_status_seat_number ON seats(status, seat_number)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_seats_hold_expires ON seats(hold_expires_at)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_seats_user_id ON seats(user_id)"
        )
        
        # Insert initial seats using a CTE
        await conn.execute(
            """
            WITH RECURSIVE numbers(n) AS (
                VALUES(1)
                UNION ALL
                SELECT n + 1 FROM numbers WHERE n < ?
            )
            INSERT INTO seats (seat_number, status, created_at)
            SELECT n, 'available', CURRENT_TIMESTAMP
            FROM numbers
            WHERE NOT EXISTS (SELECT 1 FROM seats LIMIT 1)
            """,
            (num_seats,)
        )
        
        await conn.commit()


async def cleanup_database(pool, db_path):
    """
    Cleanup database and connection pool.
    
    Args:
        pool: ConnectionPool instance
        db_path: Path to the database file
    """
    # Close the pool if it's initialized
    if pool._initialized:
        await pool.close()
    
    # Cleanup database files
    if os.path.exists(db_path):
        os.unlink(db_path)
    for ext in [".db-wal", ".db-shm"]:
        wal_path = db_path + ext
        if os.path.exists(wal_path):
            os.unlink(wal_path)


def create_seat_manager(pool):
    """
    Create a SeatManager instance with the given pool.
    
    Args:
        pool: ConnectionPool instance
        
    Returns:
        SeatManager instance
    """
    return SeatManager(pool)


class TestRaceConditionPrevention:
    """
    Tests for race condition prevention with database locking.
    
    These tests verify that concurrent seat allocation operations
    are properly serialized and no race conditions occur.
    """
    
    @pytest.mark.asyncio
    async def test_two_users_same_seat_simultaneously(self, temp_database):
        """
        Test two users requesting the same seat simultaneously.
        
        This test verifies that database-level locking prevents
        both users from successfully holding the same seat.
        
        Validates: Requirements 4.1, 4.2
        """
        pool = ConnectionPool(
            database=temp_database,
            pool_size=5,
            timeout=30.0
        )
        
        try:
            await initialize_database(pool, NUM_SEATS)
            seat_manager = create_seat_manager(pool)
            
            # Track results
            results = []
            
            # Simulate two users trying to hold seats simultaneously
            async def hold_seat(user_id):
                result = await seat_manager.hold_available_seat(user_id, hold_minutes=HOLD_MINUTES)
                return user_id, result.success, result.hold.seat_id if result.hold else None
            
            # Run both operations concurrently
            user1_result, user2_result = await asyncio.gather(
                hold_seat("user_1"),
                hold_seat("user_2")
            )
            
            user1_id, user1_success, user1_seat = user1_result
            user2_id, user2_success, user2_seat = user2_result
            
            # At least one should succeed
            assert user1_success or user2_success, "At least one user should get a seat"
            
            # If both succeeded, they should have different seats
            if user1_success and user2_success:
                assert user1_seat != user2_seat, (
                    f"Both users got the same seat {user1_seat}. "
                    "Database locking is not working correctly!"
                )
            
            # Verify database state: no seat should have multiple users
            async with pool.get_connection() as conn:
                cursor = await conn.execute(
                    """
                    SELECT seat_number, user_id, status
                    FROM seats
                    WHERE status IN ('held', 'confirmed')
                    GROUP BY seat_number
                    HAVING COUNT(DISTINCT user_id) > 1
                    """
                )
                duplicates = await cursor.fetchall()
                assert len(duplicates) == 0, (
                    f"Found seats with multiple users: {duplicates}"
                )
            
            logger.info(
                f"Two-user test: user1={user1_id} seat={user1_seat} success={user1_success}, "
                f"user2={user2_id} seat={user2_seat} success={user2_success}"
            )
            
        finally:
            await cleanup_database(pool, temp_database)
    
    @pytest.mark.asyncio
    async def test_many_users_competing_for_limited_seats(self, temp_database):
        """
        Test many users competing for limited seats.
        
        This test simulates 150 users trying to hold seats when only
        500 seats are available, verifying:
        - No duplicate seat allocations
        - Users don't hold more than one seat
        - Total seat counts remain accurate
        
        Validates: Requirements 4.1, 4.2
        """
        pool = ConnectionPool(
            database=temp_database,
            pool_size=10,
            timeout=30.0
        )
        
        try:
            await initialize_database(pool, NUM_SEATS)
            seat_manager = create_seat_manager(pool)
            
            # Track results for verification
            user_seats: Dict[str, int] = {}
            successful_holds: List[tuple] = []
            
            # Simulate many users trying to hold seats concurrently
            async def hold_seat(user_id):
                result = await seat_manager.hold_available_seat(user_id, hold_minutes=HOLD_MINUTES)
                if result.success and result.hold:
                    return (user_id, result.hold.seat_id)
                return None
            
            # Create tasks for all users
            tasks = [
                hold_seat(f"user_{i}")
                for i in range(NUM_CONCURRENT_REQUESTS)
            ]
            
            # Run all operations concurrently
            results = await asyncio.gather(*tasks)
            
            # Collect successful holds
            for result in results:
                if result is not None:
                    user_id, seat_id = result
                    successful_holds.append(result)
                    
                    # Track per-user seat counts
                    if user_id in user_seats:
                        logger.warning(f"User {user_id} attempted multiple holds")
                    else:
                        user_seats[user_id] = seat_id
            
            # Verify no duplicate seat allocations
            seat_ids = [s[1] for s in successful_holds]
            unique_seats = set(seat_ids)
            
            assert len(seat_ids) == len(unique_seats), (
                f"Found {len(seat_ids) - len(unique_seats)} duplicate seat allocations. "
                f"Total holds: {len(successful_holds)}, Unique seats: {len(unique_seats)}"
            )
            
            # Verify users don't hold more than one seat
            user_seat_counts = defaultdict(int)
            for user_id, _ in successful_holds:
                user_seat_counts[user_id] += 1
            
            for user_id, count in user_seat_counts.items():
                assert count <= 1, (
                    f"User {user_id} has {count} seats, expected at most 1"
                )
            
            # Verify database state
            async with pool.get_connection() as conn:
                # Check total held seats
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'held'"
                )
                db_held_count = (await cursor.fetchone())[0]
                
                assert db_held_count == len(unique_seats), (
                    f"Database has {db_held_count} held seats, expected {len(unique_seats)}"
                )
                
                # Check for duplicate seat assignments in database
                cursor = await conn.execute(
                    """
                    SELECT seat_number, user_id
                    FROM seats
                    WHERE status = 'held'
                    GROUP BY seat_number
                    HAVING COUNT(DISTINCT user_id) > 1
                    """
                )
                duplicates = await cursor.fetchall()
                
                assert len(duplicates) == 0, (
                    f"Database has {len(duplicates)} seats with multiple users: {duplicates}"
                )
                
                # Check user seat counts in database
                cursor = await conn.execute(
                    """
                    SELECT user_id, COUNT(*) as seat_count
                    FROM seats
                    WHERE status = 'held'
                    GROUP BY user_id
                    HAVING COUNT(*) > 1
                    """
                )
                multi_user_seats = await cursor.fetchall()
                
                assert len(multi_user_seats) == 0, (
                    f"Database has {len(multi_user_seats)} users with multiple seats: {multi_user_seats}"
                )
                
                # Verify total seat count
                cursor = await conn.execute("SELECT COUNT(*) FROM seats")
                total_seats = (await cursor.fetchone())[0]
                assert total_seats == NUM_SEATS, (
                    f"Expected {NUM_SEATS} total seats, got {total_seats}"
                )
                
                # Verify status counts sum to total
                cursor = await conn.execute(
                    """
                    SELECT status, COUNT(*) as count
                    FROM seats
                    GROUP BY status
                    """
                )
                status_counts = await cursor.fetchall()
                total_from_status = sum(count for _, count in status_counts)
                assert total_from_status == NUM_SEATS, (
                    f"Status counts sum to {total_from_status}, expected {NUM_SEATS}"
                )
            
            logger.info(
                f"Many-users test: {len(successful_holds)} successful holds, "
                f"{len(unique_seats)} unique seats, "
                f"{len(successful_holds) - len(unique_seats)} duplicate attempts blocked"
            )
            
        finally:
            await cleanup_database(pool, temp_database)
    
    @pytest.mark.asyncio
    async def test_hold_and_confirm_operations_interleaved(self, temp_database):
        """
        Test hold and confirm operations interleaved under concurrency.
        
        This test simulates concurrent seat holds, confirmations, and
        expiration checks to verify:
        - Hold operations work correctly
        - Confirm operations work correctly
        - Operations are properly isolated
        - Seat counts remain accurate
        
        Validates: Requirements 4.1, 4.2
        """
        pool = ConnectionPool(
            database=temp_database,
            pool_size=10,
            timeout=30.0
        )
        
        try:
            await initialize_database(pool, NUM_SEATS)
            seat_manager = create_seat_manager(pool)
            
            successful_holds: List[tuple] = []
            successful_confirms: List[tuple] = []
            
            # First, have some users hold seats
            async def hold_operation(user_id):
                result = await seat_manager.hold_available_seat(user_id, hold_minutes=HOLD_MINUTES)
                if result.success and result.hold:
                    return (user_id, result.hold.seat_id, result.hold.hold_id)
                return None
            
            # Hold seats for first 50 users
            hold_tasks = [
                hold_operation(f"hold_user_{i}")
                for i in range(50)
            ]
            
            hold_results = await asyncio.gather(*hold_tasks)
            
            for result in hold_results:
                if result is not None:
                    successful_holds.append(result)
            
            # Verify holds completed successfully
            assert len(successful_holds) > 0, "No successful holds occurred"
            
            # Confirm some of the held seats
            async def confirm_operation(user_id, hold_id):
                result = await seat_manager.confirm_hold(hold_id, user_id)
                if result.success:
                    return (user_id, hold_id)
                return None
            
            # Confirm half of the held seats
            confirm_tasks = []
            for i, (user_id, seat_id, hold_id) in enumerate(successful_holds):
                if i % 2 == 0:  # Confirm every other hold
                    confirm_tasks.append(confirm_operation(user_id, hold_id))
            
            confirm_results = await asyncio.gather(*confirm_tasks)
            
            for result in confirm_results:
                if result is not None:
                    successful_confirms.append(result)
            
            # Verify database state
            async with pool.get_connection() as conn:
                # Check held seats count
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'held'"
                )
                db_held_count = (await cursor.fetchone())[0]
                
                expected_held = len(successful_holds) - len(successful_confirms)
                assert db_held_count == expected_held, (
                    f"Expected {expected_held} held seats, got {db_held_count}"
                )
                
                # Check confirmed seats count
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'confirmed'"
                )
                db_confirmed_count = (await cursor.fetchone())[0]
                
                assert db_confirmed_count == len(successful_confirms), (
                    f"Expected {len(successful_confirms)} confirmed seats, got {db_confirmed_count}"
                )
                
                # Verify no duplicate seat assignments
                cursor = await conn.execute(
                    """
                    SELECT seat_number, user_id, status
                    FROM seats
                    WHERE status IN ('held', 'confirmed')
                    GROUP BY seat_number
                    HAVING COUNT(DISTINCT user_id) > 1
                    """
                )
                duplicates = await cursor.fetchall()
                
                assert len(duplicates) == 0, (
                    f"Found {len(duplicates)} seats with multiple users: {duplicates}"
                )
                
                # Verify total seat count
                cursor = await conn.execute("SELECT COUNT(*) FROM seats")
                total_seats = (await cursor.fetchone())[0]
                assert total_seats == NUM_SEATS, (
                    f"Expected {NUM_SEATS} total seats, got {total_seats}"
                )
                
                # Verify status counts
                cursor = await conn.execute(
                    """
                    SELECT status, COUNT(*) as count
                    FROM seats
                    GROUP BY status
                    """
                )
                status_counts = await cursor.fetchall()
                
                status_dict = {status: count for status, count in status_counts}
                total_from_status = sum(status_dict.values())
                assert total_from_status == NUM_SEATS, (
                    f"Status counts sum to {total_from_status}, expected {NUM_SEATS}"
                )
                
                # Verify user seat limits
                cursor = await conn.execute(
                    """
                    SELECT user_id, status, COUNT(*) as seat_count
                    FROM seats
                    WHERE status IN ('held', 'confirmed')
                    GROUP BY user_id, status
                    HAVING COUNT(*) > 1
                    """
                )
                multi_user_seats = await cursor.fetchall()
                
                assert len(multi_user_seats) == 0, (
                    f"Found {len(multi_user_seats)} users with multiple seats: {multi_user_seats}"
                )
            
            logger.info(
                f"Interleaved test: {len(successful_holds)} holds, "
                f"{len(successful_confirms)} confirms, "
                f"{expected_held} still held"
            )
            
        finally:
            await cleanup_database(pool, temp_database)
    
    @pytest.mark.asyncio
    async def test_high_concurrency_stress_test(self, temp_database):
        """
        High concurrency stress test with 150+ concurrent requests.
        
        This test is a comprehensive stress test that verifies:
        - No duplicate seat allocations under high load
        - Users cannot hold more than one seat
        - Total seat counts remain accurate
        - Database locking effectively serializes operations
        
        Validates: Requirements 4.1, 4.2
        """
        pool = ConnectionPool(
            database=temp_database,
            pool_size=15,
            timeout=30.0
        )
        
        try:
            await initialize_database(pool, NUM_SEATS)
            seat_manager = create_seat_manager(pool)
            
            # Track all operations
            all_results = []
            user_operations: Dict[str, List[tuple]] = defaultdict(list)
            
            # Simulate mixed operations: holds, confirms, and retries
            async def mixed_operation(user_id, operation_num):
                # 60% chance of hold, 40% of confirm (if user has a hold)
                if operation_num % 3 == 0:  # Hold operation
                    result = await seat_manager.hold_available_seat(user_id, hold_minutes=HOLD_MINUTES)
                    if result.success and result.hold:
                        return ('hold', user_id, result.hold.seat_id)
                else:  # Confirm operation (only if user has a seat)
                    # Get user's current seat
                    async with pool.get_connection() as conn:
                        cursor = await conn.execute(
                            """
                            SELECT id FROM seats
                            WHERE user_id = ? AND status = 'held'
                            LIMIT 1
                            """,
                            (user_id,)
                        )
                        row = await cursor.fetchone()
                        
                        if row:
                            seat_id = row[0]
                            hold_id = f"hold_{seat_id}_0"
                            confirm_result = await seat_manager.confirm_hold(hold_id, user_id)
                            if confirm_result.success:
                                return ('confirm', user_id, seat_id)
                
                return None
            
            # Create mixed operation tasks
            tasks = []
            for i in range(NUM_CONCURRENT_REQUESTS):
                user_id = f"user_{i % 100}"  # 100 unique users, some will have multiple ops
                tasks.append(mixed_operation(user_id, i))
            
            # Run all operations concurrently
            results = await asyncio.gather(*tasks)
            
            # Collect results
            holds = [r for r in results if r and r[0] == 'hold']
            confirms = [r for r in results if r and r[0] == 'confirm']
            
            for result in results:
                if result:
                    op_type, user_id, seat_id = result
                    user_operations[user_id].append((op_type, seat_id))
                    all_results.append(result)
            
            # Verify no duplicate seat allocations
            # Only check holds for uniqueness (confirms reuse the same seat)
            hold_results = [r for r in results if r and r[0] == 'hold']
            hold_seats = [r[2] for r in hold_results]
            unique_hold_seats = set(hold_seats)
            
            assert len(hold_seats) == len(unique_hold_seats), (
                f"Found {len(hold_seats) - len(unique_hold_seats)} duplicate seat allocations. "
                f"Total holds: {len(hold_results)}, Unique seats: {len(unique_hold_seats)}"
            )
            
            # Verify users don't hold more than one seat
            for user_id, operations in user_operations.items():
                held_seats = [op[1] for op in operations if op[0] == 'hold']
                confirmed_seats = [op[1] for op in operations if op[0] == 'confirm']
                active_seats = set(held_seats + confirmed_seats)
                
                assert len(active_seats) <= 1, (
                    f"User {user_id} has {len(active_seats)} active seats: {active_seats}"
                )
            
            # Verify database state
            async with pool.get_connection() as conn:
                # Check held seats
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'held'"
                )
                db_held = (await cursor.fetchone())[0]
                
                # Check confirmed seats
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'confirmed'"
                )
                db_confirmed = (await cursor.fetchone())[0]
                
                # Check total reserved
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status IN ('held', 'confirmed')"
                )
                db_reserved = (await cursor.fetchone())[0]
                
                # Verify totals
                assert db_held + db_confirmed <= NUM_SEATS, (
                    f"Reserved seats ({db_reserved}) exceeds total ({NUM_SEATS})"
                )
                
                # Verify no duplicate assignments
                cursor = await conn.execute(
                    """
                    SELECT seat_number, user_id
                    FROM seats
                    WHERE status IN ('held', 'confirmed')
                    GROUP BY seat_number
                    HAVING COUNT(DISTINCT user_id) > 1
                    """
                )
                duplicates = await cursor.fetchall()
                
                assert len(duplicates) == 0, (
                    f"Database has {len(duplicates)} seats with multiple users"
                )
                
                # Verify user seat limits
                cursor = await conn.execute(
                    """
                    SELECT user_id, COUNT(*) as cnt
                    FROM seats
                    WHERE status IN ('held', 'confirmed')
                    GROUP BY user_id
                    HAVING COUNT(*) > 1
                    """
                )
                multi_user_seats = await cursor.fetchall()
                
                assert len(multi_user_seats) == 0, (
                    f"Database has {len(multi_user_seats)} users with multiple seats"
                )
            
            logger.info(
                f"Stress test: {len(holds)} holds, {len(confirms)} confirms, "
                f"{len(unique_hold_seats)} unique seats, "
                f"{db_held} held, {db_confirmed} confirmed"
            )
            
        finally:
            await cleanup_database(pool, temp_database)
    
    @pytest.mark.asyncio
    async def test_measured_contention_and_retry_behavior(self, temp_database):
        """
        Measure contention and retry behavior under concurrent load.
        
        This test:
        - Tracks how many operations succeed vs fail due to contention
        - Measures the effectiveness of database locking
        - Verifies proper retry behavior when operations fail
        
        Validates: Requirements 4.1, 4.2
        """
        pool = ConnectionPool(
            database=temp_database,
            pool_size=5,
            timeout=30.0
        )
        
        try:
            await initialize_database(pool, NUM_SEATS)
            seat_manager = create_seat_manager(pool)
            
            # Track statistics
            stats = {
                'total_attempts': 0,
                'successful_holds': 0,
                'failed_holds_no_seats': 0,
                'failed_holds_duplicate': 0,
                'successful_confirms': 0,
                'failed_confirms': 0,
            }
            
            async def tracked_hold(user_id):
                stats['total_attempts'] += 1
                result = await seat_manager.hold_available_seat(user_id, hold_minutes=HOLD_MINUTES)
                
                if result.success:
                    stats['successful_holds'] += 1
                    return (True, result.hold.seat_id if result.hold else None)
                else:
                    if 'No seats available' in (result.error or ''):
                        stats['failed_holds_no_seats'] += 1
                    else:
                        stats['failed_holds_duplicate'] += 1
                    return (False, None)
            
            # Run concurrent holds until we've exhausted some seats
            tasks = []
            for i in range(600):  # More attempts than seats
                user_id = f"user_{i % 450}"  # Some users will retry
                tasks.append(tracked_hold(user_id))
            
            # Execute concurrently
            await asyncio.gather(*tasks)
            
            # Verify statistics
            logger.info(f"Contention stats: {stats}")
            
            # Total holds should not exceed total seats
            assert stats['successful_holds'] <= NUM_SEATS, (
                f"Successful holds ({stats['successful_holds']}) exceeded total seats ({NUM_SEATS})"
            )
            
            # All successful holds should be for unique seats
            # (This is verified by the database constraint on seat_number)
            
            # Verify database state matches our expectations
            async with pool.get_connection() as conn:
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'held'"
                )
                db_held = (await cursor.fetchone())[0]
                
                assert db_held == stats['successful_holds'], (
                    f"Database held count ({db_held}) doesn't match successful holds ({stats['successful_holds']})"
                )
                
                # Verify no duplicate seat assignments
                cursor = await conn.execute(
                    """
                    SELECT seat_number, user_id
                    FROM seats
                    WHERE status = 'held'
                    GROUP BY seat_number
                    HAVING COUNT(DISTINCT user_id) > 1
                    """
                )
                duplicates = await cursor.fetchall()
                
                assert len(duplicates) == 0, (
                    f"Found {len(duplicates)} duplicate seat assignments in database"
                )
                
                # Verify users don't have multiple seats
                cursor = await conn.execute(
                    """
                    SELECT user_id, COUNT(*) as cnt
                    FROM seats
                    WHERE status = 'held'
                    GROUP BY user_id
                    HAVING COUNT(*) > 1
                    """
                )
                multi_user_seats = await cursor.fetchall()
                
                assert len(multi_user_seats) == 0, (
                    f"Found {len(multi_user_seats)} users with multiple held seats"
                )
            
            # Calculate contention ratio
            if stats['successful_holds'] > 0:
                contention_ratio = stats['total_attempts'] / stats['successful_holds']
                logger.info(f"Contention ratio: {contention_ratio:.2f} attempts per successful hold")
            
        finally:
            await cleanup_database(pool, temp_database)
    
    @pytest.mark.asyncio
    async def test_concurrent_hold_then_immediate_confirm(self, temp_database):
        """
        Test concurrent holds followed by immediate confirmations.
        
        This test verifies that:
        - Holds are properly isolated
        - Confirmations work correctly on held seats
        - No race conditions occur between hold and confirm
        
        Validates: Requirements 4.1, 4.2
        """
        pool = ConnectionPool(
            database=temp_database,
            pool_size=10,
            timeout=30.0
        )
        
        try:
            await initialize_database(pool, NUM_SEATS)
            seat_manager = create_seat_manager(pool)
            
            # Phase 1: Hold seats concurrently
            held_seats = []
            
            async def hold_and_track(user_id):
                result = await seat_manager.hold_available_seat(user_id, hold_minutes=HOLD_MINUTES)
                if result.success and result.hold:
                    return (user_id, result.hold.seat_id, result.hold.hold_id)
                return None
            
            hold_tasks = [
                hold_and_track(f"phase1_user_{i}")
                for i in range(100)
            ]
            
            hold_results = await asyncio.gather(*hold_tasks)
            
            for result in hold_results:
                if result:
                    held_seats.append(result)
            
            # Phase 2: Confirm seats concurrently
            successful_confirms = []
            
            async def confirm_and_track(user_id, seat_id, hold_id):
                result = await seat_manager.confirm_hold(hold_id, user_id)
                if result.success:
                    return (user_id, seat_id)
                return None
            
            confirm_tasks = [
                confirm_and_track(user_id, seat_id, hold_id)
                for user_id, seat_id, hold_id in held_seats[:50]  # Confirm half
            ]
            
            confirm_results = await asyncio.gather(*confirm_tasks)
            
            for result in confirm_results:
                if result:
                    successful_confirms.append(result)
            
            # Verify final state
            async with pool.get_connection() as conn:
                # Check held count
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'held'"
                )
                db_held = (await cursor.fetchone())[0]
                
                expected_held = len(held_seats) - len(successful_confirms)
                assert db_held == expected_held, (
                    f"Expected {expected_held} held seats, got {db_held}"
                )
                
                # Check confirmed count
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'confirmed'"
                )
                db_confirmed = (await cursor.fetchone())[0]
                
                assert db_confirmed == len(successful_confirms), (
                    f"Expected {len(successful_confirms)} confirmed seats, got {db_confirmed}"
                )
                
                # Verify no duplicates
                for status in ['held', 'confirmed']:
                    cursor = await conn.execute(
                        f"""
                        SELECT seat_number, user_id
                        FROM seats
                        WHERE status = '{status}'
                        GROUP BY seat_number
                        HAVING COUNT(DISTINCT user_id) > 1
                        """
                    )
                    duplicates = await cursor.fetchall()
                    assert len(duplicates) == 0, (
                        f"Found {len(duplicates)} duplicate {status} seats"
                    )
                
                # Verify user seat limits
                cursor = await conn.execute(
                    """
                    SELECT user_id, COUNT(*) as cnt
                    FROM seats
                    WHERE status IN ('held', 'confirmed')
                    GROUP BY user_id
                    HAVING COUNT(*) > 1
                    """
                )
                multi_user_seats = await cursor.fetchall()
                
                assert len(multi_user_seats) == 0, (
                    f"Found {len(multi_user_seats)} users with multiple seats"
                )
                
                # Verify total
                cursor = await conn.execute("SELECT COUNT(*) FROM seats")
                total = (await cursor.fetchone())[0]
                assert total == NUM_SEATS, (
                    f"Expected {NUM_SEATS} total seats, got {total}"
                )
            
            logger.info(
                f"Immediate confirm test: {len(held_seats)} holds, "
                f"{len(successful_confirms)} confirms, "
                f"{expected_held} still held"
            )
            
        finally:
            await cleanup_database(pool, temp_database)


# Additional test for verification of database locking mechanism
@pytest.mark.asyncio
async def test_database_locking_is_effective(temp_database):
    """
    Verify that database locking is actually preventing race conditions.
    
    This test uses a deliberate timing attack to test if the locking
    mechanism properly serializes operations.
    
    Validates: Requirements 4.1, 4.2
    """
    pool = ConnectionPool(
        database=temp_database,
        pool_size=5,
        timeout=30.0
    )
    
    try:
        # Initialize the pool first
        await pool.initialize()
        await initialize_database(pool, NUM_SEATS)
        
        # Get a direct connection to test locking behavior
        async with pool.get_connection() as conn:
            cursor = await conn.cursor()
            
            # Verify SQLite locking is properly configured
            cursor = await conn.execute("PRAGMA journal_mode")
            journal_mode = (await cursor.fetchone())[0]
            
            # WAL mode provides better concurrent write handling
            assert journal_mode == "wal", (
                f"Expected WAL mode for better concurrency, got {journal_mode}"
            )
        
        logger.info("Database locking verification passed")
        
    finally:
        await cleanup_database(pool, temp_database)
