"""
Unit tests for SeatManager hold/confirm operations.

Tests the core business logic for seat management including:
- hold_available_seat: Basic hold, no available seats, user already has hold
- confirm_hold: Successful confirmation, expired hold, wrong user
- get_available_seats: Returns correct count
- get_seat_status: Returns correct status
"""

import asyncio
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from src.business.seat_manager import SeatManager, SeatHold, HoldConfirmation
from src.database.connection import DatabaseError


# =============================================================================
# Fixtures
# =============================================================================

@pytest_asyncio.fixture
def mock_connection():
    """Create a mock database connection with proper cursor setup."""
    conn = AsyncMock()
    cursor = AsyncMock()
    
    conn.cursor.return_value = cursor
    conn.commit = AsyncMock()
    conn.rollback = AsyncMock()
    
    return conn, cursor


@pytest_asyncio.fixture
def seat_manager(mock_connection):
    """Create a SeatManager with mocked database connection."""
    manager = SeatManager()
    # Replace the pool with a mock that yields our test connection
    mock_pool = MagicMock()
    
    # For get_connection() - used by read-only methods
    mock_get_conn_cm = MagicMock()
    mock_get_conn_cm.__aenter__ = AsyncMock(return_value=mock_connection[0])
    mock_get_conn_cm.__aexit__ = AsyncMock(return_value=None)
    mock_pool.get_connection.return_value = mock_get_conn_cm
    
    # For get_transaction() - used by write methods
    mock_transaction_cm = MagicMock()
    mock_transaction_cm.__aenter__ = AsyncMock(return_value=mock_connection[0])
    mock_transaction_cm.__aexit__ = AsyncMock(return_value=None)
    mock_pool.get_transaction.return_value = mock_transaction_cm
    
    manager._pool = mock_pool
    
    return manager, mock_connection[0], mock_connection[1]


# =============================================================================
# Tests for hold_available_seat
# =============================================================================

class TestHoldAvailableSeat:
    """Tests for the hold_available_seat method."""
    
    @pytest.mark.asyncio
    async def test_hold_available_seat_success(self, seat_manager):
        """Test successfully holding an available seat."""
        manager, conn, cursor = seat_manager
        
        # Set up the main cursor's fetchone to return:
        # 1. Available seat found
        # 2. No existing holds for user  
        # 3. Available count after holding
        fetchone_values = [
            (1, 1, 'available', None, None),  # Available seat found (step 1)
            (0,),                              # No existing holds for user (step 2)
            (499,),                            # Available count after holding (step 3)
        ]
        cursor.fetchone.side_effect = fetchone_values
        
        # Set up cursor.execute to return the same cursor for cursor.execute calls
        cursor.execute = AsyncMock(return_value=cursor)
        
        # Set up conn.execute to return cursors with proper fetchone
        # For user count query: returns a cursor with fetchone = (0,)
        user_count_cursor = AsyncMock()
        user_count_cursor.fetchone.return_value = (0,)
        
        # For available count query after holding: returns a cursor with fetchone = (499,)
        available_count_cursor = AsyncMock()
        available_count_cursor.fetchone.return_value = (499,)
        
        # Create a counter to track conn.execute calls
        execute_call_count = [0]
        
        def conn_execute_side_effect(query, *params):
            execute_call_count[0] += 1
            if 'user_id' in query:
                return user_count_cursor
            else:
                return available_count_cursor
        
        conn.execute = AsyncMock(side_effect=conn_execute_side_effect)
        
        result = await manager.hold_available_seat("user_123")
        
        assert result.success is True
        assert result.hold is not None
        assert isinstance(result.hold, SeatHold)
        assert result.hold.seat_id == 1
        assert result.hold.seat_number == 1
        assert result.hold.user_id == "user_123"
        assert result.available_seats_count == 499
        assert result.error is None
    
    @pytest.mark.asyncio
    async def test_hold_available_seat_no_seats(self, seat_manager):
        """Test holding a seat when no seats are available."""
        manager, conn, cursor = seat_manager
        
        # First fetchone returns None (no available seats)
        cursor.fetchone.return_value = None
        
        # Set up cursor.execute
        cursor.execute = AsyncMock(return_value=cursor)
        
        # Set up conn.execute for available count query
        count_cursor = AsyncMock()
        count_cursor.fetchone.return_value = (0,)  # Available count is 0
        
        conn.execute = AsyncMock(return_value=count_cursor)
        
        result = await manager.hold_available_seat("user_123")
        
        assert result.success is False
        assert result.hold is None
        assert result.error == "No seats available"
        assert result.available_seats_count == 0
    
    @pytest.mark.asyncio
    async def test_hold_available_seat_user_already_has_hold(self, seat_manager):
        """Test that a user cannot hold a seat if they already have an active hold."""
        manager, conn, cursor = seat_manager
        
        # Set up fetchone - seat exists, but user already has 1 hold
        # 1. Available seat found
        # 2. User already has 1 active hold
        fetchone_values = [
            (1, 1, 'available', None, None),  # Available seat found (step 1)
            (1,),                              # User already has 1 active hold (step 2)
        ]
        cursor.fetchone.side_effect = fetchone_values
        
        # Set up cursor.execute to return the same cursor
        cursor.execute = AsyncMock(return_value=cursor)
        
        # Set up conn.execute
        user_count_cursor = AsyncMock()
        user_count_cursor.fetchone.return_value = (1,)
        
        conn.execute = AsyncMock(return_value=user_count_cursor)
        
        result = await manager.hold_available_seat("user_123")
        
        assert result.success is False
        assert result.hold is None
        assert result.error == "User already has an active seat hold or confirmation"
    
    @pytest.mark.asyncio
    async def test_hold_available_seat_database_error(self, seat_manager):
        """Test handling of database errors during hold operation."""
        manager, conn, cursor = seat_manager
        
        cursor.execute.side_effect = Exception("Database connection lost")
        
        with pytest.raises(DatabaseError):
            await manager.hold_available_seat("user_123")


