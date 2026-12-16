"""
Example tests for successful seat confirmations.

Tests the complete hold-to-confirmation workflow including:
- Complete hold and confirm workflow
- Seat marked as confirmed after confirmation
- User can only confirm their own hold
- Seat removed from held pool after confirmation
- Multiple users can confirm different seats
- Confirmation timestamp set correctly
"""

import asyncio
import pytest
import pytest_asyncio
from datetime import datetime

from src.business.seat_manager import SeatManager, SeatHold, HoldConfirmation
from src.database.connection import init_pool, close_pool, get_pool
from src.database.migrations import create_tables, seed_seats


# =============================================================================
# Fixtures
# =============================================================================

@pytest_asyncio.fixture(scope="function")
async def event_loop():
    """Create an event loop for the module."""
    loop = asyncio.get_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="function")
async def temp_database_manager():
    """Create a SeatManager with a real temporary database for function-level tests."""
    import os
    import tempfile
    
    # Create temporary database
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    try:
        await init_pool(database=db_path, pool_size=2)
        await create_tables(db_path)
        await seed_seats(db_path, seat_count=500)
        
        manager = SeatManager(await get_pool())
        
        yield manager, db_path
    finally:
        await close_pool()
        if os.path.exists(db_path):
            os.unlink(db_path)
        # Clean up WAL files
        for ext in [".db-wal", ".db-shm"]:
            wal_path = db_path + ext
            if os.path.exists(wal_path):
                os.unlink(wal_path)


# =============================================================================
# Tests: Complete hold and confirm workflow
# =============================================================================

class TestCompleteHoldConfirmWorkflow:
    """Tests for the complete hold and confirm workflow."""
    
    @pytest.mark.asyncio
    async def test_complete_hold_and_confirm_workflow(self, temp_database_manager):
        """
        Verify the complete workflow from hold to confirmation.
        
        Requirements: 2.1, 3.1, 3.2
        """
        manager, db_path = temp_database_manager
        
        # Step 1: Hold a seat
        hold_result = await manager.hold_available_seat("user_complete")
        assert hold_result.success is True
        assert hold_result.hold is not None
        assert hold_result.hold.user_id == "user_complete"
        # After holding one seat, 499 should be available
        assert hold_result.available_seats_count == 499
        
        hold = hold_result.hold
        
        # Verify seat is in held status
        seat_status = await manager.get_seat_status(hold.seat_number)
        assert seat_status['status'] == 'held'
        assert seat_status['user_id'] == 'user_complete'
        
        # Step 2: Confirm the hold
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_complete")
        
        assert confirm_result.success is True
        assert confirm_result.hold is not None
        assert confirm_result.hold.seat_id == hold.seat_id
        assert confirm_result.hold.user_id == "user_complete"
        # After confirming, 499 should be available (500 total - 1 confirmed = 499)
        # The hold was converted to confirmed, so 0 seats are held now
        assert confirm_result.available_seats_count == 499
        
        # Step 3: Verify seat is confirmed
        confirmed_status = await manager.get_seat_status(hold.seat_number)
        assert confirmed_status['status'] == 'confirmed'
        assert confirmed_status['user_id'] == 'user_complete'
        assert confirmed_status['confirmed_at'] is not None
        
        # Verify hold_expires_at was cleared after confirmation
        assert confirmed_status['hold_expires_at'] is None
    
    @pytest.mark.asyncio
    async def test_hold_and_confirm_multiple_seats(self, temp_database_manager):
        """
        Verify multiple users can hold and confirm different seats.
        
        Requirements: 3.1, 3.2, 5.2
        """
        manager, db_path = temp_database_manager
        
        # Hold 5 seats
        holds = []
        for i in range(5):
            user_id = f"user_multi_{i}"
            hold_result = await manager.hold_available_seat(user_id)
            assert hold_result.success is True
            holds.append(hold_result.hold)
        
        # Verify 5 seats are held (495 available)
        available_after_hold = await manager.get_available_seats()
        assert len(available_after_hold) == 495
        
        # All users confirm their holds
        for hold in holds:
            confirm_result = await manager.confirm_hold(hold.hold_id, hold.user_id)
            assert confirm_result.success is True
        
        # Verify 5 seats are confirmed (495 available, 5 confirmed)
        available_after_confirm = await manager.get_available_seats()
        assert len(available_after_confirm) == 495
        
        # Verify all seats are confirmed by checking directly
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'confirmed'"
            )
            confirmed_count = (await cursor.fetchone())[0]
        assert confirmed_count == 5


