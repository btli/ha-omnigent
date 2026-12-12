"""Follow the Omnigent turns Home Assistant starts. The only opener of session streams."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import asdict, dataclass, field, fields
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
    AuthExpired,
    HostOffline,
    NotFound,
    OmnigentApiError,
    OmnigentClient,
    SessionInfo,
    StatusChanged,
    StreamEvent,
    TextDelta,
    TurnFinished,
)
from .policy import Policy
from .text import summarize_for_speech

_LOGGER = logging.getLogger(__name__)

RUNNING = "running"
DONE_STATUSES = frozenset({"completed", "failed", "cancelled", "incomplete", "untracked"})
_KEEP_FINISHED = 50
_KEEP_CREATED = 500
_KEEP_CONVERSATIONS = 200


@dataclass
class TurnState:
    """One message Home Assistant sent and the reply it is waiting for."""

    handle: str
    session_id: str
    agent_name: str
    origin: str  # "voice", "action" or "tool"
    started_at: float
    item_id: str | None = None
    satellite_id: str | None = None
    status: str = RUNNING
    text: str = ""
    error: str | None = None
    finished_at: float | None = None
    background: bool = False
    skip_finishes: int = 0
    sent: bool = False  # the server accepted the message; item_id may still be None

    @property
    def done(self) -> bool:
        return self.status in DONE_STATUSES

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TurnState:
        names = {f.name for f in fields(cls)}
        state = cls(**{key: value for key, value in data.items() if key in names})
        if "sent" not in data and state.item_id is not None:
            state.sent = True  # saved before turns recorded the flag
        return state


class TurnHandle:
    """What callers hold while a turn runs: wait for it, or stream its text."""

    def __init__(self, state: TurnState) -> None:
        self.state = state
        self._done = asyncio.Event()
        self._deltas: asyncio.Queue[str | None] = asyncio.Queue()
        self._streamed = False

    @property
    def handle(self) -> str:
        return self.state.handle

    def _push(self, text: str) -> None:
        self._streamed = True
        self._deltas.put_nowait(text)

    def _finish(self) -> None:
        if not self._streamed and self.state.text:
            self._deltas.put_nowait(self.state.text)
        self._deltas.put_nowait(None)
        self._done.set()

    async def wait(self, timeout: float) -> bool:  # noqa: ASYNC109
        """True if the turn finished within ``timeout``; otherwise it continues in the background."""
        if self._done.is_set():
            return True
        try:
            async with asyncio.timeout(timeout):
                await self._done.wait()
        except TimeoutError:
            self.state.background = True
            return False
        return True

    async def iter_text(self, timeout: float) -> AsyncIterator[str]:  # noqa: ASYNC109
        """Yield reply text as it arrives; stop at the end or after ``timeout`` seconds."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                self.state.background = not self.state.done
                return
            try:
                async with asyncio.timeout(remaining):
                    piece = await self._deltas.get()
            except TimeoutError:
                self.state.background = not self.state.done
                return
            if piece is None:
                return
            yield piece


@dataclass
class _Stream:
    connected: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    catch_up_task: asyncio.Task[None] | None = None
    closing: bool = False


