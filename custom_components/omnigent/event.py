"""Activity events: request finished, request failed, approval needed."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import OmnigentEntity
from .session_tracker import TurnState
from .text import summarize_for_speech

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OmnigentConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([OmnigentActivityEvent(entry)])


class OmnigentActivityEvent(OmnigentEntity, EventEntity):
    _attr_event_types = ["turn_finished", "turn_failed", "approval_needed"]

    def __init__(self, entry: OmnigentConfigEntry) -> None:
        super().__init__(entry, "activity")

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.async_add_turn_listener(self._on_turn))
        self.async_on_remove(self._tracker.async_add_approval_listener(self._on_approval))

    @callback
    def _on_turn(self, state: TurnState) -> None:
        self._trigger_event(
            "turn_finished" if state.status == "completed" else "turn_failed",
            {
                "session_id": state.session_id,
                "agent": state.agent_name,
                "status": state.status,
                "summary": summarize_for_speech(state.text),
                "url": self._tracker.session_url(state.session_id),
            },
        )
        self.async_write_ha_state()

    @callback
    def _on_approval(self, approval: dict[str, str]) -> None:
        self._trigger_event(
            "approval_needed",
            {key: approval[key] for key in ("session_id", "title", "message", "url")},
        )
        self.async_write_ha_state()
