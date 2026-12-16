#!/usr/bin/env python3
"""
Command-line demo interface for Event Seating Reservation System.

This module provides a CLI for demonstrating the seat reservation system
with commands for holding seats, confirming holds, checking availability,
and viewing system statistics.

Usage:
    python -m src.cli.demo <command> [arguments]

Commands:
    hold <user_id>       - Hold a seat for a user
    confirm <hold_id> <user_id> - Confirm a held seat
    available            - List available seats
    stats                - Show system statistics
    reset                - Reset all seats to available
"""

import argparse
import asyncio
import sys
from typing import Optional

import os

from src.business.seat_manager import SeatManager
from src.database.connection import close_pool, get_pool, init_pool
from src.services.expiry_service import ExpiryService


def print_error(message: str) -> None:
    """Print an error message to stderr."""
    print(f"Error: {message}", file=sys.stderr)


def print_success(message: str) -> None:
    """Print a success message."""
    print(f"✓ {message}")


def print_info(message: str) -> None:
    """Print an informational message."""
    print(f"ℹ {message}")


async def initialize_system() -> tuple[SeatManager, ExpiryService]:
    """
    Initialize the database connection pool and service components.

    Returns:
        Tuple of (SeatManager, ExpiryService)
    """
    # Get database path from environment or use default
    db_path = os.environ.get("DATABASE_PATH", "data/data.db")

    # Initialize database connection pool
    await init_pool(database=db_path, pool_size=5, timeout=30.0)

    # Initialize business logic components
    seat_manager = SeatManager()
    expiry_service = ExpiryService(expiry_minutes=5)

    return seat_manager, expiry_service


async def cmd_hold(user_id: str) -> int:
    """
    Execute the 'hold' command - hold a seat for a user.

    Args:
        user_id: The ID of the user requesting the seat hold

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        import aiosqlite
        from datetime import datetime, timedelta

        # Get database path from environment or use default
        db_path = os.environ.get("DATABASE_PATH", "data/data.db")

        async with aiosqlite.connect(db_path) as db:
            async with db.execute("BEGIN IMMEDIATE") as cursor:
                pass

            # Find an available seat
            async with db.execute("""
                SELECT id, seat_number FROM seats
                WHERE status = 'available'
                ORDER BY seat_number
                LIMIT 1
                """) as cursor:
                seat = await cursor.fetchone()

            if seat is None:
                print_error("No seats available")
                return 1

            seat_id, seat_number = seat

            # Check if user already has an active hold
            async with db.execute(
                """
                SELECT COUNT(*) FROM seats
                WHERE user_id = ? AND status IN ('held', 'confirmed')
                """,
                (user_id,),
            ) as cursor:
                count = await cursor.fetchone()
                if count[0] > 0:
                    print_error("User already has an active seat hold or confirmation")
                    return 1

            # Update seat to 'held' status
            hold_expires_at = datetime.utcnow() + timedelta(minutes=5)
            await db.execute(
                """
                UPDATE seats
                SET status = 'held',
                    user_id = ?,
                    hold_expires_at = ?
                WHERE id = ?
                """,
                (user_id, hold_expires_at.isoformat(), seat_id),
            )
            await db.commit()

            # Generate hold ID
            hold_id = f"hold_{seat_id}_{int(hold_expires_at.timestamp())}"

            # Get available count
            async with db.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'available'"
            ) as cursor:
                available_count = await cursor.fetchone()

            print_success(f"Held seat #{seat_number} for user '{user_id}'")
            print(f"  Hold ID: {hold_id}")
            print(f"  Expires: {hold_expires_at}")
            print_info(f"Available seats remaining: {available_count[0]}")
            return 0

    except Exception as e:
        print_error(f"Failed to hold seat: {e}")
        return 1


async def cmd_confirm(hold_id: str, user_id: str) -> int:
    """
    Execute the 'confirm' command - confirm a held seat.

    Args:
        hold_id: The ID of the hold to confirm
        user_id: The ID of the user confirming the hold

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        import aiosqlite
        from datetime import datetime

        # Get database path from environment or use default
        db_path = os.environ.get("DATABASE_PATH", "data/data.db")

        async with aiosqlite.connect(db_path) as db:
            # Parse seat_id from hold_id
            try:
                seat_id = int(hold_id.split("_")[1])
            except (IndexError, ValueError) as e:
                print_error("Invalid hold ID format")
                return 1

            # Verify the hold exists and belongs to the user
            async with db.execute(
                """
                SELECT id, seat_number, status, user_id, hold_expires_at
                FROM seats
                WHERE id = ? AND user_id = ?
                """,
                (seat_id, user_id),
            ) as cursor:
                seat = await cursor.fetchone()

            if seat is None:
                print_error("Hold not found or does not belong to user")
                return 1

            (
                seat_id_db,
                seat_number,
                current_status,
                current_user_id,
                hold_expires_str,
            ) = seat

            # Check if seat is actually held
            if current_status != "held":
                print_error(f"Seat {seat_number} is not currently held")
                return 1

            # Check if hold has expired
            hold_expires_at = datetime.fromisoformat(hold_expires_str)
            if datetime.utcnow() > hold_expires_at:
                # Automatically release expired hold
                await db.execute(
                    """
                    UPDATE seats
                    SET status = 'available',
                        user_id = NULL,
                        hold_expires_at = NULL
                    WHERE id = ?
                    """,
                    (seat_id,),
                )
                await db.commit()

                async with db.execute(
                    "SELECT COUNT(*) FROM seats WHERE status = 'available'"
                ) as cursor:
                    available_count = await cursor.fetchone()

                print_error(f"Hold for seat {seat_number} has expired")
                return 1

            # Confirm the hold
            await db.execute(
                """
                UPDATE seats
                SET status = 'confirmed',
                    confirmed_at = CURRENT_TIMESTAMP,
                    hold_expires_at = NULL
                WHERE id = ?
                """,
                (seat_id,),
            )
            await db.commit()

            # Get available count
            async with db.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'available'"
            ) as cursor:
                available_count = await cursor.fetchone()

            print_success(f"Confirmed seat #{seat_number} for user '{user_id}'")
            print_info(f"Available seats remaining: {available_count[0]}")
            return 0

    except Exception as e:
        print_error(f"Failed to confirm hold: {e}")
        return 1


