"""Diagnostics with credentials removed."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_REFRESH_TOKEN, CONF_SERVER_URL, CONF_TOKEN

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

TO_REDACT = {CONF_TOKEN, CONF_REFRESH_TOKEN, CONF_SERVER_URL, "user_id", "unique_id", "title"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: OmnigentConfigEntry
) -> dict[str, Any]:
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "tracker": entry.runtime_data.tracker.snapshot(),
    }
