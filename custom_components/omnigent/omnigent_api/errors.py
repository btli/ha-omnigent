"""Errors raised by the Omnigent client."""

from __future__ import annotations


class OmnigentApiError(Exception):
    """Base error. ``status`` is the HTTP status when there was a response."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class CannotConnect(OmnigentApiError):
    """Transport failure or timeout."""


class AuthExpired(OmnigentApiError):
    """The server rejected the credentials and refreshing them failed."""


class NotFound(OmnigentApiError):
    """The requested resource does not exist (HTTP 404)."""


class RateLimited(OmnigentApiError):
    """HTTP 429. ``retry_after`` is the server's wait in seconds, if it sent one."""

    def __init__(self, message: str, *, retry_after: float | None) -> None:
        super().__init__(message, status=429)
        self.retry_after = retry_after


class ServerError(OmnigentApiError):
    """5xx or an unexpected response shape."""


class LoginExpired(OmnigentApiError):
    """The sign-in ticket expired, was denied, or the verifier did not match."""


class UnsupportedServer(OmnigentApiError):
    """Not an Omnigent server, not an http(s) URL, or not in a supported auth mode."""


class HostOffline(OmnigentApiError):
    """The session's host is not connected, so a message would not run."""