async def cmd_available() -> int:
    """
    Execute the 'available' command - list available seats.

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        import aiosqlite

        # Get database path from environment or use default
        db_path = os.environ.get("DATABASE_PATH", "data/data.db")

        async with aiosqlite.connect(db_path) as db:
            async with db.execute("""
                SELECT id, seat_number FROM seats
                WHERE status = 'available'
                ORDER BY seat_number
                """) as cursor:
                rows = await cursor.fetchall()

            if not rows:
                print_info("No seats available")
                return 0

            seats = [{"seat_number": row[1]} for row in rows]

            print_info(f"Found {len(seats)} available seats:")
            print()

            # Group seats by ranges for cleaner display
            ranges = []
            start = seats[0]["seat_number"]
            prev = seats[0]["seat_number"]

            for seat in seats[1:]:
                if seat["seat_number"] == prev + 1:
                    prev = seat["seat_number"]
                else:
                    if start == prev:
                        ranges.append(str(start))
                    else:
                        ranges.append(f"{start}-{prev}")
                    start = seat["seat_number"]
                    prev = seat["seat_number"]

            # Don't forget the last range
            if start == prev:
                ranges.append(str(start))
            else:
                ranges.append(f"{start}-{prev}")

            print(f"  {', '.join(ranges)}")
            print()
            print_info(f"Total available: {len(seats)}")
            return 0

    except Exception as e:
        print_error(f"Failed to list available seats: {e}")
        return 1


async def cmd_stats() -> int:
    """
    Execute the 'stats' command - show system statistics.

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        import aiosqlite

        # Get database path from environment or use default
        db_path = os.environ.get("DATABASE_PATH", "data/data.db")

        async with aiosqlite.connect(db_path) as db:
            # Get total seats
            async with db.execute("SELECT COUNT(*) FROM seats") as cursor:
                total_seats = (await cursor.fetchone())[0]

            # Get available count
            async with db.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'available'"
            ) as cursor:
                available = (await cursor.fetchone())[0]

            # Get held count
            async with db.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'held'"
            ) as cursor:
                held = (await cursor.fetchone())[0]

            # Get confirmed count
            async with db.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'confirmed'"
            ) as cursor:
                confirmed = (await cursor.fetchone())[0]

        expiry_minutes = 5

        print("╔════════════════════════════════════════════════════════════╗")
        print("║     Event Seating Reservation System - Statistics          ║")
        print("╠════════════════════════════════════════════════════════════╣")
        print(f"║  Total Seats:      {total_seats:<40} ║")
        print(f"║  Available:        {available:<40} ║")
        print(f"║  Held:             {held:<40} ║")
        print(f"║  Confirmed:        {confirmed:<40} ║")
        print("╠════════════════════════════════════════════════════════════╣")
        print(f"║  Hold Expiry:      {expiry_minutes:<40} ║")
        print("╚════════════════════════════════════════════════════════════╝")

        # Display as a simple bar chart
        if total_seats > 0:
            width = 40
            avail_pct = available / total_seats
            held_pct = held / total_seats
            confirmed_pct = confirmed / total_seats

            print()
            print("Status Distribution:")
            print(
                f"  Available   [{'#' * int(avail_pct * width)}{' ' * (width - int(avail_pct * width))}] {avail_pct:.1%}"
            )
            print(
                f"  Held        [{'#' * int(held_pct * width)}{' ' * (width - int(held_pct * width))}] {held_pct:.1%}"
            )
            print(
                f"  Confirmed   [{'#' * int(confirmed_pct * width)}{' ' * (width - int(confirmed_pct * width))}] {confirmed_pct:.1%}"
            )

        return 0

    except Exception as e:
        print_error(f"Failed to get statistics: {e}")
        return 1


