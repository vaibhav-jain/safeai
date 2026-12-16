"""
Property-based test for user limit invariant (one seat per user).

Validates: Requirements 1.2, 1.3, 2.2, 4.2

Invariant: For all users U, count(seats where user_id = U AND 
(status = 'held' OR status = 'confirmed')) ≤ 1

This test ensures that no user can hold more than one seat at a time,
which is the core requirement of the Event Seating Reservation System.
"""

import asyncio
import os
import tempfile
from typing import List, Tuple

import aiosqlite
import pytest
from hypothesis import Phase, given, settings, strategies as st

from src.business.seat_manager import SeatManager
from src.database.connection import (
    ConnectionPool,
    close_pool,
    init_pool,
)
from src.database.migrations import seed_seats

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

# Indexes for performance
INDEXES_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_status_seat_number ON seats(status, seat_number);",
    "CREATE INDEX IF NOT EXISTS idx_hold_expires ON seats(hold_expires_at);",
    "CREATE INDEX IF NOT EXISTS idx_user_id ON seats(user_id);",
]

# WAL mode for better concurrent reads
WAL_MODE_SQL = "PRAGMA journal_mode = WAL;"


# Strategy for generating random user IDs
USER_IDS = st.sampled_from([
    "user_1", "user_2", "user_3", "user_4", "user_5",
    "user_alpha", "user_beta", "user_gamma", "user_delta", "user_epsilon"
])

# Strategy for generating random operations
# Tuple: (operation_type, user_id)
# operation_type: 'hold' or 'confirm' (for existing holds)
OPERATION_STRATEGY = st.lists(
    st.tuples(
        st.sampled_from(['hold', 'hold', 'hold', 'confirm']),  # More holds than confirms
        USER_IDS
    ),
    min_size=10,
    max_size=50
)


async def setup_test_database(db_path: str, seat_count: int = 500) -> None:
    """Create tables, indexes, and seed seats."""
    async with aiosqlite.connect(db_path) as db:
        await db.execute(WAL_MODE_SQL)
        await db.execute(SEATS_TABLE_SQL)
        for index_sql in INDEXES_SQL:
            await db.execute(index_sql)
        await db.commit()
    
    await seed_seats(db_path, seat_count)


