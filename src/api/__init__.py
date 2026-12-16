"""API package for Event Seating Reservation System."""

from .error_handlers import setup_exception_handlers
from .exceptions import (
    DatabaseError,
    HoldExpiredError,
    InvalidUserError,
    SeatNotFoundError,
    ValidationError,
)

# Import models for backwards compatibility
from .models import (
    ErrorResponse,
    SeatAvailableResponse,
    SeatConfirmRequest,
    SeatConfirmResponse,
    SeatHoldRequest,
    SeatHoldResponse,
    SeatStatsResponse,
    SeatStatusResponse,
)
from .models import ValidationError as ModelValidationError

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