# =============================================================================
# Tests for confirm_hold
# =============================================================================

class TestConfirmHold:
    """Tests for the confirm_hold method."""
    
    @pytest.mark.asyncio
    async def test_confirm_hold_success(self, seat_manager):
        """Test successfully confirming a held seat."""
        manager, conn, cursor = seat_manager
        
        hold_id = "hold_1_1234567890"
        user_id = "user_123"
        
        # Set up fetchone - found seat with future expiry, then available count
        fetchone_values = [
            (1, 1, 'held', user_id, "2099-12-31T23:59:59"),  # Found held seat
            (499,),  # Available count after confirmation
        ]
        cursor.fetchone.side_effect = fetchone_values
        
        # Set up execute to return the same cursor
        cursor.execute = AsyncMock(return_value=cursor)
        
        result = await manager.confirm_hold(hold_id, user_id)
        
        assert result.success is True
        assert result.hold is not None
        assert isinstance(result.hold, SeatHold)
        assert result.hold.seat_id == 1
        assert result.hold.seat_number == 1
        assert result.error is None
    
    @pytest.mark.asyncio
    async def test_confirm_hold_expired(self, seat_manager):
        """Test confirming an expired hold."""
        manager, conn, cursor = seat_manager
        
        hold_id = "hold_1_1234567890"
        user_id = "user_123"
        
        past_time = "2020-01-01T00:00:00"
        
        # Set up fetchone - found expired seat, then available count
        # 1. Found expired seat
        # 2. Available count after expiration
        fetchone_values = [
            (1, 1, 'held', user_id, past_time),  # Found expired seat (step 1)
            (500,),                              # Available count after expiration (step 2)
        ]
        cursor.fetchone.side_effect = fetchone_values
        
        # Set up cursor.execute to return the same cursor
        cursor.execute = AsyncMock(return_value=cursor)
        
        # Set up conn.execute for available count
        available_count_cursor = AsyncMock()
        available_count_cursor.fetchone.return_value = (500,)
        
        conn.execute = AsyncMock(return_value=available_count_cursor)
        
        result = await manager.confirm_hold(hold_id, user_id)
        
        assert result.success is False
        assert result.hold is None
        assert "expired" in result.error.lower()
        assert result.available_seats_count == 500
    
    @pytest.mark.asyncio
    async def test_confirm_hold_wrong_user(self, seat_manager):
        """Test confirming a hold that belongs to a different user."""
        manager, conn, cursor = seat_manager
        
        hold_id = "hold_1_1234567890"
        requesting_user = "user_456"
        
        # When user_id doesn't match, fetchone returns None
        cursor.fetchone.return_value = None
        
        # Set up execute to return the same cursor
        cursor.execute = AsyncMock(return_value=cursor)
        
        result = await manager.confirm_hold(hold_id, requesting_user)
        
        assert result.success is False
        assert result.hold is None
        assert "Hold not found" in result.error
    
    @pytest.mark.asyncio
    async def test_confirm_hold_invalid_format(self, seat_manager):
        """Test confirming with invalid hold_id format."""
        manager, conn, cursor = seat_manager
        
        hold_id = "invalid_hold_id_format"
        user_id = "user_123"
        
        result = await manager.confirm_hold(hold_id, user_id)
        
        assert result.success is False
        assert result.hold is None
        assert result.error == "Invalid hold ID format"
    
    @pytest.mark.asyncio
    async def test_confirm_hold_not_held_status(self, seat_manager):
        """Test confirming a seat that is not in held status."""
        manager, conn, cursor = seat_manager
        
        hold_id = "hold_1_1234567890"
        user_id = "user_123"
        
        # Seat is already confirmed
        cursor.fetchone.return_value = (1, 1, 'confirmed', user_id, None)
        
        # Set up execute to return the same cursor
        cursor.execute = AsyncMock(return_value=cursor)
        
        result = await manager.confirm_hold(hold_id, user_id)
        
        assert result.success is False
        assert result.hold is None
        assert "not currently held" in result.error


