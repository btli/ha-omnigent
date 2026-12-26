"""Diagnostics must not leak credentials."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redacts_credentials(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await async_get_config_entry_diagnostics(hass, loaded_entry)
    dumped = json.dumps(result, default=str)
    assert loaded_entry.data["token"] not in dumped
    assert loaded_entry.data["refresh_token"] not in dumped
    assert result["entry"]["data"]["token"] == "**REDACTED**"
    assert "user-1" not in dumped
    assert loaded_entry.data["server_url"] not in dumped
    assert result["entry"]["unique_id"] == "**REDACTED**"
    assert result["entry"]["title"] == "**REDACTED**"
    assert result["tracker"]["active_turns"] == []
