"""Speak or notify results that finished after the asker stopped waiting."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN, OPT_NOTIFY
from .session_tracker import SessionTracker, TurnState
from .text import failure_reply, summarize_for_speech

_LOGGER = logging.getLogger(__name__)
_ANNOUNCED_ORIGINS = frozenset({"voice", "tool"})


class Announcer:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, tracker: SessionTracker) -> None:
        self._hass = hass
        self._entry = entry
        self._tracker = tracker

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        unsubscribers = [
            self._tracker.async_add_turn_listener(self._on_turn),
            self._tracker.async_add_approval_listener(self._on_approval),
        ]

        @callback
        def stop() -> None:
            for unsubscribe in unsubscribers:
                unsubscribe()

        return stop

    @callback
    def _on_turn(self, state: TurnState) -> None:
        if not state.background or state.origin not in _ANNOUNCED_ORIGINS:
            return
        if state.status == "completed":
            message = f"{state.agent_name}: {summarize_for_speech(state.text) or 'Done.'}"
        else:
            message = failure_reply(state.agent_name, state.status, state.error)
        url = self._tracker.session_url(state.session_id)
        self._entry.async_create_background_task(
            self._hass, self._deliver(message, state.satellite_id, url), f"{DOMAIN} announce"
        )

    @callback
    def _on_approval(self, approval: dict[str, str]) -> None:
        message = f"{approval['title']} needs your approval: {approval['message']}"
        self._entry.async_create_background_task(
            self._hass, self._notify(message, approval["url"]), f"{DOMAIN} approval notice"
        )

    async def _deliver(self, message: str, satellite_id: str | None, url: str) -> None:
        if satellite_id and self._hass.states.get(satellite_id) is not None:
            try:
                await self._hass.services.async_call(
                    "assist_satellite",
                    "announce",
                    {"message": message},
                    target={"entity_id": satellite_id},
                    blocking=True,
                )
                return
            except HomeAssistantError as err:
                _LOGGER.warning("Could not announce on %s: %s", satellite_id, err)
        await self._notify(message, url)

    async def _notify(self, message: str, url: str) -> None:
        service = self._entry.options.get(OPT_NOTIFY)
        if not service:
            return
        try:
            await self._hass.services.async_call(
                "notify",
                service,
                {
                    "title": "Omnigent",
                    "message": f"{message}\n{url}",
                    "data": {"url": url, "clickAction": url},
                },
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not send the Omnigent notification: %s", err)
