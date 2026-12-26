"""Background announcement tests."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.omnigent.const import OPT_NOTIFY

from .fake_omnigent import FakeOmnigent, Reply


@pytest.fixture
def entry_options(entry_options: dict[str, Any]) -> dict[str, Any]:
    return {**copy.deepcopy(entry_options), OPT_NOTIFY: "phone"}


async def _background_turn(
    entry: MockConfigEntry, omnigent: FakeOmnigent, *, origin: str, satellite_id: str | None
) -> None:
    tracker = entry.runtime_data.tracker
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=["pong"], delay=0.1))
    handle = await tracker.start_turn(sid, "ping", origin=origin, satellite_id=satellite_id)
    assert not await handle.wait(0)
    assert await handle.wait(5)


async def test_voice_turn_announces_on_its_satellite(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    hass.states.async_set("assist_satellite.kitchen", "idle")
    announce = async_mock_service(hass, "assist_satellite", "announce")
    notify = async_mock_service(hass, "notify", "phone")
    await _background_turn(
        loaded_entry, omnigent, origin="voice", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [call.data["message"] for call in announce] == ["Claude: pong"]
    assert notify == []


async def test_without_a_satellite_it_notifies_with_the_link(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    notify = async_mock_service(hass, "notify", "phone")
    await _background_turn(loaded_entry, omnigent, origin="tool", satellite_id=None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(notify) == 1
    assert notify[0].data["message"].startswith("Claude: pong\n")
    assert f"{omnigent.url}/c/" in notify[0].data["message"]


async def test_action_turns_are_not_announced(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    notify = async_mock_service(hass, "notify", "phone")
    await _background_turn(loaded_entry, omnigent, origin="action", satellite_id=None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert notify == []


async def test_approval_is_notified(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    notify = async_mock_service(hass, "notify", "phone")
    loaded_entry.runtime_data.tracker.note_approval("sess-x", title="Deploys", message="Ship it?")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert notify[0].data["message"].startswith("Deploys needs your approval: Ship it?")
