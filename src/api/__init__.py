"""API package for Event Seating Reservation System."""

from .exceptions import (
    SeatNotFoundError,
    HoldExpiredError,
    InvalidUserError,
    DatabaseError,
    ValidationError,
)
from .error_handlers import setup_exception_handlers

# Import models for backwards compatibility
from .models import (
    SeatHoldRequest,
    SeatHoldResponse,
    SeatConfirmRequest,
    SeatConfirmResponse,
    SeatAvailableResponse,
    SeatStatusResponse,
    ErrorResponse,
    ValidationError as ModelValidationError,
    SeatStatsResponse,
)

__all__ = [
    # Models
    "SeatHoldRequest",
    "SeatHoldResponse",
    "SeatConfirmRequest",
    "SeatConfirmResponse",
    "SeatAvailableResponse",
    "SeatStatusResponse",
    "ErrorResponse",
    "ModelValidationError",
    "SeatStatsResponse",
    # Exceptions
    "SeatNotFoundError",
    "HoldExpiredError",
    "InvalidUserError",
    "DatabaseError",
    "ValidationError",
    # Error handlers
    "setup_exception_handlers",
]