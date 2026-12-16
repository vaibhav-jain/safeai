"""
Pydantic models for request/response validation.

This module defines Pydantic models for validating API requests and responses
for the Event Seating Reservation System.
"""

import re
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

# Constants for validation
USER_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{3,32}$")
HOLD_ID_PATTERN = re.compile(r"^hold_\d+_\d+$")
SEAT_NUMBER_MIN = 1
SEAT_NUMBER_MAX = 500


class ValidationError(Exception):
    """Exception raised for validation errors."""

    def __init__(self, message: str, errors: Optional[List[str]] = None):
        self.message = message
        self.errors = errors or []
        super().__init__(self.message)


# Request Models


class SeatHoldRequest(BaseModel):
    """Request model for holding a seat."""

    user_id: str = Field(
        ...,
        description="The ID of the user requesting the seat hold",
        min_length=3,
        max_length=32,
    )
    hold_minutes: Optional[int] = Field(
        default=5,
        description="Time in minutes before the hold expires (default: 5)",
        ge=1,
        le=1440,  # Maximum 24 hours
    )

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, v: str) -> str:
        """Validate user_id format."""
        if not USER_ID_PATTERN.match(v):
            raise ValueError(
                f"Invalid user_id format. Must be 3-32 characters of a-zA-Z0-9_-"
            )
        return v


class SeatConfirmRequest(BaseModel):
    """Request model for confirming a seat hold."""

    hold_id: str = Field(
        ...,
        description="The ID of the hold to confirm",
        min_length=1,
        max_length=100,
    )
    user_id: str = Field(
        ...,
        description="The ID of the user confirming the hold",
        min_length=3,
        max_length=32,
    )

    @field_validator("hold_id")
    @classmethod
    def validate_hold_id(cls, v: str) -> str:
        """Validate hold_id format."""
        if not HOLD_ID_PATTERN.match(v):
            raise ValueError(
                f"Invalid hold_id format. Expected format: 'hold_<seat_id>_<timestamp>'"
            )
        return v

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, v: str) -> str:
        """Validate user_id format."""
        if not USER_ID_PATTERN.match(v):
            raise ValueError(
                f"Invalid user_id format. Must be 3-32 characters of a-zA-Z0-9_-"
            )
        return v


# Response Models


class SeatHoldDetails(BaseModel):
    """Details of a held seat."""

    seat_id: int = Field(..., description="Database ID of the seat")
    seat_number: int = Field(..., description="The seat number (1-500)", ge=1, le=500)
    user_id: str = Field(..., description="The user who holds the seat")
    hold_expires_at: datetime = Field(..., description="When the hold expires")
    hold_id: str = Field(..., description="The hold identifier")


class SeatHoldResponse(BaseModel):
    """Response model for seat hold operations."""

    success: bool = Field(..., description="Whether the hold was successful")
    hold: Optional[SeatHoldDetails] = Field(
        default=None, description="Details of the held seat if successful"
    )
    error: Optional[str] = Field(
        default=None, description="Error message if the operation failed"
    )
    available_seats_count: Optional[int] = Field(
        default=None, description="Number of remaining available seats"
    )


class SeatConfirmResponse(BaseModel):
    """Response model for seat confirmation operations."""

    success: bool = Field(..., description="Whether the confirmation was successful")
    hold: Optional[SeatHoldDetails] = Field(
        default=None, description="Details of the confirmed seat if successful"
    )
    error: Optional[str] = Field(
        default=None, description="Error message if the operation failed"
    )
    available_seats_count: Optional[int] = Field(
        default=None, description="Number of remaining available seats"
    )


class SeatStatus(BaseModel):
    """Status information for a seat."""

    id: int = Field(..., description="Database ID of the seat")
    seat_number: int = Field(..., description="The seat number (1-500)", ge=1, le=500)
    status: str = Field(
        ..., description="Current status: available, held, or confirmed"
    )
    user_id: Optional[str] = Field(
        default=None, description="User who holds or confirmed the seat"
    )
    hold_expires_at: Optional[datetime] = Field(
        default=None, description="When the hold expires (if held)"
    )
    confirmed_at: Optional[datetime] = Field(
        default=None, description="When the seat was confirmed (if confirmed)"
    )
    created_at: datetime = Field(..., description="When the seat record was created")


class SeatAvailableResponse(BaseModel):
    """Response model for listing available seats."""

    seats: List[SeatStatus] = Field(..., description="List of available seats")
    total_available: int = Field(..., description="Total count of available seats")


class SeatStatusResponse(BaseModel):
    """Response model for getting a specific seat's status."""

    seat: Optional[SeatStatus] = Field(
        default=None, description="Seat details if found"
    )
    error: Optional[str] = Field(
        default=None, description="Error message if seat not found"
    )


class ErrorResponse(BaseModel):
    """Structured error response."""

    error: str = Field(..., description="Error type/code")
    message: str = Field(..., description="Human-readable error message")
    details: Optional[dict] = Field(
        default=None, description="Additional error details"
    )
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class SeatStatsResponse(BaseModel):
    """Response model for system statistics."""

    total_seats: int = Field(..., description="Total number of seats in the system")
    available: int = Field(..., description="Number of available seats")
    held: int = Field(..., description="Number of currently held seats")
    confirmed: int = Field(..., description="Number of confirmed reservations")
    expiry_minutes: int = Field(default=5, description="Hold expiry time in minutes")
