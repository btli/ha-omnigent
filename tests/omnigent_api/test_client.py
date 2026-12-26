"""REST client tests against the fake server."""

from __future__ import annotations

import aiohttp
import pytest

from custom_components.omnigent.omnigent_api.auth import TokenSource
from custom_components.omnigent.omnigent_api.client import OmnigentClient
from custom_components.omnigent.omnigent_api.errors import AuthExpired, NotFound, RateLimited
from custom_components.omnigent.omnigent_api.models import MANAGED_HOST, Credentials

from ..fake_omnigent import FakeOmnigent


@pytest.fixture
def client(omnigent: FakeOmnigent, http_session: aiohttp.ClientSession) -> OmnigentClient:
    creds = Credentials.from_dict(omnigent.issue_credentials("user-1"))
    return OmnigentClient(
        http_session, omnigent.url, TokenSource(http_session, omnigent.url, creds)
    )


async def test_retries_once_after_401(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    omnigent.expire_token(client._tokens.credentials.token)
    assert (await client.get_me())["user_id"] == "user-1"
    assert omnigent.refresh_calls == 1


async def test_second_401_raises_auth_expired(
    omnigent: FakeOmnigent, client: OmnigentClient
) -> None:
    omnigent.deny_all = True
    with pytest.raises(AuthExpired):
        await client.get_me()


async def test_error_mapping(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    with pytest.raises(NotFound):
        await client.get_session("missing")
    omnigent.next_status = (429, {"Retry-After": "7"})
    with pytest.raises(RateLimited) as err:
        await client.list_projects()
    assert err.value.retry_after == 7.0


async def test_list_agents_paginates(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    omnigent.agent_page_size = 1
    agents = await client.list_agents()
    assert [a.id for a in agents] == ["agent-claude", "agent-codex"]


async def test_hosts_and_projects(client: OmnigentClient) -> None:
    hosts = await client.list_hosts()
    assert [(h.host_id, h.online) for h in hosts] == [("host-1", True), ("host-2", False)]
    assert (await client.ensure_project("home assistant")).id == "proj-home"
    created = await client.ensure_project("Garage")
    assert created.name == "Garage"
    assert created.id.startswith("proj-")


async def test_create_session_payload(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    sid = await client.create_session(
        agent_id="agent-claude",
        host_id="host-1",
        workspace="/work",
        project_id="proj-home",
        permission_mode="plan",
        title="Home Assistant: Claude",
        labels={"ha_omnigent.entry_id": "entry-1"},
    )
    assert sid in omnigent.sessions
    assert omnigent.created_payloads[-1] == {
        "agent_id": "agent-claude",
        "project_id": "proj-home",
        "labels": {"ha_omnigent.entry_id": "entry-1"},
        "host_id": "host-1",
        "workspace": "/work",
        "permission_mode": "plan",
        "title": "Home Assistant: Claude",
    }
    await client.create_session(
        agent_id="agent-claude",
        host_id=MANAGED_HOST,
        workspace=None,
        project_id="proj-home",
        permission_mode=None,
        title=None,
        labels={},
    )
    payload = omnigent.created_payloads[-1]
    assert payload["host_type"] == "managed"
    assert "host_id" not in payload
    assert "permission_mode" not in payload


async def test_send_message_and_interrupt(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    session = omnigent.add_session(project_id="proj-ops")
    item_id = await client.send_message(session.id, "hello")
    assert item_id == session.items[-1]["id"]
    assert session.events[-1] == {
        "type": "message",
        "data": {"role": "user", "content": [{"type": "input_text", "text": "hello"}]},
    }
    await client.interrupt(session.id)
    assert session.events[-1] == {"type": "interrupt"}


async def test_get_and_list_sessions(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    ops = omnigent.add_session(project_id="proj-ops", title="Deploys")
    omnigent.add_session(project_id="proj-private")
    ops.pending_approvals = 1
    info = await client.get_session(ops.id)
    assert (info.title, info.project_id, info.runner_online) == ("Deploys", "proj-ops", True)
    rows = await client.list_sessions("proj-ops")
    assert [(r.id, r.pending_approvals) for r in rows] == [(ops.id, 1)]


async def test_latest_assistant_text(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    session = omnigent.add_session(project_id="proj-ops")
    omnigent.add_assistant_item(session.id, "old answer")
    first = await client.send_message(session.id, "question")
    assert await client.latest_assistant_text(session.id, after_item_id=first) is None
    omnigent.add_assistant_item(session.id, "new answer")
    assert await client.latest_assistant_text(session.id, after_item_id=first) == "new answer"
    assert await client.latest_assistant_text(session.id) == "new answer"


def test_session_url(client: OmnigentClient) -> None:
    assert client.session_url("sess 1") == f"{client.server_url}/c/sess%201"


async def test_stream_events_yields_parsed_events(
    omnigent: FakeOmnigent, client: OmnigentClient
) -> None:
    import asyncio

    from custom_components.omnigent.omnigent_api.sse import TextDelta, TurnFinished

    session = omnigent.add_session(project_id="proj-ops")
    connected = asyncio.Event()
    received: list[object] = []

    async def consume() -> None:
        async for event in client.stream_events(session.id, on_connected=connected.set):
            received.append(event)

    task = asyncio.create_task(consume())
    await asyncio.wait_for(connected.wait(), 5)
    omnigent.emit(session.id, "response.output_text.delta", {"delta": "po"})
    omnigent.emit(session.id, "response.completed", {"response": {"output": []}})
    omnigent.end_streams(session.id)
    await asyncio.wait_for(task, 5)
    assert received == [TextDelta("po"), TurnFinished("completed", None)]


async def test_stream_refreshes_and_reconnects_after_401(
    omnigent: FakeOmnigent, client: OmnigentClient
) -> None:
    import asyncio

    from custom_components.omnigent.omnigent_api.sse import TextDelta

    session = omnigent.add_session(project_id="proj-ops")
    omnigent.expire_token(client._tokens.credentials.token)
    connected = asyncio.Event()
    received: list[object] = []

    async def consume() -> None:
        async for event in client.stream_events(session.id, on_connected=connected.set):
            received.append(event)

    task = asyncio.create_task(consume())
    await asyncio.wait_for(connected.wait(), 5)
    omnigent.emit(session.id, "response.output_text.delta", {"delta": "hi"})
    omnigent.end_streams(session.id)
    await asyncio.wait_for(task, 5)
    assert omnigent.refresh_calls == 1
    assert received == [TextDelta("hi")]


async def test_stream_second_401_raises_auth_expired(
    omnigent: FakeOmnigent, client: OmnigentClient
) -> None:
    session = omnigent.add_session(project_id="proj-ops")
    omnigent.deny_all = True
    with pytest.raises(AuthExpired):
        async for _ in client.stream_events(session.id):
            pass


async def test_ensure_project_finds_project_on_second_page(
    omnigent: FakeOmnigent, client: OmnigentClient
) -> None:
    omnigent.projects[:0] = [
        {"id": f"proj-fill-{i}", "name": f"Filler {i}", "created_at": 1} for i in range(100)
    ]
    count = len(omnigent.projects)
    assert (await client.ensure_project("Home Assistant")).id == "proj-home"
    assert len(omnigent.projects) == count
