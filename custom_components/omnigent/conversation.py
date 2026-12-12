"""Omnigent as an Assist conversation agent, one entity per subentry."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, Literal

import voluptuous as vol
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigSubentry, ConfigSubentryFlow, SubentryFlowResult
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    AGENT_NAME,
    DEFAULT_IDLE_MINUTES,
    DEFAULT_VOICE_WAIT,
    DOMAIN,
    OPT_AGENTS,
    OPT_VOICE_WAIT,
    SUB_AGENT_ID,
    SUB_ALLOWED_USERS,
    SUB_IDLE_MINUTES,
    SUBENTRY_CONVERSATION,
)
from .error_map import spoken_error
from .omnigent_api import AuthExpired, HostOffline, NotFound, OmnigentApiError
from .policy import PolicyDenied
from .session_tracker import SessionTracker, TurnHandle
from .text import failure_reply, holding_reply

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

PARALLEL_UPDATES = 0
CONF_NAME = "name"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OmnigentConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_CONVERSATION:
            continue
        async_add_entities(
            [OmnigentConversationEntity(entry, subentry)], config_subentry_id=subentry.subentry_id
        )


async def _deltas(
    handle: TurnHandle, wait: float
) -> AsyncIterator[conversation.AssistantContentDeltaDict]:
    yield {"role": "assistant"}
    got_text = False
    async for piece in handle.iter_text(wait):
        got_text = True
        yield {"content": piece}
    state = handle.state
    if not state.done:
        yield {"content": ("\n\n" if got_text else "") + holding_reply(state.agent_name)}
    elif state.status != "completed":
        yield {"content": failure_reply(state.agent_name, state.status, state.error)}
    elif not got_text:
        yield {"content": "Done."}


class OmnigentConversationEntity(conversation.ConversationEntity):
    """Sends each Assist utterance to one Omnigent agent."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supports_streaming = True

    def __init__(self, entry: OmnigentConfigEntry, subentry: ConfigSubentry) -> None:
        self._entry = entry
        self._subentry = subentry
        self._attr_unique_id = subentry.subentry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="Omnigent",
            model="Conversation agent",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        allowed = self._subentry.data.get(SUB_ALLOWED_USERS) or []
        user_id = user_input.context.user_id
        if allowed and user_id is not None and user_id not in allowed:
            return self._reply(
                user_input, chat_log, "You aren't allowed to use this Omnigent agent."
            )
        tracker = self._entry.runtime_data.tracker
        try:
            handle = await self._start_turn(tracker, user_input, chat_log)
        except (PolicyDenied, OmnigentApiError) as err:
            if isinstance(err, AuthExpired):
                self._entry.async_start_reauth(self.hass)
            return self._reply(user_input, chat_log, spoken_error(err))
        wait = float(self._entry.options.get(OPT_VOICE_WAIT, DEFAULT_VOICE_WAIT))
        async for _content in chat_log.async_add_delta_content_stream(
            self.entity_id, _deltas(handle, wait)
        ):
            pass
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    async def _start_turn(
        self,
        tracker: SessionTracker,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> TurnHandle:
        data = self._subentry.data
        agent_id = str(data[SUB_AGENT_ID])
        tracker.policy.agent_launch(agent_id)  # refuse even when a session already exists
        idle_seconds = 60 * float(data.get(SUB_IDLE_MINUTES, DEFAULT_IDLE_MINUTES))
        for attempt in (1, 2):
            session_id = await tracker.session_for_conversation(
                conversation_id=chat_log.conversation_id,
                scope=f"{self._subentry.subentry_id}:{user_input.context.user_id or 'voice'}",
                agent_id=agent_id,
                idle_seconds=idle_seconds,
            )
            try:
                return await tracker.start_turn(
                    session_id,
                    user_input.text,
                    origin="voice",
                    satellite_id=user_input.satellite_id,
                )
            except NotFound, HostOffline:
                tracker.forget_session(session_id)
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def _reply(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        text: str,
    ) -> conversation.ConversationResult:
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=text)
        )
        return conversation.async_get_result_from_chat_log(user_input, chat_log)


class ConversationSubentryFlow(ConfigSubentryFlow):
    """Add or change an Omnigent conversation agent."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("user", user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        return await self._form(
            "reconfigure", user_input, {**subentry.data, CONF_NAME: subentry.title}
        )

    async def _form(
        self, step_id: str, user_input: dict[str, Any] | None, current: dict[str, Any]
    ) -> SubentryFlowResult:
        entry = self._get_entry()
        agents = {
            agent_id: str(cfg.get(AGENT_NAME) or agent_id)
            for agent_id, cfg in (entry.options.get(OPT_AGENTS) or {}).items()
        }
        if not agents:
            return self.async_abort(reason="no_agents")
        if user_input is not None:
            data = {
                SUB_AGENT_ID: user_input[SUB_AGENT_ID],
                SUB_IDLE_MINUTES: int(user_input[SUB_IDLE_MINUTES]),
                SUB_ALLOWED_USERS: list(user_input.get(SUB_ALLOWED_USERS, [])),
            }
            title = str(user_input[CONF_NAME]).strip() or agents[data[SUB_AGENT_ID]]
            if step_id == "reconfigure":
                return self.async_update_and_abort(
                    entry, self._get_reconfigure_subentry(), data=data, title=title
                )
            return self.async_create_entry(title=title, data=data)

        users = [
            user
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=current.get(CONF_NAME, "Omnigent")): TextSelector(),
                vol.Required(
                    SUB_AGENT_ID, default=current.get(SUB_AGENT_ID, next(iter(agents)))
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[SelectOptionDict(value=a, label=n) for a, n in agents.items()],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    SUB_IDLE_MINUTES, default=current.get(SUB_IDLE_MINUTES, DEFAULT_IDLE_MINUTES)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=5,
                        max=1440,
                        step=5,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="min",
                    )
                ),
                vol.Optional(
                    SUB_ALLOWED_USERS, default=current.get(SUB_ALLOWED_USERS, [])
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[SelectOptionDict(value=u.id, label=u.name or u.id) for u in users],
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema)
