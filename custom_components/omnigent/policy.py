"""The single place that decides what Home Assistant may reach in Omnigent."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .const import (
    AGENT_HOST,
    AGENT_NAME,
    AGENT_PERMISSION_MODE,
    AGENT_WORKSPACE,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_PROJECTS,
    PERMISSION_MODE_CHOICES,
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
        if mode in (None, ""):
            mode = None
        elif not (isinstance(mode, str) and mode in PERMISSION_MODE_CHOICES):
            raise PolicyDenied(
                f"{name} uses a permission mode that isn't allowed for Home Assistant; "
                "pick another in the options."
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

    def check_message(self, *, project_id: str | None, created_here: bool, label: str) -> None:
        if created_here:
            return
        if project_id is not None and project_id in self._projects:
            return
        raise PolicyDenied(f'Home Assistant isn\'t allowed to message "{label}".')

    def reachable_project_ids(self) -> set[str]:
        ids = set(self._projects)
        if self.home_project_id:
            ids.add(self.home_project_id)
        return ids
