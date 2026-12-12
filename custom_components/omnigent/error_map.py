"""Turn client and policy errors into HA exceptions or spoken replies."""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .omnigent_api import (
    AuthExpired,
    CannotConnect,
    HostOffline,
    NotFound,
    RateLimited,
    ServerError,
)
from .policy import PolicyDenied


def spoken_error(err: Exception) -> str:
    if isinstance(err, PolicyDenied):
        return str(err)
    if isinstance(err, AuthExpired):
        return "Omnigent needs you to sign in again in Home Assistant."
    if isinstance(err, RateLimited):
        return "Omnigent is busy right now; try again in a moment."
    if isinstance(err, HostOffline):
        return "That agent's computer is offline right now."
    if isinstance(err, NotFound):
        return "That Omnigent session no longer exists."
    if isinstance(err, CannotConnect | ServerError):
        return "I can't reach Omnigent right now."
    return "Omnigent ran into a problem with that request."


def to_ha_error(err: Exception) -> HomeAssistantError:
    if isinstance(err, PolicyDenied | NotFound | HostOffline):
        return ServiceValidationError(spoken_error(err))
    if isinstance(err, RateLimited) and err.retry_after:
        return HomeAssistantError(
            f"Omnigent is rate limiting requests; retry in {err.retry_after:.0f} seconds."
        )
    return HomeAssistantError(spoken_error(err))
