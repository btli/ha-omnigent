"""LLM API "Omnigent": tools any LLM conversation agent can use."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import chat_session, llm
from homeassistant.helpers import entity_registry as er
from homeassistant.util.json import JsonObjectType

from .const import DEFAULT_IDLE_MINUTES, LLM_REPLY_LIMIT
from .error_map import spoken_error
from .omnigent_api import AuthExpired, OmnigentApiError
from .policy import PolicyDenied
from .text import holding_reply

if TYPE_CHECKING:
    from . import OmnigentConfigEntry
    from .session_tracker import SessionTracker

API_PROMPT = (
    "Omnigent runs software agents on the user's computers. Use these tools only when the user "
    "asks for work done by an Omnigent agent, such as coding, research or operations. They "
    "cannot control the home. Long requests keep running after you reply; say it has started."
)
MAX_TOOL_WAIT = 8


def satellite_for_device(hass: HomeAssistant, device_id: str | None) -> str | None:
    if device_id is None:
        return None
    for entity in er.async_entries_for_device(er.async_get(hass), device_id):
        if entity.domain == "assist_satellite":
            return entity.entity_id
    return None


class _OmnigentTool(llm.Tool):
    def __init__(self, entry: OmnigentConfigEntry) -> None:
        self._entry = entry

    @property
    def _tracker(self) -> SessionTracker:
        return self._entry.runtime_data.tracker

    async def _caller(self, hass: HomeAssistant, context: llm.LLMContext) -> str:
        return await self._tracker.policy.async_check_caller(hass, context.context, surface="tool", satellite_id=satellite_for_device(hass, context.device_id))

    async def _guard(
        self, hass: HomeAssistant, work: Callable[[], Awaitable[JsonObjectType]]
    ) -> JsonObjectType:
        try:
            return await work()
        except (PolicyDenied, OmnigentApiError) as err:
            if isinstance(err, AuthExpired):
                self._entry.async_start_reauth(hass)
            return {"error": spoken_error(err)}


class ListTargetsTool(_OmnigentTool):
    name = "list_omnigent_targets"
    description = (
        "List the Omnigent agents and sessions Home Assistant may use. Does not control the home."
    )
    parameters = vol.Schema({})

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> JsonObjectType:
        async def work() -> JsonObjectType:
            tracker = self._tracker
            await self._caller(hass, llm_context)
            client = self._entry.runtime_data.client
            sessions = []
            for project_id in sorted(tracker.policy.reachable_project_ids()):
                for info in await client.list_sessions(project_id, limit=10):
                    try:
                        tracker.check_session(info)
                    except PolicyDenied:
                        continue
                    sessions.append({"id": info.id, "title": info.title, "status": info.status})
            agents = [{"id": a, "name": n} for a, n in tracker.policy.allowed_agents.items()]
            return {"agents": agents, "sessions": sessions}

        return await self._guard(hass, work)


class AskTool(_OmnigentTool):
    name = "ask_omnigent"
    description = (
        "Send a request to an Omnigent agent (by agent name) or session (by session id). "
        "Returns the reply, or a handle if it is still running. Does not control the home."
    )
    parameters = vol.Schema(
        {
            vol.Required("target"): str,
            vol.Required("request"): str,
            vol.Optional("wait_seconds", default=MAX_TOOL_WAIT): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=MAX_TOOL_WAIT)
            ),
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> JsonObjectType:
        args = tool_input.tool_args

        async def work() -> JsonObjectType:
            tracker = self._tracker
            principal = await self._caller(hass, llm_context)
            agent_id = tracker.policy.find_agent(args["target"])
            session = chat_session.current_session.get()
            handle = tracker.begin_turn(args["request"], origin="tool", principal=principal,
                agent_id=agent_id, session_id=None if agent_id else str(args["target"]),
                conversation_id=session.conversation_id if session else None,
                scope=f"llm:{agent_id}:{principal}", idle_seconds=DEFAULT_IDLE_MINUTES * 60,
                satellite_id=satellite_for_device(hass, llm_context.device_id))
            state = handle.state
            if await handle.wait(args.get("wait_seconds", MAX_TOOL_WAIT)):
                return {
                    "status": state.status,
                    "reply": state.text[:LLM_REPLY_LIMIT],
                    "error": state.error,
                    "handle": state.handle,
                }
            return {
                "status": state.status,
                "handle": state.handle,
                "message": holding_reply(state.agent_name),
            }

        return await self._guard(hass, work)


class StatusTool(_OmnigentTool):
    name = "get_omnigent_status"
    description = (
        "Get the status and latest reply of a request started with ask_omnigent. "
        "Does not control the home."
    )
    parameters = vol.Schema({vol.Required("handle"): str})

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> JsonObjectType:
        async def work() -> JsonObjectType:
            principal = await self._caller(hass, llm_context)
            state = await self._tracker.read_turn(tool_input.tool_args["handle"], principal)
            if state is None:
                return {"error": "Unknown handle; it may have expired."}
            return {"status": state.status, "reply": state.text[:LLM_REPLY_LIMIT] if state.done else None,
                    "pending_approvals": int(state.session_id in self._tracker.approvals)}
        return await self._guard(hass, work)


@dataclass(slots=True, kw_only=True)
class OmnigentLLMApi(llm.API):
    entry: OmnigentConfigEntry

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        return llm.APIInstance(
            api=self,
            api_prompt=API_PROMPT,
            llm_context=llm_context,
            tools=[ListTargetsTool(self.entry), AskTool(self.entry), StatusTool(self.entry)],
        )
