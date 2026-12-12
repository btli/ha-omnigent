"""Conversation agent tests."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import (
    CONF_SERVER_URL,
    DOMAIN,
    OPT_AGENTS,
    OPT_VOICE_WAIT,
    SUB_AGENT_ID,
    SUB_ALLOWED_USERS,
    SUB_IDLE_MINUTES,
    SUBENTRY_CONVERSATION,
)
from custom_components.omnigent.text import holding_reply

from .fake_omnigent import FakeOmnigent, Reply


@pytest.fixture
def allowed_users() -> list[str]:
    return []


@pytest.fixture
def config_entry(
    hass: HomeAssistant,
    omnigent: FakeOmnigent,
    entry_options: dict[str, Any],
    allowed_users: list[str],
) -> MockConfigEntry:
    options = {**copy.deepcopy(entry_options), OPT_VOICE_WAIT: 1}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Omnigent (127.0.0.1)",
        unique_id=f"{omnigent.url}|user-1",
        data={CONF_SERVER_URL: omnigent.url, **omnigent.issue_credentials("user-1")},
        options=options,
        subentries_data=[
            ConfigSubentryData(
                data={
                    SUB_AGENT_ID: "agent-claude",
                    SUB_IDLE_MINUTES: 60,
                    SUB_ALLOWED_USERS: allowed_users,
                },
                subentry_type=SUBENTRY_CONVERSATION,
                title="House agent",
                unique_id=None,
            )
        ],
    )
    entry.add_to_hass(hass)
    return entry


def _agent_entity(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    subentry_id = next(iter(entry.subentries))
    entity_id = er.async_get(hass).async_get_entity_id("conversation", DOMAIN, subentry_id)
    assert entity_id is not None
    return entity_id


async def _ask(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    text: str,
    conversation_id: str | None = None,
    context: Context | None = None,
) -> conversation.ConversationResult:
    return await conversation.async_converse(
        hass, text, conversation_id, context or Context(), agent_id=_agent_entity(hass, entry)
    )


def _speech(result: conversation.ConversationResult) -> str:
    return result.response.speech["plain"]["speech"]


async def test_inline_reply(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["po", "ng"])
    result = await _ask(hass, loaded_entry, "ping")
    assert _speech(result) == "pong"
    assert omnigent.created_payloads[-1]["project_id"] == "proj-home"


async def test_holding_reply_when_slow(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=[], final="done later", delay=3)
    result = await _ask(hass, loaded_entry, "big job")
    assert _speech(result) == holding_reply("Claude")


async def test_same_conversation_reuses_the_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    first = await _ask(hass, loaded_entry, "one")
    await _ask(hass, loaded_entry, "two", conversation_id=first.conversation_id)
    assert len(omnigent.created_payloads) == 1


async def test_different_users_do_not_share_a_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    await _ask(hass, loaded_entry, "one", context=Context(user_id="user-a"))
    await _ask(hass, loaded_entry, "two", context=Context(user_id="user-b"))
    assert len(omnigent.created_payloads) == 2
    await _ask(hass, loaded_entry, "three", context=Context(user_id="user-a"))
    assert len(omnigent.created_payloads) == 2


async def test_voice_requests_share_the_recent_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    await _ask(hass, loaded_entry, "one")
    await _ask(hass, loaded_entry, "two")
    assert len(omnigent.created_payloads) == 1


async def test_deleted_session_is_replaced_once(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    first = await _ask(hass, loaded_entry, "one")
    omnigent.sessions.clear()
    second = await _ask(hass, loaded_entry, "two", conversation_id=first.conversation_id)
    assert _speech(second) == "ok"
    assert len(omnigent.created_payloads) == 2


async def test_agent_removed_from_allowlist_is_refused(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    first = await _ask(hass, loaded_entry, "one")
    hass.config_entries.async_update_entry(
        loaded_entry, options={**loaded_entry.options, OPT_AGENTS: {}}
    )
    await hass.async_block_till_done()
    result = await _ask(hass, loaded_entry, "two", conversation_id=first.conversation_id)
    assert "isn't allowed" in _speech(result)


@pytest.mark.parametrize("allowed_users", [["user-allowed"]])
async def test_allowed_users_apply_to_chat_not_voice(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    refused = await _ask(hass, loaded_entry, "hi", context=Context(user_id="someone-else"))
    assert "aren't allowed" in _speech(refused)
    voice = await _ask(hass, loaded_entry, "hi", context=Context())
    assert _speech(voice) == "ok"


async def test_subentry_flow_creates_agent(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.subentries.async_init(
        (loaded_entry.entry_id, SUBENTRY_CONVERSATION), context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"name": "Garage helper", SUB_AGENT_ID: "agent-claude", SUB_IDLE_MINUTES: 30},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    created = [s for s in loaded_entry.subentries.values() if s.title == "Garage helper"]
    assert created[0].data == {
        SUB_AGENT_ID: "agent-claude",
        SUB_IDLE_MINUTES: 30,
        SUB_ALLOWED_USERS: [],
    }


async def test_subentry_flow_needs_an_allowed_agent(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        loaded_entry, options={**loaded_entry.options, OPT_AGENTS: {}}
    )
    await hass.async_block_till_done()
    result = await hass.config_entries.subentries.async_init(
        (loaded_entry.entry_id, SUBENTRY_CONVERSATION), context={"source": "user"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_agents"
