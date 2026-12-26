"""Options: which agents and projects Home Assistant may use, and how."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.helpers import entity_registry as er
from homeassistant.config_entries import ConfigEntryState, ConfigFlowResult, OptionsFlow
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
    AGENT_HARNESS,
    AGENT_HOST,
    AGENT_NAME,
    AGENT_PERMISSION_MODE,
    AGENT_WORKSPACE,
    DEFAULT_HOME_PROJECT,
    DEFAULT_TRACK_LIMIT,
    DEFAULT_VOICE_WAIT,
    HARNESS_DEFAULT_MODES,
    HARNESS_PERMISSION_MODES,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_HOME_PROJECT_NAME,
    OPT_NOTIFY,
    OPT_PROJECTS,
    OPT_SATELLITES,
    OPT_TRACK_LIMIT,
    OPT_VOICE_WAIT,
    TRACK_LIMIT_MAX,
    TRACK_LIMIT_MIN,
    VOICE_WAIT_MAX,
    VOICE_WAIT_MIN,
)
from .omnigent_api import MANAGED_HOST, Agent, Host, OmnigentApiError, OmnigentClient


def _multi_select(options: list[SelectOptionDict]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.DROPDOWN)
    )


class OmnigentOptionsFlow(OptionsFlow):
    """Two steps: general settings, then launch settings for each selected agent."""

    def __init__(self) -> None:
        self._agents: dict[str, Agent] = {}
        self._hosts: list[Host] = []
        self._general: dict[str, Any] = {}
        self._agent_settings: dict[str, dict[str, Any]] = {}
        self._pending: list[str] = []

    @property
    def _client(self) -> OmnigentClient:
        client: OmnigentClient = self.config_entry.runtime_data.client
        return client

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        try:
            agents = await self._client.list_agents()
            projects = await self._client.list_projects()
            self._hosts = await self._client.list_hosts()
        except OmnigentApiError:
            return self.async_abort(reason="cannot_connect")
        agents = [agent for agent in agents if agent.harness in HARNESS_PERMISSION_MODES]
        self._agents = {agent.id: agent for agent in agents}
        options = self.config_entry.options
        errors: dict[str, str] = {}

        if user_input is not None:
            notify = str(user_input.get(OPT_NOTIFY) or "").strip().removeprefix("notify.")
            if notify and not self.hass.services.has_service("notify", notify):
                errors[OPT_NOTIFY] = "unknown_notify"
            else:
                selected = [a for a in user_input.get(OPT_AGENTS, []) if a in self._agents]
                previous = options.get(OPT_AGENTS) or {}
                self._agent_settings = {a: dict(previous[a]) for a in selected if a in previous}
                self._pending = selected
                self._general = {
                    OPT_PROJECTS: list(user_input.get(OPT_PROJECTS, [])),
                    OPT_HOME_PROJECT_NAME: str(user_input[OPT_HOME_PROJECT_NAME]).strip()
                    or DEFAULT_HOME_PROJECT,
                    OPT_VOICE_WAIT: int(user_input[OPT_VOICE_WAIT]),
                    OPT_TRACK_LIMIT: int(user_input[OPT_TRACK_LIMIT]),
                    OPT_NOTIFY: notify,
                    OPT_SATELLITES: list(user_input.get(OPT_SATELLITES, [])),
                }
                return await self.async_step_agent()

        project_ids = {project.id for project in projects}
        schema = vol.Schema(
            {
                vol.Optional(
                    OPT_AGENTS,
                    default=[a for a in options.get(OPT_AGENTS, {}) if a in self._agents],
                ): _multi_select([SelectOptionDict(value=a.id, label=a.name) for a in agents]),
                vol.Optional(
                    OPT_PROJECTS,
                    default=[p for p in options.get(OPT_PROJECTS, []) if p in project_ids],
                ): _multi_select([SelectOptionDict(value=p.id, label=p.name) for p in projects]),
                vol.Required(
                    OPT_HOME_PROJECT_NAME,
                    default=options.get(OPT_HOME_PROJECT_NAME, DEFAULT_HOME_PROJECT),
                ): TextSelector(),
                vol.Required(
                    OPT_VOICE_WAIT, default=options.get(OPT_VOICE_WAIT, DEFAULT_VOICE_WAIT)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=VOICE_WAIT_MIN,
                        max=VOICE_WAIT_MAX,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="s",
                    )
                ),
                vol.Required(
                    OPT_TRACK_LIMIT, default=options.get(OPT_TRACK_LIMIT, DEFAULT_TRACK_LIMIT)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=TRACK_LIMIT_MIN,
                        max=TRACK_LIMIT_MAX,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="min",
                    )
                ),
                vol.Optional(
                    OPT_NOTIFY, description={"suggested_value": options.get(OPT_NOTIFY) or None}
                ): TextSelector(),
                vol.Optional(OPT_SATELLITES, default=options.get(OPT_SATELLITES, [])): _multi_select([
                    SelectOptionDict(value=entity.entity_id, label=entity.name or entity.entity_id)
                    for entity in er.async_get(self.hass).entities.values()
                    if entity.domain == "assist_satellite" and not entity.disabled
                ]),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_agent(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            agent_id = self._pending[0]
            harness = self._agents[agent_id].harness
            mode = user_input.get(AGENT_PERMISSION_MODE)
            if mode not in HARNESS_PERMISSION_MODES.get(harness, ()):
                return self.async_abort(reason="unsupported_mode")
            self._pending.pop(0)
            self._agent_settings[agent_id] = {
                AGENT_HARNESS: harness,
                AGENT_NAME: self._agents[agent_id].name,
                AGENT_HOST: user_input[AGENT_HOST],
                AGENT_WORKSPACE: str(user_input.get(AGENT_WORKSPACE) or "").strip() or None,
                AGENT_PERMISSION_MODE: mode,
            }
        if not self._pending:
            return await self._async_finish()

        agent_id = self._pending[0]
        current = self._agent_settings.get(agent_id, {})
        host_options = [
            SelectOptionDict(value=h.host_id, label=h.name if h.online else f"{h.name} (offline)")
            for h in self._hosts
        ] + [SelectOptionDict(value=MANAGED_HOST, label="Managed sandbox")]
        harness = self._agents[agent_id].harness
        mode_options = [SelectOptionDict(value=mode, label=mode) for mode in HARNESS_PERMISSION_MODES[harness]]
        default_host = current.get(AGENT_HOST) or (
            self._hosts[0].host_id if self._hosts else MANAGED_HOST
        )
        schema = vol.Schema(
            {
                vol.Required(AGENT_HOST, default=default_host): SelectSelector(
                    SelectSelectorConfig(options=host_options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional(
                    AGENT_WORKSPACE, description={"suggested_value": current.get(AGENT_WORKSPACE)}
                ): TextSelector(),
                vol.Required(
                    AGENT_PERMISSION_MODE,
                    default=current.get(AGENT_PERMISSION_MODE) if current.get(AGENT_PERMISSION_MODE) in HARNESS_PERMISSION_MODES[harness] else HARNESS_DEFAULT_MODES[harness],
                ): SelectSelector(
                    SelectSelectorConfig(options=mode_options, mode=SelectSelectorMode.DROPDOWN)
                ),
            }
        )
        return self.async_show_form(
            step_id="agent",
            data_schema=schema,
            description_placeholders={"agent": self._agents[agent_id].name},
        )

    async def _async_finish(self) -> ConfigFlowResult:
        try:
            project = await self._client.ensure_project(self._general[OPT_HOME_PROJECT_NAME])
        except OmnigentApiError:
            return self.async_abort(reason="cannot_connect")
        return self.async_create_entry(
            data={
                **self._general,
                OPT_AGENTS: self._agent_settings,
                OPT_HOME_PROJECT_ID: project.id,
            }
        )