class SessionTracker:
    """Owns live turn state, session streams, approvals and their persistence."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        client: OmnigentClient,
        policy: Policy,
        *,
        track_limit_seconds: float,
        on_auth_failed: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._client = client
        self.policy = policy
        self._track_limit = track_limit_seconds
        self._on_auth_failed = on_auth_failed
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}.{entry_id}.tracker"
        )
        self._created: dict[str, float] = {}
        self._conversations: dict[str, dict[str, Any]] = {}
        self._handles: dict[str, TurnHandle] = {}
        self._running: dict[str, list[TurnHandle]] = {}
        self._streams: dict[str, _Stream] = {}
        self._approvals: dict[str, dict[str, str]] = {}
        self._listeners: list[Callable[[], None]] = []
        self._turn_listeners: list[Callable[[TurnState], None]] = []
        self._approval_listeners: list[Callable[[dict[str, str]], None]] = []
        self._unsub_limits: CALLBACK_TYPE | None = None
        self._closed = False

    # ---- lifecycle -------------------------------------------------------

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._created = {str(k): float(v) for k, v in (data.get("created") or {}).items()}
        self._conversations = {
            str(k): dict(v) for k, v in (data.get("conversations") or {}).items()
        }
        for raw in data.get("turns") or []:
            state = TurnState.from_dict(raw)
            if state.done:
                continue
            state.background = True  # whoever asked is gone
            self._register(TurnHandle(state))
        for session_id in list(self._running):
            self._ensure_stream(session_id, catch_up_first=True)
        self._unsub_limits = async_track_time_interval(
            self._hass, self._check_limits, timedelta(seconds=60)
        )

    async def async_shutdown(self) -> None:
        self._closed = True
        if self._unsub_limits is not None:
            self._unsub_limits()
            self._unsub_limits = None
        tasks = [
            task
            for stream in self._streams.values()
            for task in (stream.task, stream.catch_up_task)
            if task is not None
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._streams.clear()
        await self._store.async_save(self._data())

    def _ensure_open(self) -> None:
        if self._closed:
            raise OmnigentApiError("Omnigent tracker is closed")

    # ---- queries ---------------------------------------------------------

    def session_url(self, session_id: str) -> str:
        return self._client.session_url(session_id)

    def is_created_here(self, session_id: str) -> bool:
        return session_id in self._created

    def get_turn(self, handle: str) -> TurnState | None:
        turn = self._handles.get(handle)
        return turn.state if turn is not None else None

    @property
    def active_turns(self) -> list[TurnState]:
        return [h.state for handles in self._running.values() for h in handles]

    @property
    def approvals(self) -> dict[str, dict[str, str]]:
        return dict(self._approvals)

    def snapshot(self) -> dict[str, Any]:
        return {
            "created_sessions": len(self._created),
            "open_streams": sorted(self._streams),
            "approvals": sorted(self._approvals),
            "active_turns": [
                {
                    "session_id": s.session_id,
                    "origin": s.origin,
                    "started_at": s.started_at,
                    "background": s.background,
                }
                for s in self.active_turns
            ],
        }

    # ---- listeners -------------------------------------------------------

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_add_turn_listener(self, listener: Callable[[TurnState], None]) -> CALLBACK_TYPE:
        self._turn_listeners.append(listener)
        return lambda: self._turn_listeners.remove(listener)

    @callback
    def async_add_approval_listener(
        self, listener: Callable[[dict[str, str]], None]
    ) -> CALLBACK_TYPE:
        self._approval_listeners.append(listener)
        return lambda: self._approval_listeners.remove(listener)

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # ---- sessions --------------------------------------------------------

    async def start_session(self, agent_id: str, *, title: str | None = None) -> str:
        self._ensure_open()
        launch = self.policy.agent_launch(agent_id)
        assert self.policy.home_project_id is not None  # agent_launch guarantees it
        session_id = await self._client.create_session(
            agent_id=launch.agent_id,
            host_id=launch.host_id,
            workspace=launch.workspace,
            project_id=self.policy.home_project_id,
            permission_mode=launch.permission_mode,
            title=title or f"Home Assistant: {launch.name}",
            labels={LABEL_ENTRY: self._entry_id},
        )
        self._created[session_id] = time.time()
        if len(self._created) > _KEEP_CREATED:
            for old in sorted(self._created, key=self._created.__getitem__)[:-_KEEP_CREATED]:
                del self._created[old]
        self._save()
        return session_id

    async def session_for_conversation(
        self, *, conversation_id: str | None, scope: str, agent_id: str, idle_seconds: float
    ) -> str:
        """Reuse the conversation's session, else the scope's recent one, else start one."""
        now = time.time()
        keys = [f"scope:{scope}"]
        if conversation_id is not None:
            keys.insert(0, f"conv:{conversation_id}")
        session_id: str | None = None
        for key in keys:
            record = self._conversations.get(key)
            if (
                record
                and record.get("agent_id") == agent_id
                and now - float(record.get("last_used", 0)) < idle_seconds
            ):
                session_id = str(record["session_id"])
                break
        if session_id is None:
            session_id = await self.start_session(agent_id)
        for key in keys:
            self._conversations[key] = {
                "session_id": session_id,
                "agent_id": agent_id,
                "last_used": now,
            }
        if len(self._conversations) > _KEEP_CONVERSATIONS:
            oldest = sorted(self._conversations, key=lambda k: self._conversations[k]["last_used"])
            for key in oldest[: len(self._conversations) - _KEEP_CONVERSATIONS]:
                del self._conversations[key]
        self._save()
        return session_id

    @callback
    def forget_session(self, session_id: str) -> None:
        for key in [k for k, v in self._conversations.items() if v.get("session_id") == session_id]:
            del self._conversations[key]
        self._save()

    async def read_session(self, session_id: str) -> tuple[SessionInfo, str | None]:
        info = await self._client.get_session(session_id)
        self.policy.check_message(
            project_id=info.project_id,
            created_here=self.is_created_here(session_id),
            label=info.title or session_id,
        )
        return info, await self._client.latest_assistant_text(session_id)

    # ---- turns -----------------------------------------------------------

    async def start_turn(
        self, session_id: str, text: str, *, origin: str, satellite_id: str | None = None
    ) -> TurnHandle:
        self._ensure_open()
        info = await self._client.get_session(session_id)
        self._ensure_open()
        created_at = self._created.get(session_id)
        self.policy.check_message(
            project_id=info.project_id,
            created_here=created_at is not None,
            label=info.title or session_id,
        )
        if info.runner_online is False and (
            created_at is None or time.time() - created_at > HOST_OFFLINE_GRACE_SECONDS
        ):
            raise HostOffline(f"The host for {info.title or session_id} is offline")
        busy = info.status in ("running", "waiting") and not self._running.get(session_id)
        state = TurnState(
            handle=uuid.uuid4().hex,
            session_id=session_id,
            agent_name=info.agent_name or "Omnigent",
            origin=origin,
            started_at=time.time(),
            satellite_id=satellite_id,
            skip_finishes=1 if busy else 0,
        )
        handle = TurnHandle(state)
        self._register(handle)
        try:
            connected = self._ensure_stream(session_id)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(STREAM_CONNECT_TIMEOUT):
                    await connected.wait()
            self._ensure_open()
            state.item_id = await self._client.send_message(session_id, text)
            state.sent = True
        except BaseException:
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
        running = self._running.get(handle.state.session_id)
        if running is not None and handle in running:
            running.remove(handle)
            if not running:
                del self._running[handle.state.session_id]
        self._close_stream_if_idle(handle.state.session_id)

    def _idle(self, session_id: str) -> bool:
        return not self._running.get(session_id)

    @callback
    def _finish(
        self, handle: TurnHandle, status: str, *, text: str | None = None, error: str | None = None
    ) -> None:
        state = handle.state
        if state.done:
            return
        if text:
            state.text = text
        state.status = status
        state.error = error
        state.finished_at = time.time()
        running = self._running.get(state.session_id)
        if running is not None and handle in running:
            running.remove(handle)
            if not running:
                del self._running[state.session_id]
        handle._finish()
        event = EVENT_TURN_FINISHED if status == "completed" else EVENT_TURN_FAILED
        self._hass.bus.async_fire(event, self._turn_event_data(state))
        for listener in list(self._turn_listeners):
            listener(state)
        self._close_stream_if_idle(state.session_id)
        self._prune()
        self._save()
        self._notify()

    @callback
    def _finish_all(
        self, session_id: str, status: str, *, text: str | None = None, error: str | None = None
    ) -> None:
        handles = list(self._running.get(session_id, []))
        for index, handle in enumerate(handles):
            last = index == len(handles) - 1
            self._finish(handle, status, text=text if last else None, error=error)

    def _turn_event_data(self, state: TurnState) -> dict[str, Any]:
        return {
            "entry_id": self._entry_id,
            "handle": state.handle,
            "session_id": state.session_id,
            "agent": state.agent_name,
            "status": state.status,
            "summary": summarize_for_speech(state.text),
            "reply": state.text[:LLM_REPLY_LIMIT],
            "url": self.session_url(state.session_id),
            "origin": state.origin,
            "background": state.background,
        }

    @callback
    def _prune(self) -> None:
        finished = [h for h in self._handles.values() if h.state.done]
        for handle in finished[: max(0, len(finished) - _KEEP_FINISHED)]:
            del self._handles[handle.handle]

    @callback
    def _check_limits(self, _now: datetime | None = None) -> None:
        cutoff = time.time() - self._track_limit
        for handles in list(self._running.values()):
            for handle in list(handles):
                if handle.state.started_at < cutoff:
                    self._finish(
                        handle, "untracked", error="Stopped following after the time limit"
                    )

    # ---- approvals -------------------------------------------------------

    @callback
    def note_approval(self, session_id: str, *, title: str, message: str) -> None:
        if session_id in self._approvals:
            return
        approval = {
            "entry_id": self._entry_id,
            "session_id": session_id,
            "title": title,
            "message": message,
            "url": self.session_url(session_id),
        }
        self._approvals[session_id] = approval
        self._hass.bus.async_fire(EVENT_APPROVAL_NEEDED, approval)
        for listener in list(self._approval_listeners):
            listener(approval)
        self._notify()

    @callback
    def sync_approvals(self, pending: dict[str, dict[str, str]]) -> None:
        """Make the approval set match the coordinator's view of pending sessions."""
        removed = [sid for sid in self._approvals if sid not in pending]
        for session_id in removed:
            del self._approvals[session_id]
        for session_id, info in pending.items():
            self.note_approval(
                session_id,
                title=info.get("title") or session_id,
                message=info.get("message") or "Waiting for your approval",
            )
        if removed:
            self._notify()

    # ---- streams ---------------------------------------------------------

    @callback
    def _ensure_stream(self, session_id: str, *, catch_up_first: bool = False) -> asyncio.Event:
        if self._closed:
            connected = asyncio.Event()
            connected.set()
            return connected
        stream = self._streams.get(session_id)
        if stream is None or stream.closing or stream.task is None or stream.task.done():
            stream = _Stream()
            self._streams[session_id] = stream
            stream.task = self._hass.async_create_background_task(
                self._stream_loop(session_id, stream, catch_up_first=catch_up_first),
                f"{DOMAIN} stream {session_id}",
            )
        return stream.connected

    @callback
    def _on_connected(self, session_id: str, stream: _Stream) -> None:
        """Stream is live: release waiters, then reconcile with the server's snapshot."""
        stream.connected.set()
        self._cancel_catch_up(stream)
        if not self._closed:
            stream.catch_up_task = self._hass.async_create_background_task(
                self._catch_up(session_id), f"{DOMAIN} catch-up {session_id}"
            )

    @staticmethod
    def _cancel_catch_up(stream: _Stream) -> None:
        if stream.catch_up_task is not None and stream.catch_up_task is not asyncio.current_task():
            stream.catch_up_task.cancel()
        stream.catch_up_task = None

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
        if isinstance(event, ApprovalRequested):
            title = running[0].state.agent_name if running else "Omnigent"
            self.note_approval(session_id, title=title, message=event.message)
            return
        if not running:
            return
        head = running[0]
        if isinstance(event, TextDelta):
            if head.state.skip_finishes:
                return
            head.state.text += event.text
            head._push(event.text)
        elif isinstance(event, TurnFinished):
            if head.state.skip_finishes:
                head.state.skip_finishes -= 1
                return
            self._finish(head, event.status, text=event.text, error=event.error)
        elif isinstance(event, StatusChanged) and event.status == "failed":
            self._finish_all(session_id, "failed", error="The session failed")

    async def _stream_loop(self, session_id: str, stream: _Stream, *, catch_up_first: bool) -> None:
        delay = 1.0
        try:
            if catch_up_first:
                await self._catch_up(session_id)
            while not self._idle(session_id):
                stream.connected.clear()
                try:
                    async with contextlib.aclosing(
                        self._client.stream_events(
                            session_id,
                            on_connected=lambda: self._on_connected(session_id, stream),
                        )
                    ) as events:
                        async for event in events:
                            delay = 1.0
                            self._handle_event(session_id, event)
                            if self._idle(session_id):
                                return
                except AuthExpired:
                    self._finish_all(session_id, "failed", error="Omnigent sign-in has ended")
                    self._on_auth_failed()
                    return
                except NotFound:
                    self._finish_all(session_id, "failed", error="The session no longer exists")
                    return
                except OmnigentApiError as err:
                    _LOGGER.debug("Stream for %s ended: %s", session_id, err)
                self._cancel_catch_up(stream)
                stream.connected.set()  # don't hold up start_turn while backing off
                await self._catch_up(session_id)
                if self._idle(session_id):
                    return
                await asyncio.sleep(delay * random.uniform(0.5, 1.0))
                delay = min(delay * 2, STREAM_BACKOFF_CAP)
        finally:
            stream.closing = True
            self._cancel_catch_up(stream)
            stream.connected.set()
            if self._streams.get(session_id) is stream:
                del self._streams[session_id]

    async def _catch_up(self, session_id: str) -> None:
        """Finish sent turns the server already answered (after a drop, restart or reconnect)."""
        sent = [h for h in self._running.get(session_id, []) if h.state.sent]
        if not sent:
            return

        def still_running() -> list[TurnHandle]:
            running = self._running.get(session_id, [])
            return [h for h in sent if h in running]

        try:
            info = await self._client.get_session(session_id)
            if info.status == "failed":
                for handle in still_running():
                    self._finish(handle, "failed", error="The session failed")
                return
            if info.status != "idle":
                return
            text = await self._client.latest_assistant_text(
                session_id, after_item_id=sent[-1].state.item_id
            )
        except NotFound:
            self._finish_all(session_id, "failed", error="The session no longer exists")
            return
        except AuthExpired:
            self._finish_all(session_id, "failed", error="Omnigent sign-in has ended")
            self._on_auth_failed()
            return
        except OmnigentApiError as err:
            _LOGGER.debug("Catch-up for %s failed: %s", session_id, err)
            return
        if text is None:
            return  # idle but no reply after ours yet; keep following
        remaining = still_running()
        for index, handle in enumerate(remaining):
            self._finish(handle, "completed", text=text if index == len(remaining) - 1 else None)

    # ---- persistence -----------------------------------------------------

    def _data(self) -> dict[str, Any]:
        return {
            "created": self._created,
            "conversations": self._conversations,
            "turns": [s.as_dict() for s in self.active_turns if s.sent],
        }

    @callback
    def _save(self) -> None:
        if self._closed:
            return
        self._store.async_delay_save(self._data, 1)
