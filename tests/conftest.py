"""Shared fixtures."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from typing import Any

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import (
    CONF_SERVER_URL,
    DEFAULT_OPTIONS,
    DOMAIN,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_PROJECTS,
)

from .fake_omnigent import FakeOmnigent


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture
async def hass(hass: HomeAssistant) -> HomeAssistant:
    """Set up the core integration, which the conversation dependency expects."""
    assert await async_setup_component(hass, "homeassistant", {})
    return hass


@pytest.fixture
async def omnigent(socket_enabled: None) -> AsyncIterator[FakeOmnigent]:
    fake = FakeOmnigent()
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
async def http_session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session


@pytest.fixture
def entry_options() -> dict[str, Any]:
    options = copy.deepcopy(DEFAULT_OPTIONS)
    options[OPT_AGENTS] = {
        "agent-claude": {
            "name": "Claude",
            "host_id": "host-1",
            "workspace": "/work",
            "permission_mode": "default",
            "harness": "claude-native",
        }
    }
    options[OPT_PROJECTS] = ["proj-ops"]
    options[OPT_HOME_PROJECT_ID] = "proj-home"
    return options


@pytest.fixture
def config_entry(
    hass: HomeAssistant, omnigent: FakeOmnigent, entry_options: dict[str, Any]
) -> MockConfigEntry:
    creds = omnigent.issue_credentials("user-1")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Omnigent (127.0.0.1)",
        unique_id=f"{omnigent.url}|user-1",
        data={CONF_SERVER_URL: omnigent.url, **creds},
        options=entry_options,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded_entry(hass: HomeAssistant, config_entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