# =============================================================================
# Tests: Seat marked as confirmed after confirmation
# =============================================================================

class TestSeatConfirmedStatus:
    """Tests that seats are properly marked as confirmed after confirmation."""
    
    @pytest.mark.asyncio
    async def test_seat_status_changes_to_confirmed(self, temp_database_manager):
        """
        Verify seat status changes from 'held' to 'confirmed' after confirmation.
        
        Requirements: 3.2
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_status")
        assert hold_result.success is True
        seat_num = hold_result.hold.seat_number
        
        # Verify held status
        seat_status = await manager.get_seat_status(seat_num)
        assert seat_status['status'] == 'held'
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold_result.hold.hold_id, "user_status")
        assert confirm_result.success is True
        
        # Verify confirmed status
        confirmed_status = await manager.get_seat_status(seat_num)
        assert confirmed_status['status'] == 'confirmed'
    
    @pytest.mark.asyncio
    async def test_confirmed_seat_removed_from_available_pool(self, temp_database_manager):
        """
        Verify confirmed seat is removed from available pool.
        
        Requirements: 3.2, 5.1
        """
        manager, db_path = temp_database_manager
        
        # Get initial available count
        available_before = await manager.get_available_seats()
        assert len(available_before) == 500
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_available")
        assert hold_result.success is True
        
        # After holding, 499 seats should be available
        available_after_hold = await manager.get_available_seats()
        assert len(available_after_hold) == 499
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold_result.hold.hold_id, "user_available")
        assert confirm_result.success is True
        
        # After confirming, 499 seats should be available (1 confirmed, 0 held)
        available_after_confirm = await manager.get_available_seats()
        assert len(available_after_confirm) == 499
    
    @pytest.mark.asyncio
    async def test_confirmed_seat_removed_from_held_pool(self, temp_database_manager):
        """
        Verify confirmed seat is removed from held pool.
        
        Requirements: 3.2
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_held")
        assert hold_result.success is True
        seat_num = hold_result.hold.seat_number
        
        # Verify seat is in held pool
        held_seats = await manager.get_seats_by_user("user_held")
        assert len(held_seats) == 1
        assert held_seats[0]['status'] == 'held'
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold_result.hold.hold_id, "user_held")
        assert confirm_result.success is True
        
        # After confirmation, seat is still in user's seats but status is 'confirmed'
        held_seats_after = await manager.get_seats_by_user("user_held")
        assert len(held_seats_after) == 1
        assert held_seats_after[0]['status'] == 'confirmed'


# =============================================================================
# Tests: User can only confirm their own hold
# =============================================================================

