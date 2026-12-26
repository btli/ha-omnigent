"""Coordinator and entity tests."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.omnigent.const import COORDINATOR_INTERVAL_SECONDS, DOMAIN

from .fake_omnigent import FakeOmnigent, Reply


def _entity(hass: HomeAssistant, platform: str, entry: MockConfigEntry, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{key}")
    assert entity_id is not None
    return entity_id


async def test_pending_approvals_from_poll(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    coordinator = loaded_entry.runtime_data.coordinator
    ops = omnigent.add_session(project_id="proj-ops", title="Deploys")
    omnigent.add_session(project_id="proj-private").pending_approvals = 1
    ops.pending_approvals = 1
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    pending = hass.states.get(_entity(hass, "sensor", loaded_entry, "pending_approvals"))
    assert pending.state == "1"
    assert pending.attributes["sessions"] == [
        {"session_id": ops.id, "title": "Deploys", "url": f"{omnigent.url}/c/{ops.id}"}
    ]
    activity = hass.states.get(_entity(hass, "event", loaded_entry, "activity"))
    assert activity.attributes["event_type"] == "approval_needed"

    ops.pending_approvals = 0
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(_entity(hass, "sensor", loaded_entry, "pending_approvals")).state == "0"


async def test_active_turns_and_finish_event(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"], delay=0.2)
    await hass.services.async_call(
        DOMAIN,
        "send_message",
        {"agent": "Claude", "message": "go"},
        blocking=True,
        return_response=True,
    )
    active = _entity(hass, "sensor", loaded_entry, "active_turns")
    assert hass.states.get(active).state == "1"
    await asyncio.sleep(0.5)
    await hass.async_block_till_done()
    assert hass.states.get(active).state == "0"
    activity = hass.states.get(_entity(hass, "event", loaded_entry, "activity"))
    assert activity.attributes["event_type"] == "turn_finished"
    assert activity.attributes["summary"] == "ok"


async def test_connected_follows_the_poll(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    connected = _entity(hass, "binary_sensor", loaded_entry, "connected")
    assert hass.states.get(connected).state == STATE_ON
    omnigent.next_status = (500, {})
    await loaded_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(connected).state == STATE_OFF


async def test_polling_continues_without_the_connected_entity(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    er.async_get(hass).async_remove(_entity(hass, "binary_sensor", loaded_entry, "connected"))
    await hass.async_block_till_done()
    ops = omnigent.add_session(project_id="proj-ops", title="Deploys")
    ops.pending_approvals = 1

    future = dt_util.utcnow() + timedelta(seconds=COORDINATOR_INTERVAL_SECONDS + 1)
    async_fire_time_changed(hass, future)
    await asyncio.sleep(0.3)  # the poll goes over a real socket
    await hass.async_block_till_done()

    assert ops.id in loaded_entry.runtime_data.tracker.approvals
    assert hass.states.get(_entity(hass, "sensor", loaded_entry, "pending_approvals")).state == "1"
