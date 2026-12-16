"""ExpiryService for periodic hold cleanup.

This module provides the ExpiryService class that handles cleanup of expired
seat holds. Held seats that are not confirmed within the configured expiry
time are released back to the available pool.
"""

import logging
from datetime import datetime, timedelta
from typing import Optional

from src.database.connection import get_connection

logger = logging.getLogger(__name__)


class ExpiryService:
    """
    Service for managing seat hold expiry and cleanup.

    Handles periodic cleanup of expired seat holds, releasing them
    back to the available pool. The expiry duration is configurable
    for testing purposes (default 5 minutes).
    """

    def __init__(self, expiry_minutes: int = 5, database: Optional[str] = None):
        """
        Initialize the ExpiryService.

        Args:
            expiry_minutes: Time in minutes before a hold expires (default 5).
            database: Optional database path. If provided, uses this database
                     instead of the global connection pool.
        """
        self._expiry_minutes = expiry_minutes
        self._database = database

    def set_expiry_duration(self, minutes: int) -> None:
        """
        Set the hold expiry duration.

        Args:
            minutes: Time in minutes before a hold expires.
        """
        self._expiry_minutes = minutes
        logger.info(f"Expiry duration set to {minutes} minutes")

    def get_expiry_duration(self) -> int:
        """
        Get the current hold expiry duration.

        Returns:
            The expiry duration in minutes.
        """
        return self._expiry_minutes

    async def cleanup_expired_holds(self) -> int:
        """
        Find and release expired seat holds.

        Identifies seats that are currently held but have exceeded
        the expiry time, and releases them back to the available pool.

        Returns:
            The number of seats that were cleaned up (released).
        """
        # Use UTC to match the database storage format
        current_time = datetime.utcnow().isoformat()

        sql = """
            UPDATE seats
            SET status = 'available',
                user_id = NULL,
                hold_expires_at = NULL
            WHERE status = 'held'
            AND hold_expires_at <= ?
        """

        try:
            if self._database:
                # Use the provided database path
                import aiosqlite

                async with aiosqlite.connect(self._database) as conn:
                    cursor = await conn.execute(sql, (current_time,))
                    await conn.commit()

                    rows_affected = cursor.rowcount
                    if rows_affected > 0:
                        logger.info(f"Cleaned up {rows_affected} expired hold(s)")

                    return rows_affected
            else:
                # Use the global connection pool
                async with get_connection() as conn:
                    cursor = await conn.execute(sql, (current_time,))
                    await conn.commit()

                    rows_affected = cursor.rowcount
                    if rows_affected > 0:
                        logger.info(f"Cleaned up {rows_affected} expired hold(s)")

                    return rows_affected

        except Exception as e:
            logger.error(f"Error cleaning up expired holds: {e}")
            raise

    async def cleanup_expired_holds_with_notifications(self) -> list[dict]:
        """
        Find and release expired seat holds, generating notifications.

        Identifies seats that are currently held but have exceeded
        the expiry time, releases them back to the available pool,
        and generates notification objects for affected users.

        Notification format:
            {"user_id": "user123", "seat_number": 42, "expired_at": "2024-01-01 12:00:00"}

        Returns:
            List of notification dictionaries for expired holds.
        """
        # Use UTC to match the database storage format
        current_time = datetime.utcnow().isoformat()

        # First, get all seats that will expire (need user_id and seat_number)
        select_sql = """
            SELECT user_id, seat_number, hold_expires_at
            FROM seats
            WHERE status = 'held'
            AND hold_expires_at <= ?
        """

        update_sql = """
            UPDATE seats
            SET status = 'available',
                user_id = NULL,
                hold_expires_at = NULL
            WHERE status = 'held'
            AND hold_expires_at <= ?
        """

        try:
            if self._database:
                # Use the provided database path
                import aiosqlite

                async with aiosqlite.connect(self._database) as conn:
                    # Get expired seats before cleanup
                    cursor = await conn.execute(select_sql, (current_time,))
                    expired_rows = await cursor.fetchall()

                    # Clean up expired holds
                    cursor = await conn.execute(update_sql, (current_time,))
                    await conn.commit()

                    # Generate notifications for expired seats
                    notifications = []
                    for row in expired_rows:
                        user_id, seat_number, expired_at = row
                        notifications.append(
                            {
                                "user_id": user_id,
                                "seat_number": seat_number,
                                "expired_at": expired_at,
                            }
                        )

                    if notifications:
                        logger.info(
                            f"Generated {len(notifications)} notification(s) for expired holds"
                        )

                    return notifications
            else:
                # Use the global connection pool
                async with get_connection() as conn:
                    # Get expired seats before cleanup
                    cursor = await conn.execute(select_sql, (current_time,))
                    expired_rows = await cursor.fetchall()

                    # Clean up expired holds
                    cursor = await conn.execute(update_sql, (current_time,))
                    await conn.commit()

                    # Generate notifications for expired seats
                    notifications = []
                    for row in expired_rows:
                        user_id, seat_number, expired_at = row
                        notifications.append(
                            {
                                "user_id": user_id,
                                "seat_number": seat_number,
                                "expired_at": expired_at,
                            }
                        )

                    if notifications:
                        logger.info(
                            f"Generated {len(notifications)} notification(s) for expired holds"
                        )

                    return notifications

        except Exception as e:
            logger.error(f"Error cleaning up expired holds: {e}")
            raise
