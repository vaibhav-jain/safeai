"""
SeatManager class for the Event Seating Reservation System.

This module provides the core business logic for managing seats,
including queries for available seats, seat status, hold operations,
and seat confirmations with 5-minute expiry.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional

from src.database.connection import DatabaseError, get_pool

logger = logging.getLogger(__name__)


@dataclass
class SeatHold:
    """Represents a held seat with expiry information."""

    seat_id: int
    seat_number: int
    user_id: str
    hold_expires_at: datetime
    hold_id: str

    def is_expired(self) -> bool:
        """Check if the hold has expired."""
        # Use UTC for comparison to match storage format
        return datetime.utcnow() > self.hold_expires_at


@dataclass
class HoldConfirmation:
    """Response for seat hold operations."""

    success: bool
    hold: Optional[SeatHold] = None
    error: Optional[str] = None
    available_seats_count: Optional[int] = None


class SeatManager:
    """
    Core business logic class for seat management.

    Provides async methods for querying seat availability, status, and
    user-specific seat information. Uses connection pooling for efficient
    database access.
    """

    def __init__(self, pool=None):
        """
        Initialize the SeatManager.

        Args:
            pool: Optional connection pool. If not provided, uses the global pool.
        """
        self._pool = pool

    async def hold_available_seat(
        self, user_id: str, hold_minutes: int = 5
    ) -> HoldConfirmation:
        """
        Hold an available seat for a user using database transaction locking.

        This method:
        1. Begins a transaction with BEGIN IMMEDIATE (exclusive write lock)
        2. Finds an available seat and locks it with SELECT FOR UPDATE pattern
        3. Updates the seat status to 'held'
        4. Commits the transaction, releasing the lock
        5. Returns a hold confirmation with seat details

        Database Locking:
        - Uses BEGIN IMMEDIATE to acquire exclusive write lock on database
        - This ensures only one transaction can modify seats at a time
        - Prevents race conditions from concurrent requests

        Args:
            user_id: The ID of the user requesting the seat hold
            hold_minutes: Time in minutes before the hold expires (default 5).
                         Use a smaller value for testing.

        Returns:
            HoldConfirmation: Object containing success status and either
                             the hold details or an error message.

        Raises:
            DatabaseError: If a database operation fails
        """
        logger.info(
            f"Attempting to hold seat for user: {user_id} for {hold_minutes} minutes"
        )

        try:
            # Use get_transaction for automatic BEGIN/COMMIT/ROLLBACK
            async with self.pool.get_transaction() as conn:
                cursor = await conn.cursor()

                # Step 1: Find an available seat using SELECT FOR UPDATE pattern
                # In SQLite, SELECT without isolation level will be part of the transaction
                await cursor.execute("""
                    SELECT id, seat_number, status, user_id, hold_expires_at
                    FROM seats
                    WHERE status = 'available'
                    ORDER BY seat_number
                    LIMIT 1
                    """)
                seat = await cursor.fetchone()

                if seat is None:
                    # No available seats
                    logger.warning(f"No available seats for user: {user_id}")
                    count_cursor = await conn.execute(
                        "SELECT COUNT(*) FROM seats WHERE status = 'available'"
                    )
                    available_count = (await count_cursor.fetchone())[0]
                    return HoldConfirmation(
                        success=False,
                        error="No seats available",
                        available_seats_count=available_count,
                    )

                (
                    seat_id,
                    seat_number,
                    current_status,
                    current_user_id,
                    current_hold_expires,
                ) = seat

                # Additional validation checks
                if current_status == "held":
                    logger.warning(
                        f"Seat {seat_number} was already held by {current_user_id}"
                    )
                    return HoldConfirmation(
                        success=False,
                        error=f"Seat {seat_number} is already held by another user",
                        available_seats_count=None,
                    )

                # Check if user already has an active hold
                count_cursor = await conn.execute(
                    """
                    SELECT COUNT(*) FROM seats
                    WHERE user_id = ? AND status IN ('held', 'confirmed')
                    """,
                    (user_id,),
                )
                count = (await count_cursor.fetchone())[0]
                if count > 0:
                    logger.warning(
                        f"User {user_id} already has an active hold or confirmation"
                    )
                    return HoldConfirmation(
                        success=False,
                        error="User already has an active seat hold or confirmation",
                        available_seats_count=None,
                    )

                # Step 2: Update seat to 'held' status
                hold_expires_at = datetime.utcnow() + timedelta(minutes=hold_minutes)

                await cursor.execute(
                    """
                    UPDATE seats
                    SET status = 'held',
                        user_id = ?,
                        hold_expires_at = ?
                    WHERE id = ?
                    """,
                    (user_id, hold_expires_at.isoformat(), seat_id),
                )

                # Transaction will be committed automatically by get_transaction context manager

                # Get updated available seats count
                count_cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'available'"
                )
                available_count = (await count_cursor.fetchone())[0]

                # Generate a simple hold_id (seat_id + timestamp hash)
                hold_id = f"hold_{seat_id}_{int(hold_expires_at.timestamp())}"

                hold = SeatHold(
                    seat_id=seat_id,
                    seat_number=seat_number,
                    user_id=user_id,
                    hold_expires_at=hold_expires_at,
                    hold_id=hold_id,
                )

                logger.info(
                    f"Successfully held seat {seat_number} for user {user_id}, "
                    f"expires at {hold_expires_at}"
                )

                return HoldConfirmation(
                    success=True, hold=hold, available_seats_count=available_count
                )

        except Exception as e:
            logger.error(f"Error holding available seat: {e}")
            raise DatabaseError(f"Failed to hold seat: {e}") from e

    async def confirm_hold(self, hold_id: str, user_id: str) -> HoldConfirmation:
        """
        Confirm a previously held seat.

        This method converts a held seat to a confirmed reservation.
        The hold must not be expired.

        Args:
            hold_id: The ID of the hold to confirm
            user_id: The user confirming the hold

        Returns:
            HoldConfirmation: Object containing success status and confirmation details
        """
        logger.info(f"Attempting to confirm hold {hold_id} for user {user_id}")

        try:
            # Use get_transaction for automatic BEGIN/COMMIT/ROLLBACK
            async with self.pool.get_transaction() as conn:
                cursor = await conn.cursor()

                # Parse seat_id from hold_id
                try:
                    seat_id = int(hold_id.split("_")[1])
                except (IndexError, ValueError) as e:
                    logger.warning(f"Invalid hold_id format: {hold_id}")
                    return HoldConfirmation(
                        success=False,
                        error="Invalid hold ID format",
                        available_seats_count=None,
                    )

                # Verify the hold exists and belongs to the user
                await cursor.execute(
                    """
                    SELECT id, seat_number, status, user_id, hold_expires_at
                    FROM seats
                    WHERE id = ? AND user_id = ?
                    """,
                    (seat_id, user_id),
                )
                seat = await cursor.fetchone()

                if seat is None:
                    logger.warning(
                        f"Hold not found or does not belong to user {user_id}: {hold_id}"
                    )
                    return HoldConfirmation(
                        success=False,
                        error="Hold not found or does not belong to user",
                        available_seats_count=None,
                    )

                (
                    seat_id_db,
                    seat_number,
                    current_status,
                    current_user_id,
                    hold_expires_str,
                ) = seat

                # Check if seat is actually held
                if current_status != "held":
                    logger.warning(
                        f"Seat {seat_number} is not in held status (current: {current_status})"
                    )
                    return HoldConfirmation(
                        success=False,
                        error=f"Seat {seat_number} is not currently held",
                        available_seats_count=None,
                    )

                # Check if hold has expired
                hold_expires_at = datetime.fromisoformat(hold_expires_str)
                # Use UTC for comparison to match storage format
                if datetime.utcnow() > hold_expires_at:
                    logger.warning(f"Hold for seat {seat_number} has expired")

                    # Automatically release expired hold
                    await cursor.execute(
                        """
                        UPDATE seats
                        SET status = 'available',
                            user_id = NULL,
                            hold_expires_at = NULL
                        WHERE id = ?
                        """,
                        (seat_id,),
                    )
                    # Transaction will be committed automatically

                    # Get updated available seats count
                    count_cursor = await conn.execute(
                        "SELECT COUNT(*) FROM seats WHERE status = 'available'"
                    )
                    available_count = (await count_cursor.fetchone())[0]

                    return HoldConfirmation(
                        success=False,
                        error=f"Hold for seat {seat_number} has expired",
                        available_seats_count=available_count,
                    )

                # Confirm the hold (convert to confirmed status)
                # Clear hold_expires_at since the seat is now permanently confirmed
                await cursor.execute(
                    """
                    UPDATE seats
                    SET status = 'confirmed',
                        confirmed_at = CURRENT_TIMESTAMP,
                        hold_expires_at = NULL
                    WHERE id = ?
                    """,
                    (seat_id,),
                )

                await conn.commit()

                # Get updated available seats count
                count_cursor = await conn.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'available'"
                )
                available_count = (await count_cursor.fetchone())[0]

                logger.info(
                    f"Successfully confirmed seat {seat_number} for user {user_id}"
                )

                # Return updated hold info
                hold = SeatHold(
                    seat_id=seat_id_db,
                    seat_number=seat_number,
                    user_id=current_user_id,
                    hold_expires_at=hold_expires_at,
                    hold_id=hold_id,
                )

                return HoldConfirmation(
                    success=True, hold=hold, available_seats_count=available_count
                )

        except Exception as e:
            logger.error(f"Error confirming hold {hold_id}: {e}")
            raise DatabaseError(f"Failed to confirm hold: {e}") from e

    @property
    def pool(self):
        """Get the connection pool (lazy initialization)."""
        if self._pool is None:
            self._pool = _get_global_pool_sync()
        return self._pool

    async def get_available_seats(self) -> List[dict]:
        """
        Return list of available seats.

        Returns:
            List of seat dictionaries with id, seat_number, status, and other fields.
            Only returns seats with status='available'.
        """
        async with self.pool.get_connection() as conn:
            cursor = await conn.execute("""
                SELECT id, seat_number, status, user_id, hold_expires_at, 
                       confirmed_at, created_at
                FROM seats
                WHERE status = 'available'
                ORDER BY seat_number
                """)
            rows = await cursor.fetchall()

            return [
                {
                    "id": row[0],
                    "seat_number": row[1],
                    "status": row[2],
                    "user_id": row[3],
                    "hold_expires_at": row[4],
                    "confirmed_at": row[5],
                    "created_at": row[6],
                }
                for row in rows
            ]

    async def get_seat_status(self, seat_number: int) -> Optional[dict]:
        """
        Return status of a specific seat.

        Args:
            seat_number: The seat number to look up.

        Returns:
            Seat dictionary with full details, or None if seat doesn't exist.
        """
        async with self.pool.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT id, seat_number, status, user_id, hold_expires_at, 
                       confirmed_at, created_at
                FROM seats
                WHERE seat_number = ?
                """,
                (seat_number,),
            )
            row = await cursor.fetchone()

            if row is None:
                return None

            return {
                "id": row[0],
                "seat_number": row[1],
                "status": row[2],
                "user_id": row[3],
                "hold_expires_at": row[4],
                "confirmed_at": row[5],
                "created_at": row[6],
            }

    async def get_seats_by_user(self, user_id: str) -> List[dict]:
        """
        Return seats held or confirmed by a user.

        Args:
            user_id: The user ID to look up.

        Returns:
            List of seat dictionaries for seats assigned to this user.
            Only includes seats with status='held' or 'confirmed'.
        """
        async with self.pool.get_connection() as conn:
            cursor = await conn.execute(
                """
                SELECT id, seat_number, status, user_id, hold_expires_at, 
                       confirmed_at, created_at
                FROM seats
                WHERE user_id = ? AND status IN ('held', 'confirmed')
                ORDER BY seat_number
                """,
                (user_id,),
            )
            rows = await cursor.fetchall()

            return [
                {
                    "id": row[0],
                    "seat_number": row[1],
                    "status": row[2],
                    "user_id": row[3],
                    "hold_expires_at": row[4],
                    "confirmed_at": row[5],
                    "created_at": row[6],
                }
                for row in rows
            ]


def _get_global_pool_sync():
    """
    Synchronous wrapper to get the global pool.

    Returns:
        The global ConnectionPool instance.

    Raises:
        DatabaseError: If the pool is not initialized.
    """
    try:
        import asyncio

        return asyncio.new_event_loop().run_until_complete(get_pool())
    except RuntimeError:
        # No event loop, create a new one
        return asyncio.run(get_pool())
