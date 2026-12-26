"""Setup, refresh persistence and unload tests."""

from __future__ import annotations

import time

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import CONF_SERVER_URL, DOMAIN

from .fake_omnigent import FakeOmnigent


async def test_setup_and_unload(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED


async def test_refresh_is_saved_without_reload(
    hass: HomeAssistant, omnigent: FakeOmnigent, config_entry: MockConfigEntry
) -> None:
    data = dict(config_entry.data)
    data["expires_at"] = time.time() + 10
    hass.config_entries.async_update_entry(config_entry, data=data)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    runtime = config_entry.runtime_data
    assert omnigent.refresh_calls == 1
    assert config_entry.data["token"] != data["token"]
    assert config_entry.data["token"] in omnigent.valid_tokens

    await runtime.tokens.force_refresh(runtime.tokens.credentials.token)
    await hass.async_block_till_done()
    assert omnigent.refresh_calls == 2
    assert config_entry.data["token"] == runtime.tokens.credentials.token
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data is runtime  # saved without a reload


async def test_rejected_credentials_start_reauth(
    hass: HomeAssistant, omnigent: FakeOmnigent, config_entry: MockConfigEntry
) -> None:
    omnigent.expire_token(config_entry.data["token"])
    omnigent.reject_refresh = True
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_unreachable_server_retries(
    hass: HomeAssistant, omnigent: FakeOmnigent, socket_enabled: None
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_SERVER_URL: "http://127.0.0.1:9", **omnigent.issue_credentials("user-1")},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_removing_the_entry_deletes_the_tracker_store(
    hass: HomeAssistant,
    omnigent: FakeOmnigent,
    loaded_entry: MockConfigEntry,
    hass_storage: dict,
) -> None:
    await hass.services.async_call(
        DOMAIN, "start_session", {"agent": "claude"}, blocking=True, return_response=True
    )
    await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    key = f"{DOMAIN}.{loaded_entry.entry_id}.tracker"
    assert key in hass_storage

    await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