# =============================================================================
# Tests for get_available_seats
# =============================================================================

class TestGetAvailableSeats:
    """Tests for the get_available_seats method."""
    
    @pytest.mark.asyncio
    async def test_get_available_seats_empty(self, seat_manager):
        """Test getting available seats when none are available."""
        manager, conn, cursor = seat_manager
        
        # Set up conn.execute to return a cursor with fetchall returning empty list
        result_cursor = AsyncMock()
        result_cursor.fetchall.return_value = []
        conn.execute = AsyncMock(return_value=result_cursor)
        
        result = await manager.get_available_seats()
        
        assert result == []
        assert len(result) == 0
    
    @pytest.mark.asyncio
    async def test_get_available_seats_multiple(self, seat_manager):
        """Test getting multiple available seats."""
        manager, conn, cursor = seat_manager
        
        seats_data = [
            (1, 1, 'available', None, None, None, '2024-01-01T00:00:00'),
            (2, 2, 'available', None, None, None, '2024-01-01T00:00:00'),
            (3, 3, 'available', None, None, None, '2024-01-01T00:00:00'),
        ]
        
        # Set up conn.execute to return a cursor with fetchall returning the seats data
        result_cursor = AsyncMock()
        result_cursor.fetchall.return_value = seats_data
        conn.execute = AsyncMock(return_value=result_cursor)
        
        result = await manager.get_available_seats()
        
        assert len(result) == 3
        assert result[0]['seat_number'] == 1
        assert result[1]['seat_number'] == 2
        assert result[2]['seat_number'] == 3
        assert all(seat['status'] == 'available' for seat in result)


# =============================================================================
# Tests for get_seat_status
# =============================================================================

