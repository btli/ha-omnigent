"""Error table tests."""

from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.omnigent.error_map import spoken_error, to_ha_error
from custom_components.omnigent.omnigent_api import (
    AuthExpired,
    CannotConnect,
    HostOffline,
    NotFound,
    OmnigentApiError,
    RateLimited,
    ServerError,
)
from custom_components.omnigent.policy import PolicyDenied

UNREACHABLE = "I can't reach Omnigent right now."


@pytest.mark.parametrize(
    ("err", "spoken", "validation"),
    [
        (PolicyDenied("Not allowed here."), "Not allowed here.", True),
        (AuthExpired("x"), "Omnigent needs you to sign in again in Home Assistant.", False),
        (
            RateLimited("x", retry_after=None),
            "Omnigent is busy right now; try again in a moment.",
            False,
        ),
        (HostOffline("x"), "That agent's computer is offline right now.", True),
        (NotFound("x"), "That Omnigent session no longer exists.", True),
        (ServerError("x", status=503), UNREACHABLE, False),
        (CannotConnect("x"), UNREACHABLE, False),
        (OmnigentApiError("x"), "Omnigent ran into a problem with that request.", False),
    ],
)
def test_error_table(err: Exception, spoken: str, validation: bool) -> None:
    assert spoken_error(err) == spoken
    mapped = to_ha_error(err)
    assert str(mapped) == spoken
    assert isinstance(mapped, ServiceValidationError) is validation


def test_rate_limit_names_the_wait() -> None:
    mapped = to_ha_error(RateLimited("x", retry_after=12.4))
    assert isinstance(mapped, HomeAssistantError)
    assert not isinstance(mapped, ServiceValidationError)
    assert "12 seconds" in str(mapped)
