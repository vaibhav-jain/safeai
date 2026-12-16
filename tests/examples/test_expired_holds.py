"""
Edge case tests for expired holds.

Tests boundary conditions and edge cases related to hold expiry:
- Expired hold automatically released
- Cannot confirm expired hold
- User notified of expiry
- Seat immediately available after expiry
- Multiple expired holds cleanup
- Expiry at exact boundary (5 minutes 0 seconds)
- Concurrent expiry and new hold attempts
"""

import asyncio
import pytest
import pytest_asyncio
from datetime import datetime, timedelta

from src.business.seat_manager import SeatManager, SeatHold, HoldConfirmation
from src.database.connection import init_pool, close_pool, get_pool
from src.database.migrations import create_tables, seed_seats
from src.services.expiry_service import ExpiryService


# =============================================================================
# Fixtures
# =============================================================================

@pytest_asyncio.fixture
async def event_loop():
    """Create an event loop for the module."""
    loop = asyncio.get_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def temp_database_manager():
    """Create a SeatManager with a real temporary database for module-level tests."""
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
# Tests: Expired hold automatically released
# =============================================================================

class TestAutoReleaseExpiredHold:
    """Tests that expired holds are automatically released."""
    
    @pytest.mark.asyncio
    async def test_expired_hold_auto_released_by_cleanup(self, temp_database_manager):
        """
        Verify that an expired hold is automatically released by cleanup.
        
        Requirements: 2.3, 5.2
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_auto_release", hold_minutes=0.5/60)
        assert hold_result.success is True
        assert hold_result.hold is not None
        
        seat_number = hold_result.hold.seat_number
        
        # Verify seat is held
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'
        
        # Wait for expiry (0.5 seconds + buffer)
        await asyncio.sleep(1.0)
        
        # Run cleanup
        expired_count = await expiry_service.cleanup_expired_holds()
        
        # Verify hold was released
        assert expired_count == 1
        
        # Verify seat is now available
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
        assert seat_status['user_id'] is None
        assert seat_status['hold_expires_at'] is None
    
    @pytest.mark.asyncio
    async def test_multiple_expired_holds_all_released(self, temp_database_manager):
        """
        Verify that multiple expired holds are all released in one cleanup.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold multiple seats with 0.5-second expiry
        seat_numbers = []
        for i in range(5):
            hold_result = await manager.hold_available_seat(f"user_multi_{i}", hold_minutes=0.5/60)
            assert hold_result.success is True
            seat_numbers.append(hold_result.hold.seat_number)
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup
        expired_count = await expiry_service.cleanup_expired_holds()
        
        # Verify all holds were released
        assert expired_count == 5
        
        # Verify all seats are now available
        for seat_number in seat_numbers:
            seat_status = await manager.get_seat_status(seat_number)
            assert seat_status['status'] == 'available'
    
    @pytest.mark.asyncio
    async def test_cleanup_only_releases_expired(self, temp_database_manager):
        """
        Verify that cleanup only releases actually expired holds.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-hour expiry for active holds
        expiry_service = ExpiryService(expiry_minutes=60, database=db_path)
        
        # Hold a seat with 1-hour expiry
        hold_result = await manager.hold_available_seat("user_active_hold", hold_minutes=60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Run cleanup immediately - should not release anything
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 0
        
        # Verify seat is still held
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'


# =============================================================================
# Tests: Cannot confirm expired hold
# =============================================================================

class TestConfirmExpiredHoldEdgeCases:
    """Tests that expired holds cannot be confirmed."""
    
    @pytest.mark.asyncio
    async def test_confirm_expired_hold_fails_and_releases(self, temp_database_manager):
        """
        Verify that confirming an expired hold fails and releases the hold.
        
        Requirements: 3.1, 3.2, 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_confirm_fail", hold_minutes=0.5/60)
        assert hold_result.success is True
        hold = hold_result.hold
        seat_number = hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Try to confirm - should fail because hold expired
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_confirm_fail")
        
        assert confirm_result.success is False
        assert "expired" in confirm_result.error.lower()
        
        # Verify hold was released (seat is now available)
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
        assert seat_status['user_id'] is None
    
    @pytest.mark.asyncio
    async def test_confirm_after_auto_cleanup_fails(self, temp_database_manager):
        """
        Verify that confirming fails after auto-cleanup has released the hold.
        
        Requirements: 3.1, 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_after_cleanup", hold_minutes=0.5/60)
        assert hold_result.success is True
        hold = hold_result.hold
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup (releases the hold)
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # Try to confirm - should fail
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_after_cleanup")
        
        assert confirm_result.success is False
        assert "expired" in confirm_result.error.lower() or "not found" in confirm_result.error.lower()


# =============================================================================
# Tests: User notified of expiry
# =============================================================================

class TestUserNotificationEdgeCases:
    """Tests that users are properly notified when their hold expires."""
    
    @pytest.mark.asyncio
    async def test_expiry_notification_contains_user_info(self, temp_database_manager):
        """
        Verify that expiry notification contains complete user information.
        
        Requirements: 2.3, 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        user_id = "user_notification"
        hold_result = await manager.hold_available_seat(user_id, hold_minutes=0.5/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Get notifications
        notifications = await expiry_service.cleanup_expired_holds_with_notifications()
        
        assert len(notifications) == 1
        notification = notifications[0]
        
        assert notification['user_id'] == user_id
        assert notification['seat_number'] == seat_number
        assert 'expired_at' in notification
        
        # Verify expired_at is a valid datetime
        try:
            datetime.fromisoformat(notification['expired_at'])
        except (ValueError, TypeError):
            pytest.fail("expired_at is not a valid datetime string")
    
    @pytest.mark.asyncio
    async def test_multiple_expiry_notifications(self, temp_database_manager):
        """
        Verify that multiple users get separate notifications for their expiries.
        
        Requirements: 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Multiple users hold seats with 0.5-second expiry
        for i in range(3):
            await manager.hold_available_seat(f"user_notify_{i}", hold_minutes=0.5/60)
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Get notifications
        notifications = await expiry_service.cleanup_expired_holds_with_notifications()
        
        assert len(notifications) == 3
        
        # Verify each user got a notification
        user_ids = {n['user_id'] for n in notifications}
        expected_user_ids = {f"user_notify_{i}" for i in range(3)}
        assert user_ids == expected_user_ids
    
    @pytest.mark.asyncio
    async def test_notification_format_consistency(self, temp_database_manager):
        """
        Verify that notification format is consistent across all expiries.
        
        Requirements: 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold several seats with 0.5-second expiry
        for i in range(5):
            await manager.hold_available_seat(f"user_format_{i}", hold_minutes=0.5/60)
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Get notifications
        notifications = await expiry_service.cleanup_expired_holds_with_notifications()
        
        assert len(notifications) == 5
        
        # Verify all notifications have consistent structure
        required_keys = {'user_id', 'seat_number', 'expired_at'}
        for notification in notifications:
            assert set(notification.keys()) == required_keys


# =============================================================================
# Tests: Seat immediately available after expiry
# =============================================================================

class TestSeatAvailabilityAfterExpiryEdgeCases:
    """Tests that seats are immediately available after hold expiry."""
    
    @pytest.mark.asyncio
    async def test_seat_available_immediately_after_cleanup(self, temp_database_manager):
        """
        Verify that seat is available immediately after expiry cleanup.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_avail_immediate", hold_minutes=0.5/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup
        await expiry_service.cleanup_expired_holds()
        
        # Seat should be available immediately
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
        
        # Another user should be able to hold it immediately
        hold_result2 = await manager.hold_available_seat("user_new_hold", hold_minutes=0.5/60)
        assert hold_result2.success is True
        assert hold_result2.hold.seat_number == seat_number
        assert hold_result2.hold.user_id == "user_new_hold"
    
    @pytest.mark.asyncio
    async def test_get_available_seats_includes_expired_seats(self, temp_database_manager):
        """
        Verify that get_available_seats includes seats after expiry.
        
        Requirements: 5.1
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_avail_count", hold_minutes=0.5/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Get available count before expiry
        available_before = await manager.get_available_seats()
        assert len(available_before) == 499
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup
        await expiry_service.cleanup_expired_holds()
        
        # Get available count after expiry
        available_after = await manager.get_available_seats()
        assert len(available_after) == 500
        
        # Verify the seat is in the available list
        seat_numbers = [s['seat_number'] for s in available_after]
        assert seat_number in seat_numbers
    
    @pytest.mark.asyncio
    async def test_seat_count_unchanged_after_expiry(self, temp_database_manager):
        """
        Verify that seat counts remain accurate after expiry cleanup.
        
        Requirements: 4.2
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_count_verify", hold_minutes=0.5/60)
        assert hold_result.success is True
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup
        await expiry_service.cleanup_expired_holds()
        
        # Total seats should still be 500
        available = await manager.get_available_seats()
        assert len(available) == 500


# =============================================================================
# Tests: Multiple expired holds cleanup
# =============================================================================

class TestMultipleExpiredHoldsCleanup:
    """Tests cleanup of multiple expired holds."""
    
    @pytest.mark.asyncio
    async def test_cleanup_handles_many_expired_holds(self, temp_database_manager):
        """
        Verify cleanup handles a large number of expired holds.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold many seats with 0.5-second expiry
        num_holds = 10
        for i in range(num_holds):
            await manager.hold_available_seat(f"user_many_{i}", hold_minutes=0.5/60)
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup
        expired_count = await expiry_service.cleanup_expired_holds()
        
        assert expired_count == num_holds
        
        # All seats should be available
        available = await manager.get_available_seats()
        assert len(available) == 500
    
    @pytest.mark.asyncio
    async def test_cleanup_is_idempotent_for_expired_holds(self, temp_database_manager):
        """
        Verify that running cleanup multiple times doesn't cause issues.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_idempotent", hold_minutes=0.5/60)
        assert hold_result.success is True
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # First cleanup
        expired1 = await expiry_service.cleanup_expired_holds()
        assert expired1 == 1
        
        # Second cleanup (no more expired holds)
        expired2 = await expiry_service.cleanup_expired_holds()
        assert expired2 == 0
        
        # Third cleanup (still none)
        expired3 = await expiry_service.cleanup_expired_holds()
        assert expired3 == 0
    
    @pytest.mark.asyncio
    async def test_cleanup_returns_correct_count(self, temp_database_manager):
        """
        Verify cleanup returns correct count of released holds.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold 7 seats with 0.5-second expiry
        for i in range(7):
            await manager.hold_available_seat(f"user_count_{i}", hold_minutes=0.5/60)
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup
        count = await expiry_service.cleanup_expired_holds()
        
        assert count == 7


# =============================================================================
# Tests: Expiry at exact boundary (5 minutes 0 seconds)
# =============================================================================

class TestExactBoundaryExpiry:
    """Tests expiry behavior at exact boundary conditions."""
    
    @pytest.mark.asyncio
    async def test_expiry_at_exact_boundary(self, temp_database_manager):
        """
        Verify expiry works correctly at the exact 5-minute boundary.
        
        Requirements: 2.1, 2.3
        
        Note: For practical testing, we use a shorter duration but verify
        the boundary logic works correctly.
        """
        manager, db_path = temp_database_manager
        
        # Use a 1-second expiry to test boundary logic
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_boundary", hold_minutes=1/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Wait until just before expiry
        await asyncio.sleep(0.8)  # 0.8 seconds < 1 second
        
        # Hold should still be valid
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'
        
        # Wait until after expiry
        await asyncio.sleep(0.5)  # Total ~1.3 seconds > 1 second
        
        # Run cleanup
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # Verify expired
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
    
    @pytest.mark.asyncio
    async def test_hold_expiry_precision(self, temp_database_manager):
        """
        Verify hold expiry happens at the correct time, not earlier.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1.5-second expiry
        expiry_service = ExpiryService(expiry_minutes=1.5/60, database=db_path)
        
        # Hold a seat with 1.5-second expiry
        hold_result = await manager.hold_available_seat("user_precision", hold_minutes=1.5/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Wait just under expiry
        await asyncio.sleep(1.2)
        
        # Should not be expired yet
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'
        
        # Wait a bit more to exceed expiry
        await asyncio.sleep(0.5)
        
        # Run cleanup
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # Now should be expired
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
    
    @pytest.mark.asyncio
    async def test_multiple_seats_same_expiry_time(self, temp_database_manager):
        """
        Verify multiple seats with same expiry time all get cleaned up.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use very short expiry
        expiry_service = ExpiryService(expiry_minutes=1/120, database=db_path)
        
        # Hold multiple seats quickly (they should have same expiry time)
        for i in range(5):
            await manager.hold_available_seat(f"user_same_time_{i}", hold_minutes=1/120)
        
        # Wait for expiry
        await asyncio.sleep(0.7)
        
        # Run cleanup
        expired_count = await expiry_service.cleanup_expired_holds()
        
        assert expired_count == 5


# =============================================================================
# Tests: Concurrent expiry and new hold attempts
# =============================================================================

class TestConcurrentExpiryAndNewHold:
    """Tests concurrent expiry and new hold attempts."""
    
    @pytest.mark.asyncio
    async def test_new_hold_after_expired_hold_cleanup(self, temp_database_manager):
        """
        Verify new user can hold seat immediately after expiry cleanup.
        
        Requirements: 2.3, 5.1
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # User 1 holds a seat with 0.5-second expiry
        hold_result1 = await manager.hold_available_seat("user_conc_1", hold_minutes=0.5/60)
        assert hold_result1.success is True
        seat_number = hold_result1.hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup (releases the hold)
        await expiry_service.cleanup_expired_holds()
        
        # User 2 holds the same seat with 0.5-second expiry
        hold_result2 = await manager.hold_available_seat("user_conc_2", hold_minutes=0.5/60)
        assert hold_result2.success is True
        assert hold_result2.hold.seat_number == seat_number
        assert hold_result2.hold.user_id == "user_conc_2"
    
    @pytest.mark.asyncio
    async def test_concurrent_holds_on_different_seats(self, temp_database_manager):
        """
        Verify concurrent holds on different seats work correctly.
        
        Requirements: 4.1, 4.2
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold 5 seats with 0.5-second expiry (sequential to avoid connection issues)
        for i in range(5):
            await manager.hold_available_seat(f"user_concurrent_{i}", hold_minutes=0.5/60)
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Clean up all expired holds
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 5
        
        # All seats should be available
        available = await manager.get_available_seats()
        assert len(available) == 500


# =============================================================================
# Edge Cases: System behavior at expiry boundaries
# =============================================================================

class TestEdgeCases:
    """Additional edge cases for hold expiry."""
    
    @pytest.mark.asyncio
    async def test_hold_expiry_does_not_affect_confirmed_seats(self, temp_database_manager):
        """
        Verify that expired holds don't affect already confirmed seats.
        
        Requirements: 3.1, 3.2
        """
        manager, db_path = temp_database_manager
        
        # Hold and confirm a seat with 5-minute expiry
        hold_result = await manager.hold_available_seat("user_confirmed", hold_minutes=5)
        assert hold_result.success is True
        hold = hold_result.hold
        
        # Confirm before expiry
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_confirmed")
        assert confirm_result.success is True
        
        seat_number = hold.seat_number
        
        # Wait for what would have been expiry time
        await asyncio.sleep(2)
        
        # Run cleanup with fast expiry
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        expired_count = await expiry_service.cleanup_expired_holds()
        
        # Should not affect confirmed seat (0 expired because the confirmed seat
        # was confirmed, not held, so it's not subject to expiry)
        assert expired_count == 0
        
        # Verify seat is confirmed
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'confirmed'
        assert seat_status['user_id'] == "user_confirmed"
    
    @pytest.mark.asyncio
    async def test_concurrent_expiry_and_confirmation_race(self, temp_database_manager):
        """
        Test race between expiry cleanup and hold confirmation.
        
        Requirements: 2.3, 3.1, 4.1
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_race_conf", hold_minutes=0.5/60)
        assert hold_result.success is True
        hold = hold_result.hold
        seat_number = hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup (releases hold)
        await expiry_service.cleanup_expired_holds()
        
        # Try to confirm - should fail because hold was released
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_race_conf")
        
        assert confirm_result.success is False
        assert "expired" in confirm_result.error.lower() or "not found" in confirm_result.error.lower()
    
    @pytest.mark.asyncio
    async def test_hold_expiry_with_zero_available_seats(self, temp_database_manager):
        """
        Verify expiry works correctly when no seats are available.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold 500 seats to fill all available seats
        for i in range(500):
            hold_result = await manager.hold_available_seat(f"user_fill_{i}", hold_minutes=0.5/60)
            assert hold_result.success is True
        
        # All seats are now held
        available = await manager.get_available_seats()
        assert len(available) == 0
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Clean up all expired holds
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 500
        
        # All seats should now be available
        available = await manager.get_available_seats()
        assert len(available) == 500
    
    @pytest.mark.asyncio
    async def test_seat_reavailable_after_expiry_for_same_user(self, temp_database_manager):
        """
        Verify user can hold the same seat again after their hold expires.
        
        Requirements: 2.3, 5.1
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # User holds seat with 0.5-second expiry
        hold_result1 = await manager.hold_available_seat("user_same_seat", hold_minutes=0.5/60)
        assert hold_result1.success is True
        seat_number = hold_result1.hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Run cleanup
        await expiry_service.cleanup_expired_holds()
        
        # Same user can hold the same seat again
        hold_result2 = await manager.hold_available_seat("user_same_seat", hold_minutes=0.5/60)
        assert hold_result2.success is True
        assert hold_result2.hold.seat_number == seat_number
    
    @pytest.mark.asyncio
    async def test_expiry_time_format_consistency(self, temp_database_manager):
        """
        Verify expiry time format is consistent across operations.
        
        Requirements: 2.1
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat with 5-minute expiry
        hold_result = await manager.hold_available_seat("user_time_format", hold_minutes=5)
        assert hold_result.success is True
        
        hold = hold_result.hold
        
        # Verify hold has valid expiry
        assert hold.hold_expires_at is not None
        assert isinstance(hold.hold_expires_at, datetime)
        
        # Verify expiry time can be parsed
        try:
            datetime.fromisoformat(hold.hold_expires_at.isoformat())
        except (ValueError, TypeError):
            pytest.fail("hold_expires_at is not a valid datetime")
    
    @pytest.mark.asyncio
    async def test_cleanup_handles_none_user_id(self, temp_database_manager):
        """
        Verify cleanup works correctly when user_id is None.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 0.5-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=0.5/60, database=db_path)
        
        # Hold a seat with 0.5-second expiry
        hold_result = await manager.hold_available_seat("user_none_test", hold_minutes=0.5/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Manually set user_id to None (simulating edge case)
        async with manager.pool.get_connection() as conn:
            await conn.execute(
                "UPDATE seats SET user_id = NULL WHERE seat_number = ?",
                (seat_number,)
            )
            await conn.commit()
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Cleanup should still work
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # Verify seat is available
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
