"""
FastAPI application for Event Seating Reservation System.

This module provides the HTTP API endpoints for seat management operations
including holds, confirmations, availability queries, and statistics.

Endpoints:
    - POST /seats/hold - Request seat hold
    - POST /seats/confirm - Confirm held seat
    - GET /seats/available - List available seats
    - GET /seats/stats - System statistics
"""

import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI

from src.business.seat_manager import HoldConfirmation, SeatManager
from src.database.connection import close_pool, get_pool, init_pool
from src.services.expiry_service import ExpiryService

# Import our custom models and exception handlers
from src.api.models import (
    SeatHoldRequest,
    SeatHoldResponse,
    SeatConfirmRequest,
    SeatConfirmResponse,
    SeatAvailableResponse,
    SeatStatusResponse,
    ErrorResponse,
)
from src.api.exceptions import (
    SeatNotFoundError,
    HoldExpiredError,
    InvalidUserError,
    DatabaseError,
)
from src.api.error_handlers import setup_exception_handlers

logger = logging.getLogger(__name__)


# Application state
seat_manager: Optional[SeatManager] = None
expiry_service: Optional[ExpiryService] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager for startup/shutdown events.

    Handles initialization of database connection pool and background tasks
    on startup, and cleanup on shutdown.
    """
    global seat_manager, expiry_service

    # Startup
    logger.info("Initializing Event Seating Reservation System")

    # Initialize database connection pool
    db_path = os.environ.get("DATABASE_PATH", "data/data.db")
    logger.info(f"Database path from env: {os.environ.get('DATABASE_PATH', 'NOT SET')}")
    
    # Ensure database is initialized before creating pool
    from src.database.migrations import ensure_database_initialized
    if await ensure_database_initialized(db_path):
        logger.info("Database initialized")
    else:
        logger.info("Database already initialized")
    
    pool = await init_pool(database=db_path, pool_size=5, timeout=30.0)
    logger.info(f"Database connection pool initialized for {db_path}")

    # Initialize business logic components
    seat_manager = SeatManager(pool=pool)
    expiry_service = ExpiryService(expiry_minutes=5)

    # Set up custom exception handlers
    setup_exception_handlers(app)
    logger.info("Custom exception handlers registered")

    logger.info("FastAPI application started successfully")
    yield

    # Shutdown
    logger.info("Shutting down Event Seating Reservation System")
    await close_pool()
    logger.info("Database connection pool closed")


# Create FastAPI application
app = FastAPI(
    title="Event Seating Reservation API",
    description="API for managing event seat reservations with time-limited holds",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/")
async def root():
    """Root endpoint - API information."""
    return {
        "name": "Event Seating Reservation API",
        "version": "1.0.0",
        "description": "Event seating reservation with time-limited holds",
        "endpoints": {
            "hold": "POST /seats/hold",
            "confirm": "POST /seats/confirm",
            "available": "GET /seats/available",
            "stats": "GET /seats/stats",
            "health": "GET /health",
        },
    }


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "timestamp": "2024-01-01T10:00:00",
        "database": "connected",
    }


@app.post("/seats/hold", response_model=SeatHoldResponse)
async def hold_seat(request: SeatHoldRequest):
    """
    Request a seat hold for a user.

    Creates a temporary reservation of a seat for the specified user.
    The hold expires after 5 minutes unless confirmed.

    Args:
        request: SeatHoldRequest with user_id

    Returns:
        SeatHoldResponse with hold details or error message
    """
    if seat_manager is None:
        return SeatHoldResponse(
            success=False, error="Service not initialized", available_seats_count=None
        )

    try:
        result: HoldConfirmation = await seat_manager.hold_available_seat(
            user_id=request.user_id, hold_minutes=request.hold_minutes
        )

        if result.success and result.hold is not None:
            return SeatHoldResponse(
                success=True,
                hold={
                    "seat_id": result.hold.seat_id,
                    "seat_number": result.hold.seat_number,
                    "user_id": result.hold.user_id,
                    "hold_expires_at": result.hold.hold_expires_at,
                    "hold_id": result.hold.hold_id,
                },
                error=None,
                available_seats_count=result.available_seats_count,
            )
        else:
            return SeatHoldResponse(
                success=False,
                hold=None,
                error=result.error,
                available_seats_count=result.available_seats_count,
            )

    except Exception as e:
        logger.error(f"Error holding seat: {e}")
        return SeatHoldResponse(
            success=False,
            error=f"Failed to hold seat: {str(e)}",
            available_seats_count=None,
        )


@app.post("/seats/confirm", response_model=SeatConfirmResponse)
async def confirm_seat(request: SeatConfirmRequest):
    """
    Confirm a held seat.

    Converts a held seat to a permanent reservation for the specified user.
    The hold must not be expired.

    Args:
        request: SeatConfirmRequest with hold_id and user_id

    Returns:
        SeatConfirmResponse with confirmation details or error message
    """
    if seat_manager is None:
        return SeatConfirmResponse(
            success=False, error="Service not initialized", available_seats_count=None
        )

    try:
        result: HoldConfirmation = await seat_manager.confirm_hold(
            hold_id=request.hold_id, user_id=request.user_id
        )

        if result.success and result.hold is not None:
            return SeatConfirmResponse(
                success=True,
                hold={
                    "seat_id": result.hold.seat_id,
                    "seat_number": result.hold.seat_number,
                    "user_id": result.hold.user_id,
                    "hold_expires_at": result.hold.hold_expires_at,
                    "hold_id": result.hold.hold_id,
                },
                error=None,
                available_seats_count=result.available_seats_count,
            )
        else:
            return SeatConfirmResponse(
                success=False,
                hold=None,
                error=result.error,
                available_seats_count=result.available_seats_count,
            )

    except Exception as e:
        logger.error(f"Error confirming seat: {e}")
        return SeatConfirmResponse(
            success=False,
            error=f"Failed to confirm seat: {str(e)}",
            available_seats_count=None,
        )


@app.get("/seats/available", response_model=SeatAvailableResponse)
async def list_available_seats():
    """
    List all available seats.

    Returns:
        SeatAvailableResponse with list of available seats and count
    """
    if seat_manager is None:
        return SeatAvailableResponse(seats=[], total_available=0)

    try:
        seats = await seat_manager.get_available_seats()
        return SeatAvailableResponse(
            seats=[
                {
                    "id": seat["id"],
                    "seat_number": seat["seat_number"],
                    "status": seat["status"],
                    "user_id": seat.get("user_id"),
                    "hold_expires_at": seat.get("hold_expires_at"),
                    "confirmed_at": seat.get("confirmed_at"),
                    "created_at": seat["created_at"],
                }
                for seat in seats
            ],
            total_available=len(seats),
        )

    except Exception as e:
        logger.error(f"Error listing available seats: {e}")
        return SeatAvailableResponse(seats=[], total_available=0)


@app.get("/seats/stats")
async def get_statistics():
    """
    Get system statistics.

    Returns:
        dict with counts of available, held, and confirmed seats
    """
    if seat_manager is None:
        return {
            "total_seats": 0,
            "available": 0,
            "held": 0,
            "confirmed": 0,
            "expiry_minutes": 5,
        }

    try:
        async with seat_manager.pool.get_connection() as conn:
            # Get total seats
            total_cursor = await conn.execute("SELECT COUNT(*) FROM seats")
            total_seats = (await total_cursor.fetchone())[0]

            # Get available count
            available_cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'available'"
            )
            available = (await available_cursor.fetchone())[0]

            # Get held count
            held_cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'held'"
            )
            held = (await held_cursor.fetchone())[0]

            # Get confirmed count
            confirmed_cursor = await conn.execute(
                "SELECT COUNT(*) FROM seats WHERE status = 'confirmed'"
            )
            confirmed = (await confirmed_cursor.fetchone())[0]

        expiry_minutes = expiry_service.get_expiry_duration() if expiry_service else 5

        return {
            "total_seats": total_seats,
            "available": available,
            "held": held,
            "confirmed": confirmed,
            "expiry_minutes": expiry_minutes,
        }

    except Exception as e:
        logger.error(f"Error getting statistics: {e}")
        return {
            "total_seats": 0,
            "available": 0,
            "held": 0,
            "confirmed": 0,
            "expiry_minutes": 5,
        }
