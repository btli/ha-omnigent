"""Track one attributable request per session and persist results before publishing them."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import (
    DOMAIN,
    EVENT_APPROVAL_NEEDED,
    EVENT_TURN_FAILED,
    EVENT_TURN_FINISHED,
    HOST_OFFLINE_GRACE_SECONDS,
    LABEL_ENTRY,
    LLM_REPLY_LIMIT,
    STORE_VERSION,
    STREAM_BACKOFF_CAP,
    STREAM_CONNECT_TIMEOUT,
)
from .omnigent_api import (
    ApprovalRequested,
    ApprovalResolved,
    AuthExpired,
    CannotConnect,
    HostOffline,
    InputConsumed,
    NotFound,
    OmnigentApiError,
    OmnigentClient,
    ResponseStarted,
    ServerError,
    SessionInfo,
    StatusChanged,
    StreamEvent,
    TurnFinished,
)
from .policy import Policy, PolicyDenied
from .text import summarize_for_speech

_LOGGER = logging.getLogger(__name__)
RUNNING = "running"
DONE_STATUSES = frozenset({"completed", "failed", "cancelled", "incomplete", "untracked", "unknown", "busy", "denied"})
_KEEP_FINISHED = 100
_KEEP_CONVERSATIONS = 200
_RESULT_MAX_CHARS = 16000


class SessionBusy(PolicyDenied):
    """No new input was sent; existing work must finish first."""

    def __init__(self, handle: str | None = None) -> None:
        super().__init__("That Omnigent session is still busy. Wait for it to finish.")
        self.handle = handle


@dataclass
class TurnState:
    """The durable request receipt, outcome and delivery outbox."""

    handle: str
    session_id: str
    agent_name: str
    origin: str
    started_at: float
    item_id: str | None = None
    satellite_id: str | None = None
    status: str = RUNNING
    text: str = ""
    error: str | None = None
    finished_at: float | None = None
    background: bool = False
    sent: bool = False
    posting: bool = False
    pending_id: str | None = None
    response_id: str | None = None
    input_consumed: bool = False
    principal: str = ""
    subentry_id: str | None = None
    restored: bool = False
    delivery_pending: bool = False
    event_pending: bool = False
    speech_attempted: bool = False

    @property
    def done(self) -> bool:
        return self.status in DONE_STATUSES

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TurnState:
        names = {field.name for field in fields(cls)}
        state = cls(**{key: value for key, value in data.items() if key in names})
        if "sent" not in data and state.item_id is not None:
            state.sent = True
        return state


class TurnHandle:
    """Wait for a durable final result without cancelling the underlying submission."""

    def __init__(self, state: TurnState) -> None:
        self.state = state
        self._done = asyncio.Event()
        self.pending_events: list[StreamEvent] = []

    @property
    def handle(self) -> str:
        return self.state.handle

    def _finish(self) -> None:
        self._done.set()

    async def wait(self, timeout: float) -> bool:  # noqa: ASYNC109
        if self._done.is_set():
            return True
        try:
            async with asyncio.timeout(timeout):
                await self._done.wait()
        except TimeoutError:
            self.state.background = True
            return False
        except asyncio.CancelledError:
            self.state.background = True
            raise
        return True

    async def iter_text(self, timeout: float) -> AsyncIterator[str]:  # noqa: ASYNC109
        # Live tails replay prefixes. v1 presents verified final text only.
        if await self.wait(timeout) and self.state.status == "completed" and self.state.text:
            yield self.state.text


@dataclass
class _Stream:
    connected: asyncio.Event
    task: asyncio.Task[None] | None = None
    closing: bool = False


class SessionTracker:
    """Own session access, single-request leases, streams and a durable outbox."""

    def __init__(self, hass: HomeAssistant, entry_id: str, client: OmnigentClient, policy: Policy, *,
                 track_limit_seconds: float, on_auth_failed: Callable[[], None]) -> None:
        self._hass, self._entry_id, self._client = hass, entry_id, client
        self.policy, self._track_limit, self._on_auth_failed = policy, track_limit_seconds, on_auth_failed
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}.tracker")
        self._store_lock = asyncio.Lock()
        self._created: dict[str, float] = {}
        self._conversations: dict[str, dict[str, Any]] = {}
        self._handles: dict[str, TurnHandle] = {}
        self._running: dict[str, list[TurnHandle]] = {}
        self._streams: dict[str, _Stream] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._approvals: dict[str, dict[str, str]] = {}
        self._approval_ids: dict[str, set[str]] = {}
        self.approval_generation = 0
        self._listeners: list[Callable[[], None]] = []
        self._turn_listeners: list[Callable[[TurnState], None]] = []
        self._approval_listeners: list[Callable[[dict[str, str]], None]] = []
        self._unsub_limits: CALLBACK_TYPE | None = None
        self._closed = False

    def _spawn(self, work: Coroutine[Any, Any, None], name: str) -> asyncio.Task[None]:
        task = self._hass.async_create_background_task(work, f"{DOMAIN} {name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._created = {str(key): float(value) for key, value in (data.get("created") or {}).items()}
        self._conversations = {str(key): dict(value) for key, value in (data.get("conversations") or {}).items() if key.startswith("scoped:")}
        for raw in data.get("turns") or []:
            state = TurnState.from_dict(raw)
            state.restored = True
            handle = TurnHandle(state)
            self._handles[state.handle] = handle
            try:
                await self.authorize_turn(state)
            except (PolicyDenied, OmnigentApiError):
                state.status, state.text, state.error = "untracked", "", "Access could not be revalidated after restart"
                state.delivery_pending = state.event_pending = False
                handle._finish()
                continue
            if state.done:
                handle._finish()
                if state.event_pending:
                    self._spawn(self._commit_finish(handle), "restore event")
            elif not state.sent:
                state.background = True
                self._finish(handle, "unknown", error="Submission was interrupted; it will not be retried")
            else:
                state.background = True
                self._register(handle)
                self._ensure_stream(state.session_id)
        self._unsub_limits = async_track_time_interval(self._hass, self._check_limits, timedelta(seconds=60))
        await self._persist()

    async def async_shutdown(self) -> None:
        self._closed = True
        if self._unsub_limits:
            self._unsub_limits()
            self._unsub_limits = None
        tasks = list(self._tasks) + [stream.task for stream in self._streams.values() if stream.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._streams.clear()
        await self._persist()

    def _ensure_open(self) -> None:
        if self._closed:
            raise OmnigentApiError("Omnigent tracker is closed")

    def session_url(self, session_id: str) -> str:
        return self._client.session_url(session_id) if session_id else self._client.server_url

    def is_created_here(self, session_id: str) -> bool:
        return session_id in self._created

    def get_turn(self, handle: str) -> TurnState | None:
        turn = self._handles.get(handle)
        return turn.state if turn else None

    async def read_turn(self, handle: str, principal: str) -> TurnState | None:
        state = self.get_turn(handle)
        if state is not None:
            if state.principal != principal:
                raise PolicyDenied("This request belongs to a different caller.")
            await self.authorize_turn(state)
        return state

    @property
    def active_turns(self) -> list[TurnState]:
        return [handle.state for handle in self._handles.values() if not handle.state.done]

    @property
    def pending_deliveries(self) -> list[TurnState]:
        return [handle.state for handle in self._handles.values() if handle.state.done and handle.state.delivery_pending]

    @property
    def approvals(self) -> dict[str, dict[str, str]]:
        return dict(self._approvals)

    def snapshot(self) -> dict[str, Any]:
        return {"created_sessions": len(self._created), "open_streams": sorted(self._streams),
                "approvals": sorted(self._approvals), "active_turns": [
                    {"session_id": state.session_id, "origin": state.origin, "started_at": state.started_at,
                     "background": state.background} for state in self.active_turns]}

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_add_turn_listener(self, listener: Callable[[TurnState], None]) -> CALLBACK_TYPE:
        self._turn_listeners.append(listener)
        return lambda: self._turn_listeners.remove(listener)

    @callback
    def async_add_approval_listener(self, listener: Callable[[dict[str, str]], None]) -> CALLBACK_TYPE:
        self._approval_listeners.append(listener)
        return lambda: self._approval_listeners.remove(listener)

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def check_session(self, info: SessionInfo) -> None:
        self.policy.check_message(project_id=info.project_id, created_here=self.is_created_here(info.id),
                                  agent_id=info.agent_id, harness=info.harness, permission_mode=info.permission_mode,
                                  label=info.title or info.id)

    async def authorize_turn(self, state: TurnState) -> None:
        await self.policy.async_check_principal(self._hass, state.principal)
        if state.subentry_id:
            entry = self._hass.config_entries.async_get_entry(self._entry_id)
            subentry = entry.subentries.get(state.subentry_id) if entry else None
            if subentry is None:
                raise PolicyDenied("This conversation agent no longer exists.")
            users = subentry.data.get("allowed_users") or []
            if users and state.principal.startswith("user:") and state.principal[5:] not in users:
                raise PolicyDenied("This user no longer has access to the conversation agent.")
        if state.session_id:
            self.check_session(await self._client.get_session(state.session_id))

    async def start_session(self, agent_id: str, *, title: str | None = None) -> str:
        self._ensure_open()
        launch = self.policy.agent_launch(agent_id)
        agents = await self._client.list_agents()
        agent = next((agent for agent in agents if agent.id == agent_id), None)
        if agent is None or agent.harness != self.policy._agents[agent_id].get("harness"):
            raise PolicyDenied("This agent's harness changed; save its launch settings again.")
        self._ensure_open()
        session_id = await self._client.create_session(
            agent_id=launch.agent_id, host_id=launch.host_id, workspace=launch.workspace,
            project_id=self.policy.home_project_id, permission_mode=launch.permission_mode,
            title=title or f"Home Assistant: {launch.name}", labels={LABEL_ENTRY: self._entry_id})
        self._created[session_id] = time.time()
        await self._persist()
        return session_id

    async def session_for_conversation(self, *, conversation_id: str | None, scope: str,
                                       agent_id: str, idle_seconds: float) -> str:
        self.policy.agent_launch(agent_id)
        if conversation_id is None:
            return await self.start_session(agent_id)
        key = f"scoped:{scope}:{conversation_id}"
        async with self._locks.setdefault(key, asyncio.Lock()):
            now = time.time()
            record = self._conversations.get(key)
            if record and record.get("agent_id") == agent_id and now - record["last_used"] < idle_seconds:
                session_id = str(record["session_id"])
            else:
                session_id = await self.start_session(agent_id)
            self._conversations[key] = {"session_id": session_id, "agent_id": agent_id, "last_used": now}
            if len(self._conversations) > _KEEP_CONVERSATIONS:
                del self._conversations[min(self._conversations, key=lambda item: self._conversations[item]["last_used"])]
            await self._persist()
            return session_id

    @callback
    def forget_session(self, session_id: str) -> None:
        for key in [key for key, value in self._conversations.items() if value.get("session_id") == session_id]:
            del self._conversations[key]
        self._save()

    async def read_session(self, session_id: str) -> tuple[SessionInfo, str | None]:
        info = await self._client.get_session(session_id)
        self.check_session(info)
        return info, await self._client.latest_assistant_text(session_id)

    @callback
    def begin_turn(self, text: str, *, origin: str, principal: str, agent_id: str | None = None,
                   session_id: str | None = None, satellite_id: str | None = None,
                   conversation_id: str | None = None, scope: str = "", idle_seconds: float = 3600,
                   subentry_id: str | None = None) -> TurnHandle:
        """Return a handle before launch/POST so the voice deadline covers all HTTP."""
        self._ensure_open()
        name = self.policy.agent_launch(agent_id).name if agent_id else "Omnigent"
        state = TurnState(uuid.uuid4().hex, session_id or "", name, origin, time.time(),
                          satellite_id=satellite_id, status="submitting", principal=principal,
                          subentry_id=subentry_id)
        handle = TurnHandle(state)
        self._handles[state.handle] = handle

        async def launch() -> None:
            try:
                await self._persist()
                target = session_id
                if target is None:
                    assert agent_id is not None
                    target = await self.session_for_conversation(conversation_id=conversation_id,
                        scope=scope, agent_id=agent_id, idle_seconds=idle_seconds)
                state.session_id = target
                await self.start_turn(target, text, origin=origin, satellite_id=satellite_id,
                                      principal=principal, _handle=handle)
            except SessionBusy as err:
                self._finish(handle, "busy", error=str(err))
            except (PolicyDenied, OmnigentApiError) as err:
                if isinstance(err, AuthExpired):
                    self._on_auth_failed()
                self._finish(handle, "failed", error=str(err))
        self._spawn(launch(), "submit")
        return handle

    async def start_turn(self, session_id: str, text: str, *, origin: str,
                         satellite_id: str | None = None, principal: str = "automation",
                         _handle: TurnHandle | None = None) -> TurnHandle:
        self._ensure_open()
        async with self._locks.setdefault(session_id, asyncio.Lock()):
            self._ensure_open()
            await self.policy.async_check_principal(self._hass, principal)
            running = self._running.get(session_id)
            if running:
                raise SessionBusy(running[0].handle)
            info = await self._client.get_session(session_id)
            self._ensure_open()
            self.check_session(info)
            if info.status in ("running", "waiting") or info.pending_approvals:
                raise SessionBusy()
            created_at = self._created.get(session_id)
            if info.runner_online is False and (created_at is None or time.time() - created_at > HOST_OFFLINE_GRACE_SECONDS):
                raise HostOffline("That agent's computer is offline right now.")
            handle = _handle or TurnHandle(TurnState(uuid.uuid4().hex, session_id, info.agent_name or "Omnigent",
                origin, time.time(), satellite_id=satellite_id, principal=principal))
            state = handle.state
            state.agent_name = info.agent_name or state.agent_name
            self._register(handle)
            try:
                connected = self._ensure_stream(session_id)
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(STREAM_CONNECT_TIMEOUT):
                        await connected.wait()
                self._ensure_open()
                if state.done:
                    return handle
                state.posting = True
                await self._persist()
                receipt = await self._client.send_message(session_id, text, stable_id=state.handle)
                state.item_id, state.pending_id, state.posting = receipt.item_id, receipt.pending_id, False
                if receipt.denied or receipt.rejected or not receipt.queued:
                    handle.pending_events.clear()
                    self._finish(handle, "denied" if receipt.denied else "failed",
                                 error=receipt.reason or "The message was not accepted")
                    return handle
                state.sent, state.status = True, RUNNING
                await self._persist()
                pending, handle.pending_events = handle.pending_events, []
                for event in pending:
                    self._handle_event(session_id, event)
            except (CannotConnect, ServerError) as err:
                if state.posting:
                    self._finish(handle, "unknown", error="The send receipt was lost; check Omnigent before retrying")
                    return handle
                self._unregister(handle)
                raise err
            except BaseException:
                if state.posting:
                    state.status, state.text = "unknown", ""
                    state.error = "Submission interrupted; it will not be retried"
                    state.finished_at, state.event_pending = time.time(), True
                    state.delivery_pending = state.background
                    await asyncio.shield(self._persist())
                else:
                    self._unregister(handle)
                raise
            self._save()
            self._notify()
            return handle

    @callback
    def _register(self, handle: TurnHandle) -> None:
        self._handles[handle.handle] = handle
        self._running.setdefault(handle.state.session_id, []).append(handle)

    @callback
    def _unregister(self, handle: TurnHandle) -> None:
        self._handles.pop(handle.handle, None)
        running = self._running.get(handle.state.session_id, [])
        if handle in running:
            running.remove(handle)
        if not running:
            self._running.pop(handle.state.session_id, None)
        self._close_stream_if_idle(handle.state.session_id)

    def _idle(self, session_id: str) -> bool:
        return not self._running.get(session_id)

    @callback
    def _finish(self, handle: TurnHandle, status: str, *, text: str | None = None, error: str | None = None) -> None:
        state = handle.state
        if state.done:
            return
        state.text, state.status, state.error = (text or "")[:_RESULT_MAX_CHARS], status, error
        state.finished_at, state.event_pending = time.time(), True
        state.delivery_pending = state.background and state.origin in ("voice", "tool") and status != "untracked"
        running = self._running.get(state.session_id, [])
        if handle in running:
            running.remove(handle)
        if not running:
            self._running.pop(state.session_id, None)
        self._close_stream_if_idle(state.session_id)
        self._spawn(self._commit_finish(handle), "commit result")

    async def _commit_finish(self, handle: TurnHandle) -> None:
        state = handle.state
        try:
            await self.authorize_turn(state)
        except (PolicyDenied, OmnigentApiError):
            state.status, state.text, state.error = "untracked", "", "Access could not be revalidated"
            state.delivery_pending = False
        await self._persist()
        handle._finish()
        if state.event_pending:
            event = EVENT_TURN_FINISHED if state.status == "completed" else EVENT_TURN_FAILED
            self._hass.bus.async_fire(event, self._turn_event_data(state))
            state.event_pending = False
        for listener in list(self._turn_listeners):
            listener(state)
        self._prune()
        await self._persist()
        self._notify()

    async def mark_delivery(self, state: TurnState, *, speech_attempted: bool = False, done: bool = False) -> None:
        if speech_attempted:
            state.speech_attempted = True
        if done:
            state.delivery_pending = False
        await self._persist()

    def _turn_event_data(self, state: TurnState) -> dict[str, Any]:
        return {"entry_id": self._entry_id, "handle": state.handle, "session_id": state.session_id,
                "agent": state.agent_name, "status": state.status, "summary": summarize_for_speech(state.text),
                "reply": state.text[:LLM_REPLY_LIMIT], "url": self.session_url(state.session_id),
                "origin": state.origin, "background": state.background}

    @callback
    def _prune(self) -> None:
        finished = [handle for handle in self._handles.values() if handle.state.done
                    and not handle.state.delivery_pending and not handle.state.event_pending]
        for handle in finished[:-_KEEP_FINISHED]:
            del self._handles[handle.handle]

    @callback
    def _check_limits(self, _now: datetime | None = None) -> None:
        for state in self.active_turns:
            if state.started_at < time.time() - self._track_limit:
                self._finish(self._handles[state.handle], "untracked", error="Stopped following after the time limit")
        for state in self.pending_deliveries:
            for listener in list(self._turn_listeners):
                listener(state)

    @callback
    def note_approval(self, session_id: str, *, title: str, message: str, revision: str = "", count: int = 1) -> None:
        old = self._approvals.get(session_id)
        if old and (not revision or old.get("revision") == revision):
            return
        approval = {"entry_id": self._entry_id, "session_id": session_id, "title": title, "message": message,
                    "url": self.session_url(session_id), "revision": revision, "count": str(count)}
        self._approvals[session_id] = approval
        self._hass.bus.async_fire(EVENT_APPROVAL_NEEDED, approval)
        for listener in list(self._approval_listeners):
            listener(approval)
        self._notify()

    @callback
    def sync_approvals(self, pending: dict[str, dict[str, str]], *, generation: int | None = None) -> None:
        if generation is not None and generation != self.approval_generation:
            return
        removed = set(self._approvals) - set(pending)
        for session_id in removed:
            del self._approvals[session_id]
            self._approval_ids.pop(session_id, None)
        for session_id, info in pending.items():
            self.note_approval(session_id, title=info.get("title") or session_id,
                message=info.get("message") or "Waiting for your approval",
                revision=info.get("revision", ""), count=int(info.get("count", "1")))
        if removed:
            self._notify()

    @callback
    def _ensure_stream(self, session_id: str, *, catch_up_first: bool = False) -> asyncio.Event:
        stream = self._streams.get(session_id)
        if stream is None or stream.closing or stream.task is None or stream.task.done():
            stream = _Stream(asyncio.Event())
            self._streams[session_id] = stream
            stream.task = self._hass.async_create_background_task(
                self._stream_loop(session_id, stream), f"{DOMAIN} stream {session_id}")
        return stream.connected

    @callback
    def _close_stream_if_idle(self, session_id: str) -> None:
        stream = self._streams.get(session_id)
        if not self._idle(session_id) or stream is None or stream.task is None:
            return
        stream.closing = True
        if stream.task is not asyncio.current_task():
            stream.task.cancel()

    @callback
    def _handle_event(self, session_id: str, event: StreamEvent) -> None:
        running = self._running.get(session_id)
        if not running:
            return
        handle, state = running[0], running[0].state
        if isinstance(event, ApprovalRequested):
            self.approval_generation += 1
            self._approval_ids.setdefault(session_id, set()).add(event.elicitation_id)
            self.note_approval(session_id, title=state.agent_name, message=event.message,
                revision=event.elicitation_id, count=len(self._approval_ids[session_id]))
            return
        if isinstance(event, ApprovalResolved):
            self.approval_generation += 1
            ids = self._approval_ids.get(session_id, set())
            ids.discard(event.elicitation_id)
            if not ids:
                self._approvals.pop(session_id, None)
            self._notify()
            return
        if not state.sent:
            if state.posting:
                if len(handle.pending_events) >= 1000:
                    self._finish(handle, "unknown", error="Too many events before the send receipt")
                else:
                    handle.pending_events.append(event)
            return
        if isinstance(event, InputConsumed) and event.role == "user":
            if event.item_id in (state.item_id, state.handle) or (state.pending_id and event.pending_id == state.pending_id):
                state.item_id, state.input_consumed = event.item_id, True
            else:
                self._finish(handle, "unknown", error="Another input reached this session; open Omnigent for the combined result")
        elif isinstance(event, ResponseStarted):
            if state.response_id and state.response_id != event.response_id:
                self._finish(handle, "unknown", error="The session changed responses before this request completed")
            elif state.input_consumed:
                state.response_id = event.response_id
        elif isinstance(event, TurnFinished):
            if not state.input_consumed or not event.response_id or (state.response_id and state.response_id != event.response_id):
                self._finish(handle, "unknown", error="The response could not be attributed to this request")
            else:
                state.response_id = event.response_id
                self._finish(handle, event.status, text=event.text, error=event.error)
        elif isinstance(event, StatusChanged) and event.status in ("idle", "failed"):
            self._spawn(self._catch_up(session_id), "status reconciliation")
        self._save()

    async def _stream_loop(self, session_id: str, stream: _Stream) -> None:
        delay = 1.0
        try:
            while not self._idle(session_id) and not self._closed:
                stream.connected.clear()
                try:
                    def connected() -> None:
                        stream.connected.set()
                        self._spawn(self._catch_up(session_id), "connected reconciliation")
                    async with contextlib.aclosing(self._client.stream_events(session_id, on_connected=connected)) as events:
                        async for event in events:
                            delay = 1.0
                            self._handle_event(session_id, event)
                            if self._idle(session_id):
                                return
                except AuthExpired:
                    self._on_auth_failed()
                    if not self._idle(session_id):
                        self._finish(self._running[session_id][0], "failed", error="Omnigent sign-in has ended")
                    return
                except NotFound:
                    if not self._idle(session_id):
                        self._finish(self._running[session_id][0], "failed", error="The session no longer exists")
                    return
                except OmnigentApiError:
                    _LOGGER.debug("Omnigent stream disconnected")
                stream.connected.set()
                await self._catch_up(session_id)
                if self._idle(session_id):
                    return
                await asyncio.sleep(delay * random.uniform(0.5, 1.0))
                delay = min(delay * 2, STREAM_BACKOFF_CAP)
        finally:
            stream.closing = True
            stream.connected.set()
            if self._streams.get(session_id) is stream:
                del self._streams[session_id]

    async def _catch_up(self, session_id: str) -> None:
        running = self._running.get(session_id)
        if not running or not running[0].state.sent:
            return
        handle, state = running[0], running[0].state
        try:
            info = await self._client.get_session(session_id)
            self.check_session(info)
            if state.done or handle not in self._running.get(session_id, []):
                return
            items = await self._client.session_items(session_id)
            if state.done:
                return
            own = next((index for index, item in enumerate(items) if item.get("id") in (state.item_id, state.handle)), None)
            if own is not None:
                state.item_id, state.input_consumed = str(items[own]["id"]), True
                if any(item.get("type") == "message" and item.get("role") == "user" for item in items[own + 1:]):
                    self._finish(handle, "unknown", error="Other input appeared during the request")
                    return
            if state.pending_id and state.pending_id in info.pending_input_ids:
                return
            if info.status in ("idle", "failed"):
                self._finish(handle, "unknown", error="A terminal event was missed; check Omnigent for the outcome")
        except PolicyDenied:
            self._finish(handle, "untracked", error="This session is no longer allowed")
        except AuthExpired:
            self._on_auth_failed()
            self._finish(handle, "untracked", error="Sign in again before checking this request")
        except NotFound:
            self._finish(handle, "untracked", error="The session no longer exists")
        except OmnigentApiError:
            return

    def _data(self) -> dict[str, Any]:
        return {"created": self._created, "conversations": self._conversations,
                "turns": [handle.state.as_dict() for handle in self._handles.values()]}

    async def _persist(self) -> None:
        async with self._store_lock:
            await self._store.async_save(self._data())

    @callback
    def _save(self) -> None:
        if not self._closed:
            self._store.async_delay_save(self._data, 1)
