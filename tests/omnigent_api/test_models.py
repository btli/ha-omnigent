"""Model parsing tests."""

from custom_components.omnigent.omnigent_api.models import (
    Agent,
    Credentials,
    Host,
    Project,
    SessionInfo,
)


def test_credentials_round_trip_ignores_unrelated_keys() -> None:
    creds = Credentials(
        user_id="user-1",
        token="tok",
        expires_at=100.0,
        refresh_token="ref",
        refresh_expires_at=200.0,
    )
    stored = {"server_url": "https://omnigent.example.com", **creds.as_dict()}
    assert Credentials.from_dict(stored) == creds


def test_credentials_without_refresh_material() -> None:
    creds = Credentials.from_dict({"user_id": "user-1", "token": "tok", "expires_at": 5})
    assert creds.refresh_token is None
    assert creds.refresh_expires_at is None
    assert creds.expires_at == 5.0


def test_agent_host_project_parsing() -> None:
    assert Agent.from_json({"id": "a1", "name": "Claude", "description": None}) == Agent(
        id="a1", name="Claude", description=None
    )
    assert Host.from_json({"host_id": "h1", "name": "server-a", "status": "online"}).online
    offline = Host.from_json({"host_id": "h2", "status": "offline"})
    assert offline.name == "h2"
    assert not offline.online
    assert Project.from_json({"id": "p1", "name": "Ops"}) == Project(id="p1", name="Ops")


def test_session_info_pending_count_and_fallback() -> None:
    row = {
        "id": "s1",
        "status": "idle",
        "title": "T",
        "agent_id": "a1",
        "agent_name": "Claude",
        "project_id": "p1",
        "runner_online": True,
        "pending_elicitations_count": 2,
    }
    assert SessionInfo.from_json(row).pending_approvals == 2
    snapshot = {"id": "s2", "status": "waiting", "agent_id": "a1", "pending_elicitations": [{}]}
    info = SessionInfo.from_json(snapshot)
    assert info.pending_approvals == 1
    assert info.title is None
    assert info.runner_online is None