class TestUserLimitInvariant:
    """Tests for the user limit invariant: one seat per user."""
    
    def _create_temp_database(self):
        """Create a temporary database file for testing."""
        return tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    
    def _cleanup_database(self, db_path):
        """Clean up temporary database and WAL files."""
        if os.path.exists(db_path):
            os.unlink(db_path)
        # Also clean up WAL files
        for ext in [".db-wal", ".db-shm"]:
            wal_path = db_path + ext
            if os.path.exists(wal_path):
                os.unlink(wal_path)
    
    @pytest.mark.asyncio
    @pytest.mark.property_test
    @settings(
        suppress_health_check=[],
        max_examples=100,  # Run 100 iterations as specified in requirements
        phases=[Phase.generate]
    )
    @given(operations=OPERATION_STRATEGY)
    async def test_user_cannot_hold_multiple_seats(
        self, operations: List[Tuple[str, str]]
    ):
        """
        Property: A user cannot hold more than one seat at a time.
        
        For all sequences of operations, after each operation completes,
        verify that no user has more than one seat in 'held' or 'confirmed' status.
        
        This property test runs 100+ iterations automatically with hypothesis.
        
        Args:
            operations: List of (operation_type, user_id) tuples
        """
        temp_file = self._create_temp_database()
        temp_database = temp_file.name
        temp_file.close()
        
        try:
            pool = await init_pool(database=temp_database, pool_size=3, timeout=5.0)
            
            try:
                # Setup database with tables and seeds
                await setup_test_database(temp_database, seat_count=500)
                
                manager = SeatManager(pool=pool)
                
                for i, (op_type, user_id) in enumerate(operations):
                    if op_type == 'hold':
                        # Attempt to hold a seat
                        result = await manager.hold_available_seat(user_id)
                        
                        # Verify invariant: no user has more than 1 seat
                        async with pool.get_connection() as conn:
                            cursor = await conn.execute(
                                """
                                SELECT user_id, COUNT(*) as seat_count
                                FROM seats
                                WHERE status IN ('held', 'confirmed')
                                GROUP BY user_id
                                HAVING COUNT(*) > 1
                                """
                            )
                            violations = await cursor.fetchall()
                            
                            assert len(violations) == 0, (
                                f"User limit invariant violated at operation {i+1}/{len(operations)}: "
                                f"Found users with multiple seats: {violations}"
                            )
                    
                    elif op_type == 'confirm':
                        # First, need to find an active hold for this user
                        async with pool.get_connection() as conn:
                            cursor = await conn.execute(
                                """
                                SELECT id FROM seats
                                WHERE user_id = ? AND status = 'held'
                                ORDER BY id LIMIT 1
                                """,
                                (user_id,)
                            )
                            row = await cursor.fetchone()
                            
                            if row:
                                # Try to confirm an existing hold
                                hold_id = f"hold_{row[0]}_timestamp"
                                result = await manager.confirm_hold(hold_id, user_id)
                                
                                if result.success:
                                    # Verify user has at most 1 confirmed seat
                                    async with pool.get_connection() as conn2:
                                        cursor = await conn2.execute(
                                            """
                                            SELECT COUNT(*) FROM seats
                                            WHERE user_id = ? AND status = 'confirmed'
                                            """,
                                            (user_id,)
                                        )
                                        count = (await cursor.fetchone())[0]
                                        assert count <= 1, (
                                            f"User {user_id} has {count} confirmed seats"
                                        )
            
            finally:
                await close_pool()
        
        finally:
            self._cleanup_database(temp_database)
    
    @pytest.mark.asyncio
    @pytest.mark.property_test
    @settings(max_examples=20)
    @given(
        user1=USER_IDS,
        user2=USER_IDS,
        user3=USER_IDS
    )
    async def test_concurrent_users_cannot_exceed_limits(
        self, user1: str, user2: str, user3: str
    ):
        """
        Test concurrent users scenario - multiple users can hold seats,
        but each user is still limited to one seat.
        
        Args:
            user1: First user ID
            user2: Second user ID
            user3: Third user ID
        """
        temp_file = self._create_temp_database()
        temp_database = temp_file.name
        temp_file.close()
        
        try:
            pool = await init_pool(database=temp_database, pool_size=5, timeout=5.0)
            
            try:
                # Setup database with tables and seeds
                await setup_test_database(temp_database, seat_count=500)
                
                manager = SeatManager(pool=pool)
                
                # Simulate concurrent requests (sequential for deterministic testing)
                # Each user tries to hold a seat
                for user_id in [user1, user2, user3]:
                    result = await manager.hold_available_seat(user_id)
                    
                    if result.success:
                        # Verify this user has at most 1 seat
                        async with pool.get_connection() as conn:
                            cursor = await conn.execute(
                                """
                                SELECT COUNT(*) FROM seats
                                WHERE user_id = ? AND status IN ('held', 'confirmed')
                                """,
                                (user_id,)
                            )
                            count = (await cursor.fetchone())[0]
                            assert count <= 1, (
                                f"User {user_id} has {count} seats after holding"
                            )
                
                # Final verification: check all users combined
                async with pool.get_connection() as conn:
                    cursor = await conn.execute(
                        """
                        SELECT user_id, COUNT(*) as seat_count
                        FROM seats
                        WHERE status IN ('held', 'confirmed')
                        GROUP BY user_id
                        """
                    )
                    user_counts = await cursor.fetchall()
                    
                    for user_id, count in user_counts:
                        assert count <= 1, (
                            f"User {user_id} has {count} seats, violating user limit invariant"
                        )
            
            finally:
                await close_pool()
        
        finally:
            self._cleanup_database(temp_database)
    
    @pytest.mark.asyncio
    @pytest.mark.property_test
    @settings(max_examples=10)
    @given(user_id=USER_IDS)
    async def test_single_user_cannot_hold_multiple_seats_sequentially(
        self, user_id: str
    ):
        """
        Test that a single user cannot hold multiple seats even when
        attempting to hold seats multiple times.
        
        Args:
            user_id: User ID to test
        """
        temp_file = self._create_temp_database()
        temp_database = temp_file.name
        temp_file.close()
        
        try:
            pool = await init_pool(database=temp_database, pool_size=3, timeout=5.0)
            
            try:
                # Setup database with tables and seeds
                await setup_test_database(temp_database, seat_count=500)
                
                manager = SeatManager(pool=pool)
                
                # First hold should succeed
                first_result = await manager.hold_available_seat(user_id)
                assert first_result.success, "First hold should succeed"
                
                # Verify user has exactly 1 seat
                async with pool.get_connection() as conn:
                    cursor = await conn.execute(
                        """
                        SELECT COUNT(*) FROM seats
                        WHERE user_id = ? AND status IN ('held', 'confirmed')
                        """,
                        (user_id,)
                    )
                    count = (await cursor.fetchone())[0]
                    assert count == 1, f"User should have 1 seat, has {count}"
                
                # Second hold attempt should fail (user already has a hold)
                second_result = await manager.hold_available_seat(user_id)
                assert not second_result.success, (
                    f"Second hold should fail for user with existing hold: {second_result.error}"
                )
                
                # Third hold attempt should also fail
                third_result = await manager.hold_available_seat(user_id)
                assert not third_result.success, (
                    f"Third hold should also fail: {third_result.error}"
                )
                
                # Final verification: user still has exactly 1 seat
                async with pool.get_connection() as conn:
                    cursor = await conn.execute(
                        """
                        SELECT COUNT(*) FROM seats
                        WHERE user_id = ? AND status IN ('held', 'confirmed')
                        """,
                        (user_id,)
                    )
                    count = (await cursor.fetchone())[0]
                    assert count == 1, f"User should still have 1 seat after failed holds, has {count}"
            
            finally:
                await close_pool()
        
        finally:
            self._cleanup_database(temp_database)
    
    @pytest.mark.asyncio
    @pytest.mark.property_test
    @settings(
        suppress_health_check=[],
        max_examples=100,
        phases=[Phase.generate]
    )
    @given(operations=OPERATION_STRATEGY)
    async def test_user_limit_with_confirms(
        self, operations: List[Tuple[str, str]]
    ):
        """
        Test user limit invariant with a mix of holds and confirms.
        After confirming a hold, the user should still only have 1 seat.
        
        Args:
            operations: List of (operation_type, user_id) tuples
        """
        temp_file = self._create_temp_database()
        temp_database = temp_file.name
        temp_file.close()
        
        try:
            pool = await init_pool(database=temp_database, pool_size=3, timeout=5.0)
            
            try:
                # Setup database with tables and seeds
                await setup_test_database(temp_database, seat_count=500)
                
                manager = SeatManager(pool=pool)
                
                for i, (op_type, user_id) in enumerate(operations):
                    if op_type == 'hold':
                        result = await manager.hold_available_seat(user_id)
                        
                        if result.success:
                            # Verify user has at most 1 seat
                            async with pool.get_connection() as conn:
                                cursor = await conn.execute(
                                    """
                                    SELECT COUNT(*) FROM seats
                                    WHERE user_id = ? AND status IN ('held', 'confirmed')
                                    """,
                                    (user_id,)
                                )
                                count = (await cursor.fetchone())[0]
                                assert count <= 1, (
                                    f"User {user_id} has {count} seats after hold"
                                )
                    
                    elif op_type == 'confirm':
                        # Try to confirm an existing hold for this user
                        async with pool.get_connection() as conn:
                            cursor = await conn.execute(
                                """
                                SELECT id FROM seats
                                WHERE user_id = ? AND status = 'held'
                                ORDER BY id LIMIT 1
                                """,
                                (user_id,)
                            )
                            row = await cursor.fetchone()
                            
                            if row:
                                hold_id = f"hold_{row[0]}_timestamp"
                                result = await manager.confirm_hold(hold_id, user_id)
                                
                                if result.success:
                                    # Verify user has at most 1 confirmed seat
                                    async with pool.get_connection() as conn2:
                                        cursor = await conn2.execute(
                                            """
                                            SELECT COUNT(*) FROM seats
                                            WHERE user_id = ? AND status = 'confirmed'
                                            """,
                                            (user_id,)
                                        )
                                        count = (await cursor.fetchone())[0]
                                        assert count <= 1, (
                                            f"User {user_id} has {count} confirmed seats"
                                        )
                    
                    # Global invariant check: no user has more than 1 seat total
                    async with pool.get_connection() as conn:
                        cursor = await conn.execute(
                            """
                            SELECT user_id, COUNT(*) as seat_count
                            FROM seats
                            WHERE status IN ('held', 'confirmed')
                            GROUP BY user_id
                            HAVING COUNT(*) > 1
                            """
                        )
                        violations = await cursor.fetchall()
                        
                        assert len(violations) == 0, (
                            f"User limit invariant violated at operation {i+1}: "
                            f"Violations found: {violations}"
                        )
            
            finally:
                await close_pool()
        
        finally:
            self._cleanup_database(temp_database)


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