async def cmd_reset() -> int:
    """
    Execute the 'reset' command - reset all seats to available.

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        # Get database path from environment or use default
        db_path = os.environ.get("DATABASE_PATH", "data/data.db")

        import aiosqlite

        async with aiosqlite.connect(db_path) as db:
            # Update all seats to available status
            cursor = await db.execute("""
                UPDATE seats
                SET status = 'available',
                    user_id = NULL,
                    hold_expires_at = NULL,
                    confirmed_at = NULL
                """)
            await db.commit()

            affected = cursor.rowcount

        print_success(f"Reset {affected} seats to available status")
        return 0

    except Exception as e:
        print_error(f"Failed to reset seats: {e}")
        return 1


def create_parser() -> argparse.ArgumentParser:
    """
    Create and configure the argument parser.

    Returns:
        Configured argparse.ArgumentParser instance
    """
    parser = argparse.ArgumentParser(
        prog="demo",
        description="Event Seating Reservation System - Demo CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s hold user123                    - Hold a seat for user123
  %(prog)s confirm hold_123_1234567890 user123  - Confirm a hold
  %(prog)s available                       - List available seats
  %(prog)s stats                           - Show system statistics
  %(prog)s reset                           - Reset all seats
        """,
    )

    subparsers = parser.add_subparsers(
        dest="command", title="commands", description="Available commands"
    )

    # Hold command
    hold_parser = subparsers.add_parser(
        "hold",
        help="Hold a seat for a user",
        description="Hold an available seat for the specified user",
    )
    hold_parser.add_argument(
        "user_id", type=str, help="The ID of the user requesting the seat hold"
    )

    # Confirm command
    confirm_parser = subparsers.add_parser(
        "confirm",
        help="Confirm a held seat",
        description="Confirm a previously held seat",
    )
    confirm_parser.add_argument(
        "hold_id", type=str, help="The ID of the hold to confirm"
    )
    confirm_parser.add_argument(
        "user_id", type=str, help="The ID of the user confirming the hold"
    )

    # Available command
    subparsers.add_parser(
        "available",
        help="List available seats",
        description="List all currently available seats",
    )

    # Stats command
    subparsers.add_parser(
        "stats",
        help="Show system statistics",
        description="Display system statistics and seat counts",
    )

    # Reset command
    subparsers.add_parser(
        "reset",
        help="Reset all seats",
        description="Reset all seats to available status",
    )

    return parser


def main() -> int:
    """
    Main entry point for the CLI.

    Returns:
        Exit code (0 for success, non-zero for error)
    """
    parser = create_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 1

    # Route to appropriate command handler
    commands = {
        "hold": lambda: cmd_hold(args.user_id),
        "confirm": lambda: cmd_confirm(args.hold_id, args.user_id),
        "available": cmd_available,
        "stats": cmd_stats,
        "reset": cmd_reset,
    }

    handler = commands.get(args.command)
    if handler:
        return asyncio.run(handler())
    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
