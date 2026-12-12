"""Policy allow/deny matrix."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.omnigent.policy import AgentLaunch, Policy, PolicyDenied

OPTIONS: dict[str, Any] = {
    "agents": {
        "agent-claude": {
            "name": "Claude",
            "host_id": "host-1",
            "workspace": "/work",
            "permission_mode": "plan",
        },
        "agent-risky": {
            "name": "Risky",
            "host_id": "host-1",
            "workspace": None,
            "permission_mode": "bypassPermissions",
        },
    },
    "projects": ["proj-ops"],
    "home_project_id": "proj-home",
}


def test_agent_launch_for_allowed_agent() -> None:
    assert Policy(OPTIONS).agent_launch("agent-claude") == AgentLaunch(
        agent_id="agent-claude",
        name="Claude",
        host_id="host-1",
        workspace="/work",
        permission_mode="plan",
    )


@pytest.mark.parametrize("agent_id", ["agent-codex", "agent-risky"])
def test_agent_launch_denied(agent_id: str) -> None:
    with pytest.raises(PolicyDenied):
        Policy(OPTIONS).agent_launch(agent_id)


def test_agent_launch_needs_home_project() -> None:
    with pytest.raises(PolicyDenied, match="options"):
        Policy({**OPTIONS, "home_project_id": None}).agent_launch("agent-claude")


def test_find_agent_by_id_or_name() -> None:
    policy = Policy(OPTIONS)
    assert policy.find_agent("agent-claude") == "agent-claude"
    assert policy.find_agent("  claude ") == "agent-claude"
    assert policy.find_agent("Codex") is None


@pytest.mark.parametrize(
    ("project_id", "created_here", "allowed"),
    [
        ("proj-home", True, True),
        ("proj-ops", False, True),
        ("proj-home", False, False),
        ("proj-private", False, False),
        (None, False, False),
    ],
)
def test_check_message(project_id: str | None, created_here: bool, allowed: bool) -> None:
    policy = Policy(OPTIONS)
    if allowed:
        policy.check_message(project_id=project_id, created_here=created_here, label="S")
    else:
        with pytest.raises(PolicyDenied, match="S"):
            policy.check_message(project_id=project_id, created_here=created_here, label="S")


def test_reachable_projects() -> None:
    assert Policy(OPTIONS).reachable_project_ids() == {"proj-ops", "proj-home"}
