"""Action tests."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import DOMAIN

from .fake_omnigent import FakeOmnigent, Reply


async def _call(hass: HomeAssistant, service: str, data: dict) -> dict:
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=True
    )


async def test_start_session_then_send_and_wait(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    started = await _call(hass, "start_session", {"agent": "claude"})
    sid = started["session_id"]
    assert started["url"] == f"{omnigent.url}/c/{sid}"
    assert omnigent.created_payloads[-1]["project_id"] == "proj-home"

    omnigent.queue_reply(sid, Reply(deltas=["po", "ng"]))
    sent = await _call(hass, "send_message", {"session_id": sid, "message": "ping", "wait": 5})
    assert (sent["status"], sent["reply"]) == ("completed", "pong")

    status = await _call(hass, "get_status", {"handle": sent["handle"]})
    assert status["status"] == "completed"
    assert status["pending_approvals"] == 0


async def test_send_message_to_agent_without_waiting(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    sent = await _call(hass, "send_message", {"agent": "agent-claude", "message": "start"})
    assert sent["status"] == "running"
    assert sent["reply"] is None
    assert omnigent.sessions[sent["session_id"]].events[-1]["type"] == "message"


async def test_get_status_for_allowed_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    ops = omnigent.add_session(project_id="proj-ops")
    omnigent.add_assistant_item(ops.id, "green")
    status = await _call(hass, "get_status", {"session_id": ops.id})
    assert (status["status"], status["reply"]) == ("idle", "green")
    assert status["pending_approvals"] == 0
    ops.pending_approvals = 2
    status = await _call(hass, "get_status", {"session_id": ops.id})
    assert status["pending_approvals"] == 2


@pytest.mark.parametrize(
    ("service", "data", "message"),
    [
        ("start_session", {"agent": "Codex"}, "isn't allowed"),
        ("send_message", {"message": "hi"}, "either session_id or agent"),
        ("get_status", {"handle": "nope"}, "Unknown request handle"),
    ],
)
async def test_validation_errors(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, service: str, data: dict, message: str
) -> None:
    with pytest.raises(ServiceValidationError, match=message):
        await _call(hass, service, data)


async def test_disallowed_session_is_refused(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    private = omnigent.add_session(project_id="proj-private", title="Secrets")
    with pytest.raises(ServiceValidationError, match="Secrets"):
        await _call(hass, "send_message", {"session_id": private.id, "message": "hi"})
    assert private.events == []


async def test_rejected_sign_in_starts_reauth(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    ops = omnigent.add_session(project_id="proj-ops")
    omnigent.deny_all = True
    with pytest.raises(HomeAssistantError, match="sign in again"):
        await _call(hass, "get_status", {"session_id": ops.id})
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]
