"""Actions: start_session, send_message, get_status."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .const import DOMAIN, LLM_REPLY_LIMIT
from .error_map import to_ha_error
from .omnigent_api import AuthExpired, OmnigentApiError
from .policy import PolicyDenied
from .session_tracker import SessionBusy

if TYPE_CHECKING:
    from . import OmnigentConfigEntry
    from .session_tracker import SessionTracker, TurnState

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_AGENT = "agent"
ATTR_MESSAGE = "message"
ATTR_SESSION_ID = "session_id"
ATTR_WAIT = "wait"
ATTR_HANDLE = "handle"

START_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_AGENT): cv.string,
        vol.Optional(ATTR_MESSAGE): cv.string,
    }
)
SEND_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Exclusive(ATTR_SESSION_ID, "target"): cv.string,
        vol.Exclusive(ATTR_AGENT, "target"): cv.string,
        vol.Required(ATTR_MESSAGE): cv.string,
        vol.Optional(ATTR_WAIT, default=0): vol.All(vol.Coerce(float), vol.Range(min=0, max=300)),
    }
)
STATUS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Exclusive(ATTR_HANDLE, "target"): cv.string,
        vol.Exclusive(ATTR_SESSION_ID, "target"): cv.string,
    }
)


def _entry(hass: HomeAssistant, call: ServiceCall) -> OmnigentConfigEntry:
    entries = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED
    ]
    if wanted := call.data.get(ATTR_CONFIG_ENTRY_ID):
        entries = [e for e in entries if e.entry_id == wanted]
    if not entries:
        raise ServiceValidationError("No loaded Omnigent account matches.")
    if len(entries) > 1:
        raise ServiceValidationError(
            "More than one Omnigent account is set up; set config_entry_id."
        )
    return entries[0]


async def _run[T](
    hass: HomeAssistant, entry: OmnigentConfigEntry, work: Callable[[], Awaitable[T]]
) -> T:
    try:
        return await work()
    except SessionBusy as err:
        return {"status": "busy", "handle": err.handle, "reply": None, "error": str(err)}
    except AuthExpired as err:
        entry.async_start_reauth(hass)
        raise to_ha_error(err) from err
    except (PolicyDenied, OmnigentApiError) as err:
        raise to_ha_error(err) from err


def _agent_id(tracker: SessionTracker, name: str) -> str:
    agent_id = tracker.policy.find_agent(name)
    if agent_id is None:
        raise ServiceValidationError(f"The agent {name} isn't allowed for Home Assistant.")
    return agent_id


def _turn_response(tracker: SessionTracker, state: TurnState) -> dict[str, Any]:
    return {
        "session_id": state.session_id,
        "handle": state.handle,
        "status": state.status,
        "reply": state.text[:LLM_REPLY_LIMIT] if state.done else None,
        "error": state.error,
        "url": tracker.session_url(state.session_id),
    }


async def _start_session(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call.hass, call)
    tracker = entry.runtime_data.tracker
    agent_id = _agent_id(tracker, call.data[ATTR_AGENT])

    async def work() -> dict[str, Any]:
        principal = await tracker.policy.async_check_caller(call.hass, call.context, surface="action")
        session_id = await tracker.start_session(agent_id)
        result: dict[str, Any] = {"session_id": session_id, "url": tracker.session_url(session_id)}
        if message := call.data.get(ATTR_MESSAGE):
            handle = await tracker.start_turn(session_id, message, origin="action", principal=principal)
            result["handle"] = handle.handle
        return result

    return await _run(call.hass, entry, work)


async def _send_message(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call.hass, call)
    tracker = entry.runtime_data.tracker
    session_id: str | None = call.data.get(ATTR_SESSION_ID)
    agent_id = _agent_id(tracker, call.data[ATTR_AGENT]) if ATTR_AGENT in call.data else None
    if session_id is None and agent_id is None:
        raise ServiceValidationError("Give either session_id or agent.")

    async def work() -> dict[str, Any]:
        principal = await tracker.policy.async_check_caller(call.hass, call.context, surface="action")
        target = (
            session_id if session_id is not None else await tracker.start_session(str(agent_id))
        )
        handle = await tracker.start_turn(target, call.data[ATTR_MESSAGE], origin="action", principal=principal)
        await handle.wait(call.data[ATTR_WAIT])
        return _turn_response(tracker, handle.state)

    return await _run(call.hass, entry, work)


async def _get_status(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call.hass, call)
    tracker = entry.runtime_data.tracker
    if handle := call.data.get(ATTR_HANDLE):
        async def read_handle() -> dict[str, Any]:
            principal = await tracker.policy.async_check_caller(call.hass, call.context, surface="action")
            state = await tracker.read_turn(handle, principal)
            if state is None:
                raise ServiceValidationError("Unknown request handle; it may have expired.")
            return {**_turn_response(tracker, state), "pending_approvals": int(state.session_id in tracker.approvals)}
        return await _run(call.hass, entry, read_handle)
    session_id = call.data.get(ATTR_SESSION_ID)
    if session_id is None:
        raise ServiceValidationError("Give either handle or session_id.")

    async def work() -> dict[str, Any]:
        await tracker.policy.async_check_caller(call.hass, call.context, surface="action")
        info, text = await tracker.read_session(session_id)
        return {
            "session_id": session_id,
            "status": info.status,
            "reply": text[:LLM_REPLY_LIMIT] if text else None,
            "pending_approvals": info.pending_approvals or int(session_id in tracker.approvals),
            "url": tracker.session_url(session_id),
        }

    return await _run(call.hass, entry, work)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async_register_admin_service(
        hass,
        DOMAIN,
        "start_session",
        _start_session,
        schema=START_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "send_message",
        _send_message,
        schema=SEND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "get_status",
        _get_status,
        schema=STATUS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
