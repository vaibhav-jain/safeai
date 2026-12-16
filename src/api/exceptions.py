"""Custom exceptions for the API."""

from fastapi import HTTPException, status


class SeatNotFoundError(HTTPException):
    """Raised when a seat is not found."""

    def __init__(self, seat_number: int | None = None, seat_id: int | None = None):
        if seat_number is not None:
            detail = f"Seat {seat_number} not found"
        elif seat_id is not None:
            detail = f"Seat with ID {seat_id} not found"
        else:
            detail = "Seat not found"
        super().__init__(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


class HoldExpiredError(HTTPException):
    """Raised when attempting to confirm an expired hold."""

    def __init__(self, seat_number: int | None = None):
        if seat_number is not None:
            detail = f"Seat {seat_number} hold has expired"
        else:
            detail = "Hold has expired"
        super().__init__(
            status_code=status.HTTP_410_GONE,
            detail=detail,
        )


class InvalidUserError(HTTPException):
    """Raised when a user tries to confirm another user's hold."""

    def __init__(self):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only confirm your own seat hold",
        )


class DatabaseError(HTTPException):
    """Raised when a database operation fails."""

    def __init__(self, detail: str = "Database operation failed"):
        super().__init__(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detail,
        )


class ValidationError(HTTPException):
    """Raised when request validation fails."""

    def __init__(self, detail: str = "Validation failed"):
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=detail,
        )
