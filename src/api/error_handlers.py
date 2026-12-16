"""Error handlers for the API."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .exceptions import (
    DatabaseError,
    HoldExpiredError,
    InvalidUserError,
    SeatNotFoundError,
    ValidationError,
)


async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Handle HTTP exceptions."""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": True,
            "detail": exc.detail,
            "status_code": exc.status_code,
        },
    )


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Handle validation errors."""
    return JSONResponse(
        status_code=422,
        content={
            "error": True,
            "detail": "Validation failed",
            "errors": exc.errors(),
            "status_code": 422,
        },
    )


async def database_exception_handler(
    request: Request, exc: DatabaseError
) -> JSONResponse:
    """Handle database exceptions."""
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": True,
            "detail": exc.detail,
            "status_code": exc.status_code,
        },
    )


def setup_exception_handlers(app: FastAPI) -> None:
    """Set up custom exception handlers."""
    app.add_exception_handler(SeatNotFoundError, http_exception_handler)
    app.add_exception_handler(HoldExpiredError, http_exception_handler)
    app.add_exception_handler(InvalidUserError, http_exception_handler)
    app.add_exception_handler(DatabaseError, database_exception_handler)
    app.add_exception_handler(ValidationError, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