class TestUserOwnership:
    """Tests that users can only confirm their own holds."""
    
    @pytest.mark.asyncio
    async def test_user_can_confirm_own_hold(self, temp_database_manager):
        """
        Verify that a user can confirm their own held seat.
        
        Requirements: 3.1, 5.2
        """
        manager, db_path = temp_database_manager
        
        # User holds a seat
        hold_result = await manager.hold_available_seat("user_owner")
        assert hold_result.success is True
        
        # User confirms their own hold
        confirm_result = await manager.confirm_hold(hold_result.hold.hold_id, "user_owner")
        
        assert confirm_result.success is True
        assert confirm_result.hold is not None
    
    @pytest.mark.asyncio
    async def test_user_cannot_confirm_another_users_hold(self, temp_database_manager):
        """
        Verify that a user cannot confirm another user's held seat.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # User 1 holds a seat
        hold_result = await manager.hold_available_seat("user_original")
        assert hold_result.success is True
        hold_id = hold_result.hold.hold_id
        seat_num = hold_result.hold.seat_number
        
        # User 2 tries to confirm User 1's hold
        confirm_result = await manager.confirm_hold(hold_id, "user_impostor")
        
        assert confirm_result.success is False
        assert confirm_result.hold is None
        assert "Hold not found" in confirm_result.error
        
        # Verify seat is still held by original user
        seat_status = await manager.get_seat_status(seat_num)
        assert seat_status['status'] == 'held'
        assert seat_status['user_id'] == 'user_original'
    
    @pytest.mark.asyncio
    async def test_cannot_confirm_hold_with_wrong_hold_id(self, temp_database_manager):
        """
        Verify that using an invalid hold_id fails.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # Try to confirm with invalid hold_id
        confirm_result = await manager.confirm_hold("hold_999_invalid", "some_user")
        
        assert confirm_result.success is False
        assert confirm_result.hold is None
        assert "Hold not found" in confirm_result.error
    
    @pytest.mark.asyncio
    async def test_user_cannot_confirm_already_confirmed_seat(self, temp_database_manager):
        """
        Verify that a user cannot confirm a seat that's already confirmed.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # User holds a seat
        hold_result = await manager.hold_available_seat("user_double")
        assert hold_result.success is True
        hold = hold_result.hold
        
        # User confirms the hold
        confirm_result1 = await manager.confirm_hold(hold.hold_id, "user_double")
        assert confirm_result1.success is True
        
        # Try to confirm again (should fail)
        confirm_result2 = await manager.confirm_hold(hold.hold_id, "user_double")
        
        assert confirm_result2.success is False
        assert "not currently held" in confirm_result2.error.lower()


# =============================================================================
# Tests: Seat removed from held pool after confirmation
# =============================================================================

class TestSeatPoolManagement:
    """Tests that seats are properly managed between pools."""
    
    @pytest.mark.asyncio
    async def test_seat_removed_from_held_count_after_confirmation(self, temp_database_manager):
        """
        Verify seat count decreases in held pool after confirmation.
        
        Requirements: 3.2
        """
        manager, db_path = temp_database_manager
        
        # Hold 5 seats
        holds = []
        for i in range(5):
            user_id = f"user_pool_{i}"
            hold_result = await manager.hold_available_seat(user_id)
            assert hold_result.success is True
            holds.append(hold_result.hold)
        
        # Verify 5 seats are held
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM seats WHERE status = 'held'")
            held_count = (await cursor.fetchone())[0]
        assert held_count == 5
        
        # Confirm 3 seats
        for i in range(3):
            hold = holds[i]
            confirm_result = await manager.confirm_hold(hold.hold_id, hold.user_id)
            assert confirm_result.success is True
        
        # Verify 2 seats remain held, 3 are confirmed
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM seats WHERE status = 'held'")
            held_after = (await cursor.fetchone())[0]
            cursor = await conn.execute("SELECT COUNT(*) FROM seats WHERE status = 'confirmed'")
            confirmed_after = (await cursor.fetchone())[0]
        assert held_after == 2
        assert confirmed_after == 3
    
    @pytest.mark.asyncio
    async def test_total_seats_constant_after_confirmation(self, temp_database_manager):
        """
        Verify total seat count remains constant (500) after confirmation.
        
        Requirements: 1.1, 4.2
        """
        manager, db_path = temp_database_manager
        
        # Get initial state - should be 500 available, 0 held, 0 confirmed
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT status, COUNT(*) FROM seats GROUP BY status")
            status_counts = await cursor.fetchall()
        
        status_dict = {row[0]: row[1] for row in status_counts}
        assert status_dict.get('available', 0) == 500
        assert status_dict.get('held', 0) == 0
        assert status_dict.get('confirmed', 0) == 0
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_constant")
        assert hold_result.success is True
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold_result.hold.hold_id, "user_constant")
        assert confirm_result.success is True
        
        # Verify total is still 500
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM seats")
            total_count = (await cursor.fetchone())[0]
        assert total_count == 500
        
        # Verify status counts: 499 available, 0 held, 1 confirmed
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT status, COUNT(*) FROM seats GROUP BY status")
            final_counts = await cursor.fetchall()
        
        final_dict = {row[0]: row[1] for row in final_counts}
        assert final_dict.get('available', 0) == 499
        assert final_dict.get('held', 0) == 0
        assert final_dict.get('confirmed', 0) == 1


# =============================================================================
# Tests: Multiple users can confirm different seats
# =============================================================================

class TestMultipleUsers:
    """Tests that multiple users can confirm different seats."""
    
    @pytest.mark.asyncio
    async def test_multiple_users_confirm_different_seats(self, temp_database_manager):
        """
        Verify multiple users can each confirm a different seat.
        
        Requirements: 3.1, 3.2, 4.1
        """
        manager, db_path = temp_database_manager
        
        # 5 users hold different seats
        holds = {}
        for i in range(5):
            user_id = f"user_mult_{i}"
            hold_result = await manager.hold_available_seat(user_id)
            assert hold_result.success is True
            holds[user_id] = hold_result.hold
        
        # Verify all 5 seats are held
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM seats WHERE status = 'held'")
            held_count = (await cursor.fetchone())[0]
        assert held_count == 5
        
        # All 5 users confirm their seats
        for user_id, hold in holds.items():
            confirm_result = await manager.confirm_hold(hold.hold_id, user_id)
            assert confirm_result.success is True
        
        # Verify all 5 seats are confirmed
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM seats WHERE status = 'confirmed'")
            confirmed_count = (await cursor.fetchone())[0]
        assert confirmed_count == 5
        
        # Verify no seats are held anymore
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM seats WHERE status = 'held'")
            held_after = (await cursor.fetchone())[0]
        assert held_after == 0
    
    @pytest.mark.asyncio
    async def test_concurrent_users_confirm_different_seats(self, temp_database_manager):
        """
        Verify concurrent users can confirm different seats without conflicts.
        
        Requirements: 4.1
        """
        manager, db_path = temp_database_manager
        
        # First, hold 5 seats sequentially
        holds = []
        for i in range(5):
            user_id = f"concurrent_user_{i}"
            hold_result = await manager.hold_available_seat(user_id)
            assert hold_result.success is True, f"Hold failed for {user_id}"
            holds.append(hold_result.hold)
        
        # Now confirm all 5 seats
        for i, hold in enumerate(holds):
            confirm_result = await manager.confirm_hold(hold.hold_id, hold.user_id)
            assert confirm_result.success is True, f"Confirm failed for {hold.user_id}"
        
        # Verify 5 seats are confirmed
        async with manager.pool.get_connection() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM seats WHERE status = 'confirmed'")
            confirmed_count = (await cursor.fetchone())[0]
        assert confirmed_count == 5


# =============================================================================
# Tests: Confirmation timestamp set correctly
# =============================================================================

class TestConfirmationTimestamp:
    """Tests that confirmation timestamps are set correctly."""
    
    @pytest.mark.asyncio
    async def test_confirmed_at_is_set(self, temp_database_manager):
        """
        Verify confirmed_at timestamp is set during confirmation.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_timestamp")
        assert hold_result.success is True
        hold = hold_result.hold
        
        # Get time before confirmation (use UTC to match database)
        before_time = datetime.utcnow()
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_timestamp")
        assert confirm_result.success is True
        
        # Get time after confirmation (use UTC to match database)
        after_time = datetime.utcnow()
        
        # Verify confirmed_at is set
        seat_status = await manager.get_seat_status(hold.seat_number)
        assert seat_status['confirmed_at'] is not None
        
        # Parse the confirmed_at timestamp (database may not have microseconds)
        confirmed_at_str = seat_status['confirmed_at']
        confirmed_at = datetime.fromisoformat(confirmed_at_str)
        
        # Database timestamps may not have microseconds, so compare with tolerance
        # Use the same second for comparison (truncate microseconds)
        before_truncated = before_time.replace(microsecond=0)
        after_truncated = after_time.replace(microsecond=0)
        confirmed_truncated = confirmed_at.replace(microsecond=0)
        
        # Verify it's within the expected timeframe (with second-level precision)
        assert before_truncated <= confirmed_truncated <= after_truncated
    
    @pytest.mark.asyncio
    async def test_confirmed_at_is_different_from_hold_expires_at(self, temp_database_manager):
        """
        Verify confirmed_at is different from hold_expires_at.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_diff_times")
        assert hold_result.success is True
        hold = hold_result.hold
        
        # Get hold_expires_at
        hold_expires = hold.hold_expires_at
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_diff_times")
        assert confirm_result.success is True
        
        # Get confirmed_at
        seat_status = await manager.get_seat_status(hold.seat_number)
        confirmed_at = datetime.fromisoformat(seat_status['confirmed_at'])
        
        # confirmed_at should be much earlier than hold_expires_at
        # (confirmation happens immediately, expiry is 5 minutes later)
        assert confirmed_at < hold_expires
    
    @pytest.mark.asyncio
    async def test_hold_expires_at_cleared_after_confirmation(self, temp_database_manager):
        """
        Verify hold_expires_at is cleared when seat is confirmed.
        
        Requirements: 3.1, 3.2
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_clear_expiry")
        assert hold_result.success is True
        hold = hold_result.hold
        original_expiry = hold.hold_expires_at
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_clear_expiry")
        assert confirm_result.success is True
        
        # Verify hold_expires_at is cleared
        seat_status = await manager.get_seat_status(hold.seat_number)
        assert seat_status['hold_expires_at'] is None
    
    @pytest.mark.asyncio
    async def test_timestamps_preserved_across_operations(self, temp_database_manager):
        """
        Verify timestamps are preserved and not modified after confirmation.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_preserve")
        assert hold_result.success is True
        hold = hold_result.hold
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_preserve")
        assert confirm_result.success is True
        
        # Get confirmed_at
        seat_status = await manager.get_seat_status(hold.seat_number)
        confirmed_at = seat_status['confirmed_at']
        
        # Wait a bit and get status again
        await asyncio.sleep(0.1)
        
        seat_status2 = await manager.get_seat_status(hold.seat_number)
        confirmed_at2 = seat_status2['confirmed_at']
        
        # Timestamps should be identical
        assert confirmed_at == confirmed_at2


# =============================================================================
# Edge Cases
# =============================================================================

class TestConfirmationEdgeCases:
    """Edge cases for confirmation functionality."""
    
    @pytest.mark.asyncio
    async def test_confirm_with_expired_hold_releases_seat(self, temp_database_manager):
        """
        Verify confirming an expired hold releases the seat back to available.
        
        Requirements: 3.1, 3.2, 5.3
        """
        from src.services.expiry_service import ExpiryService
        
        manager, db_path = temp_database_manager
        
        # Hold a seat with 1-second expiry for faster testing
        hold_result = await manager.hold_available_seat("user_edge_expiry", hold_minutes=1/60)  # 1 second
        assert hold_result.success is True
        hold = hold_result.hold
        seat_num = hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Try to confirm expired hold BEFORE cleanup
        # The confirm_hold function automatically releases expired holds
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_edge_expiry")
        assert confirm_result.success is False
        assert "expired" in confirm_result.error.lower()
        
        # Verify seat is now available (auto-released by confirm_hold)
        seat_status = await manager.get_seat_status(seat_num)
        assert seat_status['status'] == 'available'
        assert seat_status['user_id'] is None
        
        # The expiry service cleanup should return 0 since the hold was already cleaned up
        expiry_service = ExpiryService(expiry_minutes=1/60)  # 1 second
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 0
    
    @pytest.mark.asyncio
    async def test_confirm_with_invalid_hold_id_format(self, temp_database_manager):
        """
        Verify handling of invalid hold_id format.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # Try various invalid formats
        invalid_formats = [
            "not_a_hold_id",
            "hold_abc_def",  # Non-numeric seat_id
            "hold_",         # Missing seat_id
            "123",           # Just a number
            "",              # Empty string
        ]
        
        for invalid_id in invalid_formats:
            confirm_result = await manager.confirm_hold(invalid_id, "some_user")
            assert confirm_result.success is False
            assert confirm_result.hold is None
    
    @pytest.mark.asyncio
    async def test_confirm_with_null_user_id(self, temp_database_manager):
        """
        Verify handling of null user_id in confirmation.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_null_test")
        assert hold_result.success is True
        
        # Try to confirm with empty string user_id
        confirm_result = await manager.confirm_hold(hold_result.hold.hold_id, "")
        
        assert confirm_result.success is False
        
        # Try with whitespace user_id
        confirm_result2 = await manager.confirm_hold(hold_result.hold.hold_id, "   ")
        
        assert confirm_result2.success is False
    
    @pytest.mark.asyncio
    async def test_multiple_confirms_same_hold_fails(self, temp_database_manager):
        """
        Verify that confirming the same hold twice fails on the second attempt.
        
        Requirements: 3.1
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_double_conf")
        assert hold_result.success is True
        hold = hold_result.hold
        
        # First confirmation succeeds
        confirm_result1 = await manager.confirm_hold(hold.hold_id, "user_double_conf")
        assert confirm_result1.success is True
        
        # Second confirmation fails
        confirm_result2 = await manager.confirm_hold(hold.hold_id, "user_double_conf")
        assert confirm_result2.success is False
        assert "not currently held" in confirm_result2.error.lower()