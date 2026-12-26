"""The single place that decides what Home Assistant may reach in Omnigent."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import (
    AGENT_HARNESS,
    AGENT_HOST,
    AGENT_NAME,
    AGENT_PERMISSION_MODE,
    AGENT_WORKSPACE,
    HARNESS_PERMISSION_MODES,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_PROJECTS,
    OPT_SATELLITES,
)
from .omnigent_api import MANAGED_HOST


class PolicyDenied(Exception):
    """Home Assistant isn't allowed to do this. The message is safe to show or speak."""


@dataclass(frozen=True, slots=True)
class AgentLaunch:
    agent_id: str
    name: str
    host_id: str
    workspace: str | None
    permission_mode: str | None


class Policy:
    """Built from the entry's options; a new one is made on every reload."""

    def __init__(self, options: Mapping[str, Any]) -> None:
        self._agents: dict[str, Mapping[str, Any]] = dict(options.get(OPT_AGENTS) or {})
        self._projects = frozenset(options.get(OPT_PROJECTS) or [])
        self._satellites = frozenset(options.get(OPT_SATELLITES) or [])
        home = options.get(OPT_HOME_PROJECT_ID)
        self.home_project_id: str | None = home if isinstance(home, str) and home else None

    @property
    def allowed_agents(self) -> dict[str, str]:
        return {
            agent_id: str(cfg.get(AGENT_NAME) or agent_id) for agent_id, cfg in self._agents.items()
        }

    def find_agent(self, name_or_id: str) -> str | None:
        wanted = name_or_id.strip().casefold()
        for agent_id, name in self.allowed_agents.items():
            if wanted in (agent_id.casefold(), name.casefold()):
                return agent_id
        return None

    def agent_launch(self, agent_id: str) -> AgentLaunch:
        cfg = self._agents.get(agent_id)
        if cfg is None:
            raise PolicyDenied(f"The agent {agent_id} isn't allowed for Home Assistant.")
        name = str(cfg.get(AGENT_NAME) or agent_id)
        mode = cfg.get(AGENT_PERMISSION_MODE)
        harness = cfg.get(AGENT_HARNESS)
        if not isinstance(harness, str) or mode not in HARNESS_PERMISSION_MODES.get(harness, ()):
            raise PolicyDenied(
                f"{name} needs an explicit supported harness and permission mode; "
                "save its launch settings in the integration options."
            )
        if self.home_project_id is None:
            raise PolicyDenied(
                "Open the Omnigent integration options and save them to set up its project."
            )
        return AgentLaunch(
            agent_id=agent_id,
            name=name,
            host_id=str(cfg.get(AGENT_HOST) or MANAGED_HOST),
            workspace=cfg.get(AGENT_WORKSPACE) or None,
            permission_mode=mode,
        )

    def check_message(
        self, *, project_id: str | None, created_here: bool, label: str,
        agent_id: str | None = None, harness: str | None = None,
        permission_mode: str | None = None,
    ) -> None:
        if harness not in HARNESS_PERMISSION_MODES or permission_mode not in HARNESS_PERMISSION_MODES[harness]:
            raise PolicyDenied(f'Home Assistant cannot verify a supported permission mode for "{label}".')
        if created_here and project_id == self.home_project_id and agent_id in self._agents:
            self.agent_launch(agent_id)
            return
        if project_id is not None and project_id in self._projects:
            return
        raise PolicyDenied(f'Home Assistant isn\'t allowed to message "{label}".')

    async def async_check_caller(
        self, hass: HomeAssistant, context: Context | None, *,
        surface: str, satellite_id: str | None = None,
    ) -> str:
        """Authenticate each surface; absent identity is trusted only for HA actions."""
        user_id = context.user_id if context else None
        if user_id:
            user = await hass.auth.async_get_user(user_id)
            if user is None or not user.is_active or not user.is_admin:
                raise PolicyDenied("Only Home Assistant administrators may use this Omnigent account.")
        if satellite_id:
            entity = er.async_get(hass).async_get(satellite_id)
            if satellite_id not in self._satellites or entity is None or entity.domain != "assist_satellite" or entity.disabled:
                raise PolicyDenied("This satellite isn't allowed to use Omnigent.")
            return f"satellite:{satellite_id}"
        if user_id:
            return f"user:{user_id}"
        if surface == "action":
            return "automation"
        raise PolicyDenied("Omnigent needs an administrator or an explicitly allowed voice satellite.")

    async def async_check_principal(self, hass: HomeAssistant, principal: str) -> None:
        """Revalidate a stored caller before restoring or delivering its work."""
        if principal == "automation":
            return
        if principal.startswith("user:"):
            await self.async_check_caller(hass, Context(user_id=principal[5:]), surface="result")
            return
        if principal.startswith("satellite:"):
            await self.async_check_caller(hass, None, surface="result", satellite_id=principal[10:])
            return
        raise PolicyDenied("This request has no verified caller; start a new request.")

    def reachable_project_ids(self) -> set[str]:
        ids = set(self._projects)
        if self.home_project_id:
            ids.add(self.home_project_id)
        return ids
