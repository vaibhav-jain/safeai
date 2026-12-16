"""
Concurrent test simulating multiple users holding seats.

Tests the system's ability to handle concurrent seat hold requests
without double bookings or race conditions.

Validates: Requirements 4.1, 4.2
"""

import asyncio
import os
import tempfile

import pytest
import pytest_asyncio

from src.business.seat_manager import SeatManager
from src.database.connection import close_pool, get_pool, init_pool
from src.database.migrations import create_tables, seed_seats


# =============================================================================
# Fixtures
# =============================================================================

@pytest_asyncio.fixture
async def temp_database_manager():
    """Create a temporary database with 500 seats and SeatManager for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        # Initialize connection pool
        await init_pool(database=db_path, pool_size=10, timeout=30.0)
        
        # Create tables and seed seats
        await create_tables(db_path)
        await seed_seats(db_path, seat_count=500)
        
        # Create SeatManager with the pool
        manager = SeatManager(await get_pool())
        
        yield manager, db_path
    finally:
        # Cleanup
        await close_pool()
        if os.path.exists(db_path):
            os.unlink(db_path)
        # Also clean up WAL files
        for ext in [".db-wal", ".db-shm"]:
            wal_path = db_path + ext
            if os.path.exists(wal_path):
                os.unlink(wal_path)


# =============================================================================
# Concurrent Hold Tests
# =============================================================================

class TestConcurrentSeatHolding:
    """Tests for concurrent seat hold operations."""
    
    @pytest.mark.asyncio
    async def test_50_concurrent_users_hold_seats(self, temp_database_manager):
        """
        Test 50 concurrent users attempting to hold seats simultaneously.
        
        Validates:
        - Requirement 4.1: No double bookings occur
        - Requirement 4.2: Seat counts remain accurate
        """
        manager, db_path = temp_database_manager
        
        # Generate 50 unique user IDs
        user_ids = [f"user_{i}" for i in range(50)]
        
        # Run all hold requests concurrently using asyncio.gather()
        results = await asyncio.gather(
            *(manager.hold_available_seat(user_id) for user_id in user_ids),
            return_exceptions=True
        )
        
        # Process results
        successful_holds = []
        failed_holds = []
        
        for i, result in enumerate(results):
            user_id = user_ids[i]
            
            # Handle exceptions
            if isinstance(result, Exception):
                failed_holds.append((user_id, str(result)))
                continue
            
            # Check result
            if result.success and result.hold is not None:
                successful_holds.append((user_id, result.hold.seat_number))
            else:
                failed_holds.append((user_id, result.error))
        
        # Validation: All 50 users should have successfully held seats
        assert len(successful_holds) == 50, (
            f"Expected all 50 users to hold seats, "
            f"but {len(successful_holds)} succeeded and {len(failed_holds)} failed"
        )
        
        # Validation: No double bookings - each user should have a different seat
        held_seats = [seat_num for _, seat_num in successful_holds]
        assert len(set(held_seats)) == 50, (
            f"Double booking detected! "
            f"50 users held seats but only {len(set(held_seats))} unique seats"
        )
        
        # Validation: Each user should have exactly one seat
        user_seat_counts = {}
        for user_id, seat_num in successful_holds:
            user_seat_counts[user_id] = user_seat_counts.get(user_id, 0) + 1
        
        for user_id, count in user_seat_counts.items():
            assert count == 1, f"User {user_id} held {count} seats (expected 1)"
        
        # Validation: Seat counts should be accurate
        # After 50 holds: 450 available, 50 held, 0 confirmed
        available_seats = await manager.get_available_seats()
        assert len(available_seats) == 450, (
            f"Expected 450 available seats after 50 holds, got {len(available_seats)}"
        )
        
        # Verify each held seat has correct status in database
        for user_id, seat_num in successful_holds:
            seat_status = await manager.get_seat_status(seat_num)
            assert seat_status is not None, f"Seat {seat_num} not found"
            assert seat_status['status'] == 'held', (
                f"Seat {seat_num} has status {seat_status['status']}, expected 'held'"
            )
            assert seat_status['user_id'] == user_id, (
                f"Seat {seat_num} has user_id {seat_status['user_id']}, expected {user_id}"
            )
    
    @pytest.mark.asyncio
    async def test_100_concurrent_requests_stress_test(self, temp_database_manager):
        """
        Stress test: 100 concurrent seat hold requests.
        
        Validates system integrity under heavy concurrent load.
        """
        manager, db_path = temp_database_manager
        
        # Generate 100 unique user IDs
        user_ids = [f"user_{i}" for i in range(100)]
        
        # Run all hold requests concurrently
        results = await asyncio.gather(
            *(manager.hold_available_seat(user_id) for user_id in user_ids),
            return_exceptions=True
        )
        
        # Count successful holds
        successful = sum(1 for r in results if isinstance(r, Exception) or r.success)
        
        # All should succeed (100 seats available, 100 requests)
        assert successful == 100, (
            f"Expected 100 successful holds, got {successful}"
        )
    
    @pytest.mark.asyncio
    async def test_multiple_iterations_stress_test(self, temp_database_manager):
        """
        Run multiple iterations of concurrent holds to stress test the system.
        
        Each iteration:
        1. Holds 50 seats concurrently
        2. Verifies no double bookings
        3. Confirms all held seats
        4. Repeats for 5 iterations
        """
        manager, db_path = temp_database_manager
        
        iterations = 5
        users_per_iteration = 50
        
        for iteration in range(iterations):
            # Generate unique user IDs for this iteration
            user_ids = [f"iter{iteration}_user_{i}" for i in range(users_per_iteration)]
            
            # Concurrent holds
            results = await asyncio.gather(
                *(manager.hold_available_seat(user_id) for user_id in user_ids),
                return_exceptions=True
            )
            
            # Verify no double bookings in this iteration
            # Store both user_id and hold object for later confirmation
            held_seats = []  # List of (user_id, hold) tuples
            for i, result in enumerate(results):
                if not isinstance(result, Exception) and result.success and result.hold:
                    held_seats.append((user_ids[i], result.hold))
            
            seat_numbers = [hold.seat_number for _, hold in held_seats]
            assert len(set(seat_numbers)) == len(seat_numbers), (
                f"Iteration {iteration}: Double booking detected!"
            )
            
            # Confirm all holds using the hold objects directly
            confirm_results = await asyncio.gather(
                *(manager.confirm_hold(hold.hold_id, user) for user, hold in held_seats),
                return_exceptions=True
            )
            
            successful_confirms = sum(1 for r in confirm_results 
                                      if not isinstance(r, Exception) and r.success)
            assert successful_confirms == len(held_seats), (
                f"Iteration {iteration}: Only {successful_confirms} of {len(held_seats)} confirms succeeded"
            )
            
            # Verify all seats are confirmed
            available = await manager.get_available_seats()
            assert len(available) == 500 - ((iteration + 1) * users_per_iteration), (
                f"Iteration {iteration}: Expected {500 - ((iteration + 1) * users_per_iteration)} "
                f"available seats, got {len(available)}"
            )


class TestConcurrentRaceConditionPrevention:
    """Tests specifically for race condition prevention."""
    
    @pytest.mark.asyncio
    async def test_simultaneous_hold_same_seat_attempts(self, temp_database_manager):
        """
        Test that race conditions are prevented when multiple users
        try to hold seats at exactly the same time.
        
        This test uses a large number of concurrent requests to maximize
        the chance of catching race conditions if they exist.
        """
        manager, db_path = temp_database_manager
        
        # Run 200 concurrent requests (less than available seats)
        user_ids = [f"user_{i}" for i in range(200)]
        
        results = await asyncio.gather(
            *(manager.hold_available_seat(user_id) for user_id in user_ids),
            return_exceptions=True
        )
        
        # Count successes
        successful = []
        for i, result in enumerate(results):
            if not isinstance(result, Exception) and result.success and result.hold:
                successful.append((user_ids[i], result.hold.seat_number))
        
        # Should have exactly 200 successful holds (200 users, 500 seats available)
        assert len(successful) == 200, (
            f"Expected exactly 200 successful holds, got {len(successful)}"
        )
        
        # No double bookings - all seat numbers should be unique
        seat_numbers = [s for _, s in successful]
        assert len(set(seat_numbers)) == 200, (
            f"Race condition detected! {len(successful)} holds but only "
            f"{len(set(seat_numbers))} unique seats"
        )
    
    @pytest.mark.asyncio
    async def test_concurrent_hold_then_confirm(self, temp_database_manager):
        """
        Test concurrent hold and confirm operations to verify
        database locking works correctly.
        """
        manager, db_path = temp_database_manager
        
        # Phase 1: 25 users hold seats concurrently
        hold_users = [f"holder_{i}" for i in range(25)]
        hold_results = await asyncio.gather(
            *(manager.hold_available_seat(user) for user in hold_users),
            return_exceptions=True
        )
        
        held_seats = []
        for i, result in enumerate(hold_results):
            if not isinstance(result, Exception) and result.success and result.hold:
                held_seats.append((hold_users[i], result.hold))
        
        assert len(held_seats) == 25, f"Expected 25 holds, got {len(held_seats)}"
        
        # Phase 2: Concurrent confirm operations
        confirm_results = await asyncio.gather(
            *(manager.confirm_hold(hold.hold_id, hold.user_id) for user, hold in held_seats),
            return_exceptions=True
        )
        
        successful_confirms = sum(1 for r in confirm_results 
                                  if not isinstance(r, Exception) and r.success)
        
        assert successful_confirms == 25, (
            f"Expected 25 successful confirms, got {successful_confirms}"
        )
        
        # Phase 3: Verify no race conditions - try to hold confirmed seats
        # (should fail since seats are now confirmed, not available)
        holder_ids = [user for user, _ in held_seats]
        retry_results = await asyncio.gather(
            *(manager.hold_available_seat(user) for user in holder_ids),
            return_exceptions=True
        )
        
        # All should fail (no seats available)
        all_failed = all(
            isinstance(r, Exception) or (hasattr(r, 'success') and not r.success)
            for r in retry_results
        )
        assert all_failed, "Some users unexpectedly held seats after confirmation"


class TestSeatCountAccuracy:
    """Tests to verify seat counts remain accurate under concurrent load."""
    
    @pytest.mark.asyncio
    async def test_available_count_accuracy_during_concurrent_ops(self, temp_database_manager):
        """
        Verify that available seat counts are accurate throughout
        a series of concurrent operations.
        """
        manager, db_path = temp_database_manager
        
        # Initial state: 500 available
        initial_available = await manager.get_available_seats()
        assert len(initial_available) == 500
        
        # Concurrent holds: 100 users
        user_ids = [f"user_{i}" for i in range(100)]
        results = await asyncio.gather(
            *(manager.hold_available_seat(user) for user in user_ids),
            return_exceptions=True
        )
        
        successful_count = sum(1 for r in results 
                               if not isinstance(r, Exception) and r.success)
        
        # Check available count after holds
        after_hold_available = await manager.get_available_seats()
        assert len(after_hold_available) == 500 - successful_count
        
        # Confirm some holds
        confirm_users = user_ids[:50]  # Confirm first 50
        
        # Get hold IDs for confirmed users
        holds_to_confirm = []
        for i, result in enumerate(results[:50]):
            if not isinstance(result, Exception) and result.success and result.hold:
                holds_to_confirm.append((confirm_users[i], result.hold))
        
        confirm_results = await asyncio.gather(
            *(manager.confirm_hold(hold.hold_id, user) for user, hold in holds_to_confirm),
            return_exceptions=True
        )
        
        successful_confirms = sum(1 for r in confirm_results 
                                  if not isinstance(r, Exception) and r.success)
        
        # Check available count after confirmations
        # Confirmed seats are not in available pool
        after_confirm_available = await manager.get_available_seats()
        expected_available = 500 - successful_count
        assert len(after_confirm_available) == expected_available, (
            f"Expected {expected_available} available after confirms, "
            f"got {len(after_confirm_available)}"
        )
    
    @pytest.mark.asyncio
    async def test_total_seats_remains_constant(self, temp_database_manager):
        """
        Verify that the total count of seats (available + held + confirmed)
        always equals 500, even under heavy concurrent load.
        """
        manager, db_path = temp_database_manager
        
        async def get_total_seats():
            """Get total seat count by querying all statuses."""
            async with manager.pool.get_connection() as conn:
                cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats"
                )
                row = await cursor.fetchone()
                return row[0] if row else 0
        
        async def get_status_counts():
            """Get count of seats by status."""
            async with manager.pool.get_connection() as conn:
                cursor = await conn.execute(
                    """
                    SELECT status, COUNT(*) as count 
                    FROM seats 
                    GROUP BY status
                    """
                )
                rows = await cursor.fetchall()
                counts = {row[0]: row[1] for row in rows}
                return {
                    'available': counts.get('available', 0),
                    'held': counts.get('held', 0),
                    'confirmed': counts.get('confirmed', 0)
                }
        
        # Initial total
        initial_total = await get_total_seats()
        assert initial_total == 500
        
        # Run concurrent operations
        user_ids = [f"user_{i}" for i in range(200)]
        results = await asyncio.gather(
            *(manager.hold_available_seat(user) for user in user_ids),
            return_exceptions=True
        )
        
        successful = [r for r in results if not isinstance(r, Exception) and r.success]
        
        # Check status counts
        status_counts = await get_status_counts()
        total = (status_counts['available'] + status_counts['held'] + 
                 status_counts['confirmed'])
        assert total == 500, (
            f"Total seats mismatch: {total} (available={status_counts['available']}, "
            f"held={status_counts['held']}, confirmed={status_counts['confirmed']})"
        )
        
        # Confirm some seats
        hold_info = []
        for r in successful[:50]:
            if r.hold:
                hold_info.append(r.hold)
        
        if hold_info:
            confirm_results = await asyncio.gather(
                *(manager.confirm_hold(hold.hold_id, hold.user_id) for hold in hold_info),
                return_exceptions=True
            )
            
            status_counts = await get_status_counts()
            total = (status_counts['available'] + status_counts['held'] + 
                     status_counts['confirmed'])
            assert total == 500, (
                f"Total seats mismatch after confirms: {total}"
            )
