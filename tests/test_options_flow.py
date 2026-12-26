"""Options flow tests."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.omnigent.const import (
    AGENT_DEFAULT_MODE,
    AGENT_HOST,
    AGENT_PERMISSION_MODE,
    AGENT_WORKSPACE,
    APPROVAL_SKIPPING_MODES,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_HOME_PROJECT_NAME,
    OPT_NOTIFY,
    OPT_PROJECTS,
    OPT_TRACK_LIMIT,
    OPT_VOICE_WAIT,
)

from .fake_omnigent import FakeOmnigent

GENERAL = {
    OPT_AGENTS: ["agent-codex"],
    OPT_PROJECTS: ["proj-ops"],
    OPT_HOME_PROJECT_NAME: "Garage",
    OPT_VOICE_WAIT: 10,
    OPT_TRACK_LIMIT: 45,
}


def _field(result: dict, name: str):
    return next(value for key, value in result["data_schema"].schema.items() if str(key) == name)


async def test_sets_agents_projects_and_creates_home_project(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(result["flow_id"], GENERAL)
    assert result["step_id"] == "agent"
    assert result["description_placeholders"] == {"agent": "Codex"}

    modes = [option["value"] for option in _field(result, AGENT_PERMISSION_MODE).config["options"]]
    assert AGENT_DEFAULT_MODE in modes
    assert not APPROVAL_SKIPPING_MODES & set(modes)
    assert "auto" not in modes

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {AGENT_HOST: "host-1", AGENT_WORKSPACE: " /srv/garage ", AGENT_PERMISSION_MODE: "plan"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    options = loaded_entry.options
    assert options[OPT_AGENTS] == {
        "agent-codex": {
            "name": "Codex",
            "host_id": "host-1",
            "workspace": "/srv/garage",
            "permission_mode": "plan",
        }
    }
    garage = next(p for p in omnigent.projects if p["name"] == "Garage")
    assert options[OPT_HOME_PROJECT_ID] == garage["id"]
    assert options[OPT_PROJECTS] == ["proj-ops"]
    assert (options[OPT_VOICE_WAIT], options[OPT_TRACK_LIMIT]) == (10, 45)


async def test_existing_home_project_and_agent_default_mode(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**GENERAL, OPT_AGENTS: ["agent-claude"], OPT_HOME_PROJECT_NAME: "home assistant"},
    )
    assert _field(result, AGENT_HOST).config["options"][-1]["value"] == "managed"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {AGENT_HOST: "managed", AGENT_PERMISSION_MODE: AGENT_DEFAULT_MODE}
    )
    await hass.async_block_till_done()
    agent = loaded_entry.options[OPT_AGENTS]["agent-claude"]
    assert agent == {
        "name": "Claude",
        "host_id": "managed",
        "workspace": None,
        "permission_mode": None,
    }
    assert loaded_entry.options[OPT_HOME_PROJECT_ID] == "proj-home"


async def test_unknown_notify_service(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**GENERAL, OPT_NOTIFY: "nope"}
    )
    assert result["errors"] == {OPT_NOTIFY: "unknown_notify"}

    async_mock_service(hass, "notify", "phone")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**GENERAL, OPT_NOTIFY: "notify.phone"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {AGENT_HOST: "host-1", AGENT_PERMISSION_MODE: AGENT_DEFAULT_MODE}
    )
    await hass.async_block_till_done()
    assert loaded_entry.options[OPT_NOTIFY] == "phone"


async def test_aborts_when_the_entry_is_not_loaded(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_loaded"
