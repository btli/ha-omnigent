"""Shared base for the integration's status entities."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CONF_SERVER_URL, DOMAIN

if TYPE_CHECKING:
    from . import OmnigentConfigEntry
    from .session_tracker import SessionTracker


class OmnigentEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: OmnigentConfigEntry, key: str) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Omnigent",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entry.data[CONF_SERVER_URL],
        )

    @property
    def _tracker(self) -> SessionTracker:
        return self._entry.runtime_data.tracker
