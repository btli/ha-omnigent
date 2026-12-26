"""Speak or notify results that finished after the asker stopped waiting."""

from __future__ import annotations

import logging

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN, OPT_NOTIFY
from .session_tracker import SessionTracker, TurnState
from .policy import PolicyDenied
from .omnigent_api import OmnigentApiError
from .text import failure_reply, summarize_for_speech

_LOGGER = logging.getLogger(__name__)
_ANNOUNCED_ORIGINS = frozenset({"voice", "tool"})


class Announcer:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, tracker: SessionTracker) -> None:
        self._hass = hass
        self._entry = entry
        self._tracker = tracker
        self._delivering: set[str] = set()

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        unsubscribers = [
            self._tracker.async_add_turn_listener(self._on_turn),
            self._tracker.async_add_approval_listener(self._on_approval),
        ]
        for state in self._tracker.pending_deliveries:
            self._on_turn(state)

        @callback
        def stop() -> None:
            for unsubscribe in unsubscribers:
                unsubscribe()

        return stop

    @callback
    def _on_turn(self, state: TurnState) -> None:
        if not state.delivery_pending or state.handle in self._delivering:
            return
        self._delivering.add(state.handle)
        self._entry.async_create_background_task(self._deliver_turn(state), self._hass, f"{DOMAIN} result")

    async def _deliver_turn(self, state: TurnState) -> None:
        try:
            await self._tracker.authorize_turn(state)
            persistent_notification.async_create(
                self._hass, f"{state.agent_name}: {state.status}.\n{self._tracker.session_url(state.session_id)}",
                title="Omnigent", notification_id=f"omnigent_{self._entry.entry_id}_{state.handle}",
            )
            await self._deliver_result(state)
            await self._tracker.mark_delivery(state, done=True)
        except PolicyDenied:
            await self._tracker.mark_delivery(state, done=True)
        except OmnigentApiError:
            _LOGGER.debug("Result delivery deferred until access can be revalidated")
        finally:
            self._delivering.discard(state.handle)

    async def _deliver_result(self, state: TurnState) -> None:
        if state.status == "completed":
            message = f"{state.agent_name}: {summarize_for_speech(state.text) or 'Done.'}"
        else:
            message = failure_reply(state.agent_name, state.status, state.error)
        url = self._tracker.session_url(state.session_id)
        satellite = state.satellite_id if not state.restored and not state.speech_attempted else None
        if satellite:
            await self._tracker.mark_delivery(state, speech_attempted=True)
        await self._deliver(message, satellite, url)

    @callback
    def _on_approval(self, approval: dict[str, str]) -> None:
        message = f"{approval['title']} needs your approval: {approval['message']}"
        self._entry.async_create_background_task(
            self._hass, self._notify(message, approval["url"]), f"{DOMAIN} approval notice"
        )
        persistent_notification.async_create(self._hass, f"Omnigent needs your attention.\n{approval['url']}",
            title="Omnigent", notification_id=f"omnigent_{self._entry.entry_id}_approval_{approval['session_id']}")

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
