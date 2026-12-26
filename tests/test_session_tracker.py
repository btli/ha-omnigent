"""Session tracker tests against the fake server."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.omnigent.const import (
    EVENT_APPROVAL_NEEDED,
    EVENT_TURN_FAILED,
    EVENT_TURN_FINISHED,
)
from custom_components.omnigent.omnigent_api import (
    Credentials,
    HostOffline,
    OmnigentApiError,
    OmnigentClient,
    TokenSource,
)
from custom_components.omnigent.policy import Policy, PolicyDenied
from custom_components.omnigent.session_tracker import SessionTracker, TurnHandle, TurnState

from .fake_omnigent import FakeOmnigent, Reply


async def until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:  # noqa: ASYNC109
    async with asyncio.timeout(timeout):
        while not predicate():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


def make_tracker(
    hass: HomeAssistant, omnigent: FakeOmnigent, options: dict[str, Any], auth_failures: list[bool]
) -> SessionTracker:
    session = async_get_clientsession(hass)
    creds = Credentials.from_dict(omnigent.issue_credentials("user-1"))
    client = OmnigentClient(session, omnigent.url, TokenSource(session, omnigent.url, creds))
    return SessionTracker(
        hass,
        "entry-1",
        client,
        Policy(options),
        track_limit_seconds=1800,
        on_auth_failed=lambda: auth_failures.append(True),
    )


@pytest.fixture
def auth_failures() -> list[bool]:
    return []


@pytest.fixture
async def tracker(
    hass: HomeAssistant,
    omnigent: FakeOmnigent,
    entry_options: dict[str, Any],
    auth_failures: list[bool],
) -> AsyncIterator[SessionTracker]:
    tracker = make_tracker(hass, omnigent, entry_options, auth_failures)
    await tracker.async_load()
    yield tracker
    await tracker.async_shutdown()


async def test_start_session_uses_launch_settings(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    sid = await tracker.start_session("agent-claude")
    assert omnigent.created_payloads[-1] == {
        "agent_id": "agent-claude",
        "project_id": "proj-home",
        "labels": {"ha_omnigent.entry_id": "entry-1"},
        "host_id": "host-1",
        "workspace": "/work",
        "title": "Home Assistant: Claude",
    }
    assert tracker.is_created_here(sid)
    with pytest.raises(PolicyDenied):
        await tracker.start_session("agent-codex")


async def test_turn_streams_then_completes(
    hass: HomeAssistant, tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    finished = async_capture_events(hass, EVENT_TURN_FINISHED)
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=["Hel", "lo"]))
    handle = await tracker.start_turn(sid, "hi", origin="action")
    assert [piece async for piece in handle.iter_text(5)] == ["Hel", "lo"]
    assert await handle.wait(1)
    assert (handle.state.status, handle.state.text) == ("completed", "Hello")
    await hass.async_block_till_done()
    assert finished[0].data["summary"] == "Hello"
    assert finished[0].data["background"] is False
    assert finished[0].data["url"] == f"{omnigent.url}/c/{sid}"
    await until(lambda: omnigent.stream_count(sid) == 0)


async def test_timeout_moves_turn_to_background(
    hass: HomeAssistant, tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    finished = async_capture_events(hass, EVENT_TURN_FINISHED)
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=["ok"], delay=0.2))
    handle = await tracker.start_turn(sid, "slow", origin="voice")
    assert not await handle.wait(0.01)
    assert handle.state.background
    assert await handle.wait(5)
    await hass.async_block_till_done()
    assert finished[0].data["background"] is True


async def test_back_to_back_requests_pair_in_order(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=["one"], delay=0.05))
    omnigent.queue_reply(sid, Reply(deltas=["two"]))
    first = await tracker.start_turn(sid, "first", origin="action")
    second = await tracker.start_turn(sid, "second", origin="action")
    assert await first.wait(5) and await second.wait(5)
    assert (first.state.text, second.state.text) == ("one", "two")


async def test_stream_drop_without_terminal_event_catches_up(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=["po"], final="pong", drop_stream=True))
    handle = await tracker.start_turn(sid, "ping", origin="action")
    assert await handle.wait(5)
    assert (handle.state.status, handle.state.text) == ("completed", "pong")


async def test_busy_session_skips_the_reply_already_in_progress(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    busy = omnigent.add_session(project_id="proj-ops", status="running")
    omnigent.queue_reply(busy.id, Reply(deltas=["new"], delay=0.1))
    handle = await tracker.start_turn(busy.id, "also do this", origin="action")
    omnigent.emit(busy.id, "response.output_text.delta", {"delta": "old"})
    omnigent.emit(busy.id, "response.completed", {"response": {"output": []}})
    assert await handle.wait(5)
    assert handle.state.text == "new"


async def test_failed_reply(
    hass: HomeAssistant, tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    failed = async_capture_events(hass, EVENT_TURN_FAILED)
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=[], status="failed", error="disk full"))
    handle = await tracker.start_turn(sid, "go", origin="action")
    assert await handle.wait(5)
    assert (handle.state.status, handle.state.error) == ("failed", "disk full")
    await hass.async_block_till_done()
    assert failed[0].data["status"] == "failed"


async def test_policy_and_offline_host_block_messages(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    private = omnigent.add_session(project_id="proj-private")
    with pytest.raises(PolicyDenied):
        await tracker.start_turn(private.id, "hi", origin="action")
    assert private.events == []
    offline = omnigent.add_session(project_id="proj-ops", runner_online=False)
    with pytest.raises(HostOffline):
        await tracker.start_turn(offline.id, "hi", origin="action")


async def test_restart_resumes_a_tracked_turn(
    hass: HomeAssistant,
    tracker: SessionTracker,
    omnigent: FakeOmnigent,
    entry_options: dict[str, Any],
    auth_failures: list[bool],
) -> None:
    sid = await tracker.start_session("agent-claude")
    await tracker.start_turn(
        sid, "long job", origin="voice", satellite_id="assist_satellite.kitchen"
    )
    await tracker.async_shutdown()
    omnigent.add_assistant_item(sid, "all done")
    omnigent.sessions[sid].status = "idle"

    finished = async_capture_events(hass, EVENT_TURN_FINISHED)
    restarted = make_tracker(hass, omnigent, entry_options, auth_failures)
    await restarted.async_load()
    await until(lambda: bool(finished))
    assert finished[0].data["summary"] == "all done"
    assert finished[0].data["background"] is True
    assert restarted.is_created_here(sid)
    await restarted.async_shutdown()


async def test_turn_stops_being_followed_after_the_limit(
    hass: HomeAssistant, tracker: SessionTracker
) -> None:
    failed = async_capture_events(hass, EVENT_TURN_FAILED)
    sid = await tracker.start_session("agent-claude")
    handle = await tracker.start_turn(sid, "forever", origin="action")
    handle.state.started_at -= 10_000
    tracker._check_limits()
    assert handle.state.status == "untracked"
    await hass.async_block_till_done()
    assert failed[0].data["status"] == "untracked"
    assert tracker.active_turns == []


async def test_approval_from_stream_is_announced_once(
    hass: HomeAssistant, tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    approvals = async_capture_events(hass, EVENT_APPROVAL_NEEDED)
    sid = await tracker.start_session("agent-claude")
    await tracker.start_turn(sid, "deploy", origin="action")
    for _ in range(2):
        omnigent.emit(
            sid,
            "response.elicitation_request",
            {"elicitation_id": "el-1", "params": {"message": "Deploy?"}},
        )
    await until(lambda: sid in tracker.approvals)
    await hass.async_block_till_done()
    assert len(approvals) == 1
    assert approvals[0].data["message"] == "Deploy?"
    tracker.sync_approvals({})
    assert tracker.approvals == {}


async def test_session_for_conversation_reuse(tracker: SessionTracker) -> None:
    first = await tracker.session_for_conversation(
        conversation_id="conv-1", scope="sub-1", agent_id="agent-claude", idle_seconds=3600
    )
    same_conversation = await tracker.session_for_conversation(
        conversation_id="conv-1", scope="sub-1", agent_id="agent-claude", idle_seconds=3600
    )
    new_conversation_same_scope = await tracker.session_for_conversation(
        conversation_id="conv-2", scope="sub-1", agent_id="agent-claude", idle_seconds=3600
    )
    after_idle = await tracker.session_for_conversation(
        conversation_id="conv-3", scope="sub-1", agent_id="agent-claude", idle_seconds=0
    )
    assert first == same_conversation == new_conversation_same_scope
    assert after_idle != first
    tracker.forget_session(after_idle)
    replacement = await tracker.session_for_conversation(
        conversation_id="conv-3", scope="sub-1", agent_id="agent-claude", idle_seconds=3600
    )
    assert replacement not in (first, after_idle)


async def test_read_session_checks_policy(tracker: SessionTracker, omnigent: FakeOmnigent) -> None:
    ops = omnigent.add_session(project_id="proj-ops")
    omnigent.add_assistant_item(ops.id, "status ok")
    info, text = await tracker.read_session(ops.id)
    assert (info.id, text) == (ops.id, "status ok")
    private = omnigent.add_session(project_id="proj-private")
    with pytest.raises(PolicyDenied):
        await tracker.read_session(private.id)


async def test_cancelled_start_turn_leaves_no_ghost_turn(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    sid = await tracker.start_session("agent-claude")
    omnigent.stream_delay = 0.5
    task = asyncio.create_task(tracker.start_turn(sid, "never sent", origin="action"))
    await until(lambda: bool(tracker.active_turns))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert tracker.active_turns == []
    assert omnigent.sessions[sid].events == []

    omnigent.stream_delay = 0.0
    omnigent.queue_reply(sid, Reply(deltas=["mine"]))
    handle = await tracker.start_turn(sid, "real", origin="action")
    assert await handle.wait(5)
    assert handle.state.text == "mine"
    await until(lambda: omnigent.stream_count(sid) == 0)


async def test_reply_finished_while_stream_is_down_completes_after_reconnect(
    tracker: SessionTracker, omnigent: FakeOmnigent, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await tracker.start_session("agent-claude")
    handle = await tracker.start_turn(sid, "slow job", origin="action")  # no reply scripted
    snapshots_seen = 0
    original = tracker._client.get_session

    async def counting_get_session(session_id: str):  # type: ignore[no-untyped-def]
        nonlocal snapshots_seen
        info = await original(session_id)
        snapshots_seen += 1
        return info

    monkeypatch.setattr(tracker._client, "get_session", counting_get_session)
    omnigent.drop_streams(sid)
    # The catch-up before the backoff sleep has seen the session still running.
    await until(lambda: snapshots_seen >= 1)
    omnigent.add_assistant_item(sid, "finished while away")
    omnigent.sessions[sid].status = "idle"
    assert await handle.wait(5)
    assert (handle.state.status, handle.state.text) == ("completed", "finished while away")


async def test_catch_up_ignores_turns_registered_while_it_awaits(
    tracker: SessionTracker, omnigent: FakeOmnigent, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await tracker.start_session("agent-claude")
    sent = await tracker.start_turn(sid, "first", origin="action")  # no reply scripted
    unsent = TurnHandle(
        TurnState(
            handle="unsent",
            session_id=sid,
            agent_name="Claude",
            origin="action",
            started_at=time.time(),
        )
    )
    assert [t["handle"] for t in tracker._data()["turns"]] == [sent.handle]
    omnigent.add_assistant_item(sid, "old reply")
    omnigent.sessions[sid].status = "idle"

    entered = asyncio.Event()
    release = asyncio.Event()
    original = tracker._client.latest_assistant_text

    async def gated(session_id: str, **kwargs: Any) -> str | None:
        entered.set()
        await release.wait()
        return await original(session_id, **kwargs)

    monkeypatch.setattr(tracker._client, "latest_assistant_text", gated)
    catch_up = asyncio.create_task(tracker._catch_up(sid))
    await entered.wait()
    tracker._register(unsent)
    release.set()
    await catch_up
    assert (sent.state.status, sent.state.text) == ("completed", "old reply")
    assert unsent.state.status == "running"
    assert tracker.active_turns == [unsent.state]
    assert tracker._data()["turns"] == []


async def test_closed_tracker_refuses_new_work(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    sid = await tracker.start_session("agent-claude")
    await tracker.async_shutdown()
    with pytest.raises(OmnigentApiError, match="closed"):
        await tracker.start_turn(sid, "hi", origin="action")
    with pytest.raises(OmnigentApiError, match="closed"):
        await tracker.start_session("agent-claude")
    assert omnigent.stream_count(sid) == 0
    assert tracker.snapshot()["open_streams"] == []
    assert omnigent.sessions[sid].events == []


async def test_shutdown_during_start_turn_sends_nothing(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    sid = await tracker.start_session("agent-claude")
    omnigent.stream_delay = 0.5
    task = asyncio.create_task(tracker.start_turn(sid, "hi", origin="action"))
    await until(lambda: bool(tracker.active_turns))
    await tracker.async_shutdown()
    with pytest.raises(OmnigentApiError, match="closed"):
        await task
    assert tracker.active_turns == []
    assert omnigent.sessions[sid].events == []
    assert tracker.snapshot()["open_streams"] == []


async def test_shutdown_during_session_lookup_registers_nothing(
    tracker: SessionTracker, omnigent: FakeOmnigent, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await tracker.start_session("agent-claude")
    original = tracker._client.get_session

    async def get_then_shutdown(session_id: str):  # type: ignore[no-untyped-def]
        info = await original(session_id)
        await tracker.async_shutdown()
        return info

    monkeypatch.setattr(tracker._client, "get_session", get_then_shutdown)
    with pytest.raises(OmnigentApiError, match="closed"):
        await tracker.start_turn(sid, "hi", origin="action")
    assert tracker.active_turns == []
    assert omnigent.stream_count(sid) == 0


async def test_turn_without_item_id_still_catches_up_after_stream_drop(
    tracker: SessionTracker, omnigent: FakeOmnigent
) -> None:
    omnigent.omit_item_id = True
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=["po"], final="pong", drop_stream=True))
    handle = await tracker.start_turn(sid, "ping", origin="action")
    assert handle.state.item_id is None
    assert handle.state.sent
    assert await handle.wait(5)
    assert (handle.state.status, handle.state.text) == ("completed", "pong")


async def test_restart_resumes_a_turn_without_item_id(
    hass: HomeAssistant,
    tracker: SessionTracker,
    omnigent: FakeOmnigent,
    entry_options: dict[str, Any],
    auth_failures: list[bool],
) -> None:
    omnigent.omit_item_id = True
    sid = await tracker.start_session("agent-claude")
    sent = await tracker.start_turn(sid, "long job", origin="voice")
    assert sent.state.item_id is None
    assert [t["handle"] for t in tracker._data()["turns"]] == [sent.handle]
    await tracker.async_shutdown()
    omnigent.add_assistant_item(sid, "all done")
    omnigent.sessions[sid].status = "idle"

    finished = async_capture_events(hass, EVENT_TURN_FINISHED)
    restarted = make_tracker(hass, omnigent, entry_options, auth_failures)
    await restarted.async_load()
    await until(lambda: bool(finished))
    assert finished[0].data["summary"] == "all done"
    assert finished[0].data["background"] is True
    await restarted.async_shutdown()
