"""Reusable custom exceptions and global FastAPI exception handlers."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger

logger = get_logger("exceptions")


class AppException(Exception):
    """Base application exception carrying HTTP status and structured error details."""

    def __init__(
        self,
        message: str,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code: str = "INTERNAL_ERROR",
        details: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details
        self.headers = headers


class UnauthorizedException(AppException):
    """Raised when authentication credentials are missing, invalid, or expired."""

    def __init__(
        self,
        message: str = "Authentication required",
        error_code: str = "UNAUTHORIZED",
        details: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code=error_code,
            details=details,
            headers=headers or {"WWW-Authenticate": "Bearer"},
        )


class ForbiddenException(AppException):
    """Raised when an authenticated user is not permitted to access a resource."""

    def __init__(
        self,
        message: str = "Permission denied",
        error_code: str = "FORBIDDEN",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_403_FORBIDDEN,
            error_code=error_code,
            details=details,
        )


class ConflictException(AppException):
    """Raised when a request conflicts with existing resource state."""

    def __init__(
        self,
        message: str = "Resource conflict",
        error_code: str = "CONFLICT",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_409_CONFLICT,
            error_code=error_code,
            details=details,
        )


class BadRequestException(AppException):
    """Raised when a client request is malformed or semantically invalid."""

    def __init__(
        self,
        message: str = "Bad request",
        error_code: str = "BAD_REQUEST",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=error_code,
            details=details,
        )


class NotFoundException(AppException):
    """Raised when a requested resource cannot be found."""

    def __init__(
        self,
        message: str = "Resource not found",
        error_code: str = "NOT_FOUND",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=error_code,
            details=details,
        )


class ValidationException(AppException):
    """Raised when domain or input validation fails."""

    def __init__(
        self,
        message: str = "Validation failed",
        error_code: str = "VALIDATION_ERROR",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=error_code,
            details=details,
        )


class PayloadTooLargeException(AppException):
    """Raised when an uploaded file exceeds configured size limits."""

    def __init__(
        self,
        message: str = "Uploaded payload exceeds allowed size limit",
        error_code: str = "PAYLOAD_TOO_LARGE",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            error_code=error_code,
            details=details,
        )


class ServiceUnavailableException(AppException):
    """Raised when an external dependency or recognition provider is unavailable."""

    def __init__(
        self,
        message: str = "Service temporarily unavailable",
        error_code: str = "SERVICE_UNAVAILABLE",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code=error_code,
            details=details,
        )


class GatewayTimeoutException(AppException):
    """Raised when a media processing or external provider call times out."""

    def __init__(
        self,
        message: str = "Processing operation timed out",
        error_code: str = "PROCESSING_TIMEOUT",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            error_code=error_code,
            details=details,
        )


class BadGatewayException(AppException):
    """Raised when an external recognition provider returns an authentication or upstream error."""

    def __init__(
        self,
        message: str = "External provider request failed",
        error_code: str = "BAD_GATEWAY",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_502_BAD_GATEWAY,
            error_code=error_code,
            details=details,
        )


class RateLimitExceededException(AppException):
    """Raised when a client exceeds configured endpoint rate limits."""

    def __init__(
        self,
        message: str = "Too many requests; please retry later",
        error_code: str = "RATE_LIMIT_EXCEEDED",
        retry_after_seconds: int = 60,
        headers: dict[str, str] | None = None,
        details: Any | None = None,
    ) -> None:
        merged_headers = {"Retry-After": str(max(1, retry_after_seconds))}
        if headers:
            merged_headers.update(headers)
        super().__init__(
            message=message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_code=error_code,
            details=details if details is not None else {"retry_after_seconds": max(1, retry_after_seconds)},
            headers=merged_headers,
        )


def _build_error_payload(
    *,
    code: str,
    message: str,
    path: str,
    details: Any | None = None,
) -> dict[str, Any]:
    """Build a standardized JSON error response body."""
    error_body: dict[str, Any] = {
        "code": code,
        "message": message,
        "path": path,
    }
    if details is not None:
        error_body["details"] = details
    return {"success": False, "error": error_body}


def register_exception_handlers(app: FastAPI, *, debug: bool = False) -> None:
    """Register global exception handlers on the FastAPI application."""

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        log_method = logger.error if exc.status_code >= 500 else logger.warning
        log_method(
            "Application error on %s %s [%s]: %s",
            request.method,
            request.url.path,
            exc.error_code,
            exc.message,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=_build_error_payload(
                code=exc.error_code,
                message=exc.message,
                path=request.url.path,
                details=exc.details,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        validation_errors = [
            {
                "field": ".".join(str(loc) for loc in err.get("loc", [])),
                "message": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        logger.warning(
            "Request validation failed on %s %s: %s",
            request.method,
            request.url.path,
            validation_errors,
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_build_error_payload(
                code="VALIDATION_ERROR",
                message="Request validation failed",
                path=request.url.path,
                details=validation_errors,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        logger.warning(
            "HTTP %d on %s %s: %s",
            exc.status_code,
            request.method,
            request.url.path,
            exc.detail,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=_build_error_payload(
                code=f"HTTP_{exc.status_code}",
                message=str(exc.detail),
                path=request.url.path,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception(
            "Unhandled server error on %s %s",
            request.method,
            request.url.path,
        )
        details = str(exc) if debug else None
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_build_error_payload(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected internal server error occurred",
                path=request.url.path,
                details=details,
            ),
        )
