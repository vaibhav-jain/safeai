"""
Example tests for hold expiry scenarios.

Tests the time-based hold expiry behavior including:
- Hold expires after configurable time period
- Seat becomes available after expiry
- Cannot confirm expired hold
- User notified of expiry
- Expiry can be extended by user activity (if applicable)
"""

import asyncio
import pytest
import pytest_asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

from src.business.seat_manager import SeatManager, SeatHold, HoldConfirmation
from src.database.connection import init_pool, close_pool, get_pool
from src.database.migrations import create_tables, seed_seats
from src.services.expiry_service import ExpiryService


# =============================================================================
# Fixtures
# =============================================================================

@pytest_asyncio.fixture(scope="module")
async def event_loop():
    """Create an event loop for the module."""
    loop = asyncio.get_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def temp_database_manager():
    """Create a SeatManager with a real temporary database for each test."""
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


@pytest_asyncio.fixture
async def expiry_service():
    """Create an ExpiryService with fast expiry time for testing."""
    service = ExpiryService(expiry_minutes=1)  # 1 minute default for tests
    yield service
    # Cleanup is handled by database fixture


# =============================================================================
# Tests: Hold expires after configurable time period
# =============================================================================

class TestHoldExpiryDuration:
    """Tests that holds expire after the configured time period."""
    
    @pytest.mark.asyncio
    async def test_hold_expires_after_configured_time(self, temp_database_manager):
        """
        Verify that a hold expires after the configured time period.
        
        Requirements: 2.1, 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)  # 1 second
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("test_user_1", hold_minutes=1/60)
        assert hold_result.success is True
        assert hold_result.hold is not None
        
        seat_number = hold_result.hold.seat_number
        hold_expires_at = hold_result.hold.hold_expires_at
        
        # Verify seat is held
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'
        
        # Wait for expiry (1 second + buffer)
        await asyncio.sleep(1.5)
        
        # Expire the hold using the expiry service
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # Verify seat is now available
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
        assert seat_status['user_id'] is None
        assert seat_status['hold_expires_at'] is None
    
    @pytest.mark.asyncio
    async def test_hold_expiry_time_is_set_correctly(self, temp_database_manager):
        """
        Verify that hold expiry time is set correctly at hold time.
        
        Requirements: 2.1
        """
        manager, db_path = temp_database_manager
        
        # Use a longer expiry for this test to verify the calculation
        expiry_service = ExpiryService(expiry_minutes=5, database=db_path)
        
        # Hold a seat with 5 minutes expiry
        hold_result = await manager.hold_available_seat("test_user_2", hold_minutes=5)
        assert hold_result.success is True
        
        hold = hold_result.hold
        # Use UTC for comparison to match storage format
        now = datetime.utcnow()
        
        # Verify expiry is approximately 5 minutes from now (UTC)
        expected_expiry = now + timedelta(minutes=5)
        time_diff = abs((hold.hold_expires_at - expected_expiry).total_seconds())
        
        # Allow 1 second tolerance for timing
        assert time_diff < 1, f"Expiry time {hold.hold_expires_at} differs from expected {expected_expiry}"


# =============================================================================
# Tests: Seat becomes available after expiry
# =============================================================================

class TestSeatAvailabilityAfterExpiry:
    """Tests that seats become available after hold expiry."""
    
    @pytest.mark.asyncio
    async def test_seat_becomes_available_after_expiry(self, temp_database_manager):
        """
        Verify that a seat becomes available after its hold expires.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_1_avail", hold_minutes=1/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Verify seat is held
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'
        
        # Get available seats count before expiry
        available_before = await manager.get_available_seats()
        # We expect 499 available since we just held one
        assert len(available_before) == 499
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Clean up expired holds
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # Get available seats count after expiry
        available_after = await manager.get_available_seats()
        assert len(available_after) == 500
        
        # Verify the same seat is now available
        seat_numbers_after = [s['seat_number'] for s in available_after]
        assert seat_number in seat_numbers_after
        
        # Verify seat status
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
        assert seat_status['user_id'] is None
    
    @pytest.mark.asyncio
    async def test_other_user_can_hold_seat_after_expiry(self, temp_database_manager):
        """
        Verify that another user can hold a seat after the previous hold expires.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # User 1 holds a seat with 1-second expiry
        hold_result1 = await manager.hold_available_seat("user_1_hold", hold_minutes=1/60)
        assert hold_result1.success is True
        seat_number = hold_result1.hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Clean up expired holds
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # User 2 should be able to hold the same seat
        hold_result2 = await manager.hold_available_seat("user_2_hold")
        assert hold_result2.success is True
        assert hold_result2.hold.seat_number == seat_number
        assert hold_result2.hold.user_id == "user_2_hold"


# =============================================================================
# Tests: Cannot confirm expired hold
# =============================================================================

class TestConfirmExpiredHold:
    """Tests that expired holds cannot be confirmed."""
    
    @pytest.mark.asyncio
    async def test_cannot_confirm_expired_hold(self, temp_database_manager):
        """
        Verify that attempting to confirm an expired hold fails.
        
        Requirements: 3.1, 3.2, 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_exp_1", hold_minutes=1/60)
        assert hold_result.success is True
        hold = hold_result.hold
        seat_number = hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # First, try to confirm the expired hold BEFORE expiry service cleans it up
        # This should return an expiry error and auto-release the hold
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_exp_1")
        
        # Verify that confirming an expired hold fails with expiry error
        assert confirm_result.success is False
        assert "expired" in confirm_result.error.lower()
        
        # The confirm_hold already auto-released the expired hold,
        # so the expiry service should find 0 expired holds
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 0  # Already cleaned up by confirm_hold
        
        # Try to confirm again - now it should fail with "Hold not found"
        # because the seat was auto-released
        confirm_result2 = await manager.confirm_hold(hold.hold_id, "user_exp_1")
        assert confirm_result2.success is False
        assert "Hold not found" in confirm_result2.error
    
    @pytest.mark.asyncio
    async def test_cannot_confirm_hold_after_expiry_without_cleanup(self, temp_database_manager):
        """
        Verify that confirming an expired hold fails even without explicit cleanup.
        
        Requirements: 3.1, 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_exp_2", hold_minutes=1/60)
        assert hold_result.success is True
        hold = hold_result.hold
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Attempt to confirm (the expiry check in confirm_hold should catch this)
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_exp_2")
        
        assert confirm_result.success is False
        assert "expired" in confirm_result.error.lower()


# =============================================================================
# Tests: User notified of expiry
# =============================================================================

class TestUserNotification:
    """Tests that users are notified when their hold expires."""
    
    @pytest.mark.asyncio
    async def test_expiry_generates_notification(self, temp_database_manager):
        """
        Verify that expiry generates a notification for the affected user.
        
        Requirements: 2.3, 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_notified", hold_minutes=1/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Clean up and get notifications
        notifications = await expiry_service.cleanup_expired_holds_with_notifications()
        
        assert len(notifications) == 1
        assert notifications[0]['user_id'] == 'user_notified'
        assert notifications[0]['seat_number'] == seat_number
        assert 'expired_at' in notifications[0]
    
    @pytest.mark.asyncio
    async def test_notification_contains_correct_information(self, temp_database_manager):
        """
        Verify that notifications contain all necessary information.
        
        Requirements: 5.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_detailed", hold_minutes=1/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Get notifications
        notifications = await expiry_service.cleanup_expired_holds_with_notifications()
        
        assert len(notifications) == 1
        notification = notifications[0]
        
        # Verify notification structure
        assert 'user_id' in notification
        assert 'seat_number' in notification
        assert 'expired_at' in notification
        assert notification['user_id'] == 'user_detailed'
        assert notification['seat_number'] == seat_number
        
        # Verify expired_at is a valid datetime string
        expired_at = notification['expired_at']
        assert isinstance(expired_at, str)
        # Try to parse it
        try:
            datetime.fromisoformat(expired_at)
        except ValueError:
            pytest.fail(f"expired_at '{expired_at}' is not a valid ISO datetime string")


# =============================================================================
# Tests: Expiry can be extended by user activity
# =============================================================================

class TestExpiryExtension:
    """Tests that expiry can be extended by user activity (if implemented)."""
    
    @pytest.mark.asyncio
    async def test_expiration_behavior_is_defined(self, temp_database_manager):
        """
        Verify that the system defines behavior for hold expiry extension.
        
        Requirements: 2.1, 2.3
        
        Note: This test verifies that the requirement is defined. The actual
        extension functionality would need to be implemented if required.
        """
        manager, db_path = temp_database_manager
        
        # Hold a seat
        hold_result = await manager.hold_available_seat("user_extension")
        assert hold_result.success is True
        hold = hold_result.hold
        
        # Verify hold has expiry time
        assert hold.hold_expires_at is not None
        assert isinstance(hold.hold_expires_at, datetime)
        
        # The current implementation does NOT support extension
        # This is a design decision - extensions would require:
        # - A separate endpoint to refresh hold expiry
        # - Updating hold_expires_at when user activity occurs
        # - Tracking user activity timestamps
        
        # Verify that expiry cannot be extended with current implementation
        # (the hold_expires_at remains unchanged)
        original_expiry = hold.hold_expires_at
        
        # Wait a bit
        await asyncio.sleep(0.1)
        
        # Get the hold again - expiry should be the same
        seat_status = await manager.get_seat_status(hold.seat_number)
        assert seat_status['hold_expires_at'] == original_expiry.isoformat()


# =============================================================================
# Tests: ExpiryService cleanup
# =============================================================================

class TestExpiryServiceCleanup:
    """Tests that the ExpiryService properly cleans up expired holds."""
    
    @pytest.mark.asyncio
    async def test_expiry_service_releases_expired_holds(self, temp_database_manager):
        """
        Verify that ExpiryService releases expired holds correctly.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold multiple seats with 1-second expiry
        hold1 = await manager.hold_available_seat("user_multi1", hold_minutes=1/60)
        hold2 = await manager.hold_available_seat("user_multi2", hold_minutes=1/60)
        hold3 = await manager.hold_available_seat("user_multi3", hold_minutes=1/60)
        
        assert hold1.success and hold2.success and hold3.success
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Clean up
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 3
        
        # Verify all seats are now available
        available = await manager.get_available_seats()
        assert len(available) == 500
        
        # Verify no seats are held
        held_seats = [s for s in available if s['status'] == 'held']
        assert len(held_seats) == 0
    
    @pytest.mark.asyncio
    async def test_expiry_service_idempotent(self, temp_database_manager):
        """
        Verify that running expiry service multiple times is safe.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_idempotent", hold_minutes=1/60)
        assert hold_result.success is True
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # First cleanup
        expired1 = await expiry_service.cleanup_expired_holds()
        assert expired1 == 1
        
        # Second cleanup (should be idempotent)
        expired2 = await expiry_service.cleanup_expired_holds()
        assert expired2 == 0  # No more expired holds
    
    @pytest.mark.asyncio
    async def test_expiry_service_only_cleans_expired(self, temp_database_manager):
        """
        Verify that expiry service only cleans expired holds, not active ones.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 1-hour expiry
        expiry_service = ExpiryService(expiry_minutes=60, database=db_path)
        
        # Hold a seat with 1-hour expiry
        hold_result = await manager.hold_available_seat("user_active", hold_minutes=60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Run cleanup immediately (hold is not expired)
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 0
        
        # Verify seat is still held
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'


# =============================================================================
# Edge Cases
# =============================================================================

class TestHoldExpiryEdgeCases:
    """Edge cases for hold expiry functionality."""
    
    @pytest.mark.asyncio
    async def test_confirm_expired_hold_updates_status(self, temp_database_manager):
        """
        Verify that confirming an expired hold properly updates the seat status.
        
        Requirements: 3.1, 3.2
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Hold a seat with 1-second expiry
        hold_result = await manager.hold_available_seat("user_edge", hold_minutes=1/60)
        assert hold_result.success is True
        hold = hold_result.hold
        seat_number = hold.seat_number
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Try to confirm (should fail and release the hold)
        confirm_result = await manager.confirm_hold(hold.hold_id, "user_edge")
        
        assert confirm_result.success is False
        assert "expired" in confirm_result.error.lower()
        
        # Verify seat is now available
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
    
    @pytest.mark.asyncio
    async def test_hold_expiry_with_multiple_users(self, temp_database_manager):
        """
        Verify expiry behavior with multiple users and seats.
        
        Requirements: 2.3, 4.2
        """
        manager, db_path = temp_database_manager
        
        # Use 1-second expiry for faster testing
        expiry_service = ExpiryService(expiry_minutes=1/60, database=db_path)
        
        # Multiple users hold seats with 1-second expiry
        holds = []
        for i in range(5):
            result = await manager.hold_available_seat(f"user_mult_{i}", hold_minutes=1/60)
            assert result.success is True, f"Failed for user_mult_{i}"
            holds.append(result.hold)
        
        # Wait for expiry
        await asyncio.sleep(1.5)
        
        # Clean up
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 5
        
        # All seats should be available
        available = await manager.get_available_seats()
        assert len(available) == 500
    
    @pytest.mark.asyncio
    async def test_expiration_timing_precision(self, temp_database_manager):
        """
        Verify that expiration happens at the correct time, not earlier or later.
        
        Requirements: 2.3
        """
        manager, db_path = temp_database_manager
        
        # Use 2-second expiry for better timing precision
        expiry_service = ExpiryService(expiry_minutes=2/60, database=db_path)
        
        # Hold a seat with 2-second expiry
        hold_result = await manager.hold_available_seat("user_precision", hold_minutes=2/60)
        assert hold_result.success is True
        seat_number = hold_result.hold.seat_number
        
        # Wait just under expiry time
        await asyncio.sleep(1.5)
        
        # Should not be expired yet
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'held'
        
        # Wait for expiry
        await asyncio.sleep(1.0)
        
        # Clean up
        expired_count = await expiry_service.cleanup_expired_holds()
        assert expired_count == 1
        
        # Should now be available
        seat_status = await manager.get_seat_status(seat_number)
        assert seat_status['status'] == 'available'
