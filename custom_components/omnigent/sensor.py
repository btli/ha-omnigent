"""Active-request and pending-approval counts."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import OmnigentEntity

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OmnigentConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ActiveTurnsSensor(entry), PendingApprovalsSensor(entry)])


class _TrackerSensor(OmnigentEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.async_add_listener(self.async_write_ha_state))


class ActiveTurnsSensor(_TrackerSensor):
    def __init__(self, entry: OmnigentConfigEntry) -> None:
        super().__init__(entry, "active_turns")

    @property
    def native_value(self) -> int:
        return len(self._tracker.active_turns)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "requests": [
                {
                    "session_id": t.session_id,
                    "agent": t.agent_name,
                    "origin": t.origin,
                    "started": datetime.fromtimestamp(t.started_at, UTC).isoformat(),
                }
                for t in self._tracker.active_turns
            ]
        }


class PendingApprovalsSensor(_TrackerSensor):
    def __init__(self, entry: OmnigentConfigEntry) -> None:
        super().__init__(entry, "pending_approvals")

    @property
    def native_value(self) -> int:
        return sum(int(approval.get("count", "1")) for approval in self._tracker.approvals.values())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "sessions": [
                {"session_id": a["session_id"], "title": a["title"], "url": a["url"]}
                for a in self._tracker.approvals.values()
            ]
        }
