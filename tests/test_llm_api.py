"""LLM API tests."""

from __future__ import annotations

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import llm
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .fake_omnigent import FakeOmnigent, Reply


def _context(device_id: str | None = None, user_id: str | None = None) -> llm.LLMContext:
    return llm.LLMContext(
        platform="test",
        context=Context(user_id=user_id),
        language="en",
        assistant="conversation",
        device_id=device_id,
    )


async def _call(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    tool: str,
    args: dict,
    device_id: str | None = None,
    user_id: str | None = None,
):
    api = await llm.async_get_api(hass, f"omnigent-{entry.entry_id}", _context(device_id, user_id))
    return await api.async_call_tool(llm.ToolInput(tool_name=tool, tool_args=args))


async def test_api_is_registered(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    ids = [api.id for api in llm.async_get_apis(hass)]
    assert f"omnigent-{loaded_entry.entry_id}" in ids


async def test_ask_answers_inline_and_reuses_the_agent_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["pong"])
    first = await _call(hass, loaded_entry, "ask_omnigent", {"target": "Claude", "request": "ping"})
    assert (first["status"], first["reply"]) == ("completed", "pong")
    await _call(hass, loaded_entry, "ask_omnigent", {"target": "Claude", "request": "again"})
    assert len(omnigent.created_payloads) == 1


async def test_ask_keeps_users_in_separate_sessions(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["pong"])
    for user_id in ("user-a", "user-b", "user-a"):
        await _call(
            hass,
            loaded_entry,
            "ask_omnigent",
            {"target": "Claude", "request": "ping"},
            user_id=user_id,
        )
    assert len(omnigent.created_payloads) == 2


async def test_read_only_tools_say_they_do_not_control_the_home(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    api = await llm.async_get_api(hass, f"omnigent-{loaded_entry.entry_id}", _context())
    for tool in api.tools:
        assert "control the home" in tool.description


async def test_ask_without_waiting_then_status(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["later"], delay=0.2)
    started = await _call(
        hass, loaded_entry, "ask_omnigent", {"target": "Claude", "request": "go", "wait_seconds": 0}
    )
    assert started["status"] == "running"
    assert "Started on that" in started["message"]
    handle = loaded_entry.runtime_data.tracker.get_turn(started["handle"])
    assert handle is not None
    status = await _call(hass, loaded_entry, "get_omnigent_status", {"handle": started["handle"]})
    assert status["status"] in ("running", "completed")
    assert status["pending_approvals"] == 0


async def test_list_shows_only_reachable_targets(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    ops = omnigent.add_session(project_id="proj-ops", title="Deploys")
    omnigent.add_session(project_id="proj-private", title="Secrets")
    result = await _call(hass, loaded_entry, "list_omnigent_targets", {})
    assert result["agents"] == [{"id": "agent-claude", "name": "Claude"}]
    assert [s["id"] for s in result["sessions"]] == [ops.id]


async def test_disallowed_session_returns_an_error(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    private = omnigent.add_session(project_id="proj-private", title="Secrets")
    result = await _call(
        hass, loaded_entry, "ask_omnigent", {"target": private.id, "request": "hi"}
    )
    assert "Secrets" in result["error"]
    assert private.events == []


async def test_device_maps_to_its_satellite(
    hass: HomeAssistant,
    omnigent: FakeOmnigent,
    loaded_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    device = device_registry.async_get_or_create(
        config_entry_id=loaded_entry.entry_id, identifiers={("test", "kitchen")}
    )
    satellite = entity_registry.async_get_or_create(
        "assist_satellite", "test", "kitchen-sat", device_id=device.id
    )
    started = await _call(
        hass,
        loaded_entry,
        "ask_omnigent",
        {"target": "Claude", "request": "go", "wait_seconds": 0},
        device_id=device.id,
    )
    turn = loaded_entry.runtime_data.tracker.get_turn(started["handle"])
    assert turn is not None and turn.satellite_id == satellite.entity_id