class TestGetSeatStatus:
    """Tests for the get_seat_status method."""
    
    @pytest.mark.asyncio
    async def test_get_seat_status_found(self, seat_manager):
        """Test getting status of an existing seat."""
        manager, conn, cursor = seat_manager
        
        seat_number = 10
        seat_data = (1, seat_number, 'held', 'user_123', 
                     '2024-12-31T23:59:59', None, '2024-01-01T00:00:00')
        
        # Set up conn.execute to return a cursor with fetchone returning the seat data
        result_cursor = AsyncMock()
        result_cursor.fetchone.return_value = seat_data
        conn.execute = AsyncMock(return_value=result_cursor)
        
        result = await manager.get_seat_status(seat_number)
        
        assert result is not None
        assert result['seat_number'] == seat_number
        assert result['status'] == 'held'
        assert result['user_id'] == 'user_123'
    
    @pytest.mark.asyncio
    async def test_get_seat_status_not_found(self, seat_manager):
        """Test getting status of a non-existent seat."""
        manager, conn, cursor = seat_manager
        
        # Set up conn.execute to return a cursor with fetchone returning None
        result_cursor = AsyncMock()
        result_cursor.fetchone.return_value = None
        conn.execute = AsyncMock(return_value=result_cursor)
        
        result = await manager.get_seat_status(999)
        
        assert result is None


# =============================================================================
# Integration Tests with Real Database
# =============================================================================

class TestSeatManagerIntegration:
    """Integration tests using a real temporary database."""
    
    @pytest_asyncio.fixture
    async def temp_database_manager(self):
        """Create a SeatManager with a real temporary database."""
        import os
        from src.database.connection import init_pool, close_pool, get_pool
        from src.database.migrations import create_tables, seed_seats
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
            # Also clean up WAL files
            for ext in [".db-wal", ".db-shm"]:
                wal_path = db_path + ext
                if os.path.exists(wal_path):
                    os.unlink(wal_path)
    
    @pytest.mark.asyncio
    async def test_hold_and_confirm_workflow(self, temp_database_manager):
        """Test complete hold and confirm workflow."""
        manager, db_path = temp_database_manager
        
        # Hold a seat
        result = await manager.hold_available_seat("test_user")
        
        assert result.success is True
        assert result.hold is not None
        assert result.hold.user_id == "test_user"
        assert result.available_seats_count == 499
        
        # Verify seat is held
        seat_status = await manager.get_seat_status(result.hold.seat_number)
        assert seat_status['status'] == 'held'
        assert seat_status['user_id'] == 'test_user'
        
        # Confirm the hold
        confirm_result = await manager.confirm_hold(result.hold.hold_id, "test_user")
        
        assert confirm_result.success is True
        assert confirm_result.hold is not None
        
        # Verify seat is now confirmed
        seat_status = await manager.get_seat_status(result.hold.seat_number)
        assert seat_status['status'] == 'confirmed'
        assert seat_status['user_id'] == 'test_user'
        
        # Verify available count remains at 499 (confirmed seats are not in available pool)
        available = await manager.get_available_seats()
        assert len(available) == 499
    
    @pytest.mark.asyncio
    async def test_one_seat_per_user(self, temp_database_manager):
        """Test that users cannot hold more than one seat."""
        manager, db_path = temp_database_manager
        
        user_id = "single_seat_user"
        
        # First hold should succeed
        result1 = await manager.hold_available_seat(user_id)
        assert result1.success is True
        
        # Second hold should fail
        result2 = await manager.hold_available_seat(user_id)
        assert result2.success is False
        assert "already has an active" in result2.error.lower()
    
    @pytest.mark.asyncio
    async def test_no_double_bookings(self, temp_database_manager):
        """Test that the same seat cannot be held by multiple users."""
        manager, db_path = temp_database_manager
        
        # User 1 holds a seat
        result1 = await manager.hold_available_seat("user_a")
        assert result1.success is True
        seat_num = result1.hold.seat_number
        
        # User 2 tries to hold - should get a different seat
        result2 = await manager.hold_available_seat("user_b")
        assert result2.success is True
        
        # The seats should be different
        assert result2.hold.seat_number != seat_num
        
        # Verify both seats are held
        seat1_status = await manager.get_seat_status(seat_num)
        seat2_status = await manager.get_seat_status(result2.hold.seat_number)
        
        assert seat1_status['status'] == 'held'
        assert seat1_status['user_id'] == 'user_a'
        assert seat2_status['status'] == 'held'
        assert seat2_status['user_id'] == 'user_b'