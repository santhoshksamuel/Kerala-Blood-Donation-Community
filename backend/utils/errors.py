"""Application error types (design 4.4).

Every error the API returns on purpose is an ``AppError``. Handlers raise these;
``utils.http.api_handler`` converts them to the standard error envelope:

    {"error": {"code": "...", "message": "...", "fields": {...}}, "request_id": "..."}

Messages must be safe to show to end users. Never put OTPs, tokens, phone
numbers, addresses or internal identifiers into an error message.
"""

from __future__ import annotations

from typing import Mapping, Optional


class AppError(Exception):
    """Base class for errors that map to a specific HTTP response."""

    status: int = 500
    code: str = "INTERNAL_ERROR"
    default_message: str = "Something went wrong. Please try again."

    def __init__(
        self,
        message: Optional[str] = None,
        *,
        fields: Optional[Mapping[str, str]] = None,
        retry_after_seconds: Optional[int] = None,
    ) -> None:
        self.message = message or self.default_message
        self.fields = dict(fields) if fields else None
        self.retry_after_seconds = retry_after_seconds
        super().__init__(self.message)

    def to_body(self) -> dict:
        """Return the ``error`` object of the response envelope."""
        body: dict = {"code": self.code, "message": self.message}
        if self.fields:
            body["fields"] = self.fields
        if self.retry_after_seconds is not None:
            body["retry_after_seconds"] = self.retry_after_seconds
        return body


class ValidationError(AppError):
    """One or more request fields are invalid. ``fields`` maps field -> message."""

    status = 400
    code = "VALIDATION_ERROR"
    default_message = "Some fields are invalid."


class Unauthenticated(AppError):
    """Missing, invalid or expired credentials."""

    status = 401
    code = "UNAUTHENTICATED"
    default_message = "Please sign in to continue."


class Forbidden(AppError):
    """Authenticated, but the role is not permitted to do this."""

    status = 403
    code = "FORBIDDEN"
    default_message = "You do not have permission to do this."


class NotFound(AppError):
    """The resource does not exist or is not visible to the caller."""

    status = 404
    code = "NOT_FOUND"
    default_message = "The requested item was not found."


class Conflict(AppError):
    """Duplicate record, concurrent update, or a protected state (e.g. last super admin)."""

    status = 409
    code = "CONFLICT"
    default_message = "This change conflicts with the current state. Reload and try again."


class RateLimited(AppError):
    """A sign-in, registration or request limit was reached."""

    status = 429
    code = "RATE_LIMITED"
    default_message = "Too many requests. Please wait and try again."


class ServiceUnavailable(AppError):
    """A dependency (for example a secret that is not set up) is not configured or failing."""

    status = 503
    code = "SERVICE_UNAVAILABLE"
    default_message = "This service is temporarily unavailable. Please try again later."


class InternalError(AppError):
    """Unexpected failure. Details are logged, never returned."""

    status = 500
    code = "INTERNAL_ERROR"
