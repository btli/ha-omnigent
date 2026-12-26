"""In-process fake Omnigent server used by every test."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

_DONE = object()
_DROP = object()
_STATUS_ERRORS: dict[int, type[web.HTTPException]] = {
    429: web.HTTPTooManyRequests,
    500: web.HTTPInternalServerError,
}


@dataclass
class Reply:
    """A scripted agent reply to the next message posted to a session."""

    deltas: list[str]
    final: str | None = None
    delay: float = 0.0
    drop_stream: bool = False
    status: str = "completed"
    error: str | None = None


@dataclass
class FakeSession:
    id: str
    agent_id: str
    agent_name: str
    project_id: str | None
    title: str
    status: str = "idle"
    runner_online: bool | None = True
    pending_approvals: int = 0
    harness: str = "claude-native"
    permission_mode: str = "default"
    pending_revision: int = 0
    items: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    replies: deque[Reply] = field(default_factory=deque)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "object": "session",
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "project_id": self.project_id,
            "title": self.title,
            "status": self.status,
            "runner_online": self.runner_online,
            "created_at": 1,
            "pending_elicitations_count": self.pending_approvals,
            "pending_elicitations_revision": self.pending_revision,
            "harness": self.harness,
            "permission_mode": self.permission_mode,
        }


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class FakeOmnigent:
    """Implements the subset of the Omnigent API the integration calls."""

    def __init__(self) -> None:
        self.auth_mode = "oidc"
        self.info_ok = True
        self.agents: list[dict[str, Any]] = [
            {
                "id": "agent-claude",
                "name": "Claude",
                "description": "Coding agent",
                "harness": "claude-native",
                "created_at": 1,
            },
            {"id": "agent-codex", "name": "Codex", "description": None, "created_at": 1, "harness": "codex-native"},
        ]
        self.agent_page_size = 100
        self.hosts: list[dict[str, Any]] = [
            {"host_id": "host-1", "name": "server-a", "status": "online"},
            {"host_id": "host-2", "name": "server-b", "status": "offline"},
        ]
        self.projects: list[dict[str, Any]] = [
            {"id": "proj-home", "name": "Home Assistant", "created_at": 1},
            {"id": "proj-ops", "name": "Ops", "created_at": 1},
            {"id": "proj-private", "name": "Private", "created_at": 1},
        ]
        self.project_page_size = 100
        self.sessions: dict[str, FakeSession] = {}
        self.created_payloads: list[dict[str, Any]] = []
        self.valid_tokens: dict[str, str] = {}
        self.refresh_tokens: dict[str, str] = {}
        self.reject_refresh = False
        self.deny_all = False
        self.refresh_calls = 0
        self.next_receipt: dict[str, Any] | None = None
        self.session_page_size = 100
        self.revoked: list[str] = []
        self.next_status: tuple[int, dict[str, str]] | None = None
        self.omit_item_id = (
            False  # answer a posted message with pending_id, as a starting session does
        )
        self.stream_delay = 0.0  # seconds before a session stream's response is prepared
        self.default_reply: Reply | None = None  # used when a session has no queued reply
        self.tickets: dict[str, dict[str, Any]] = {}
        self._streams: dict[str, list[asyncio.Queue[Any]]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._counter = 0
        self._server: TestServer | None = None

    # ---- lifecycle -------------------------------------------------------

    async def start(self) -> None:
        app = web.Application()
        self._add_routes(app)
        self._server = TestServer(app, host="127.0.0.1")
        await self._server.start_server()

    async def stop(self) -> None:
        for queues in self._streams.values():
            for queue in queues:
                queue.put_nowait(_DROP)
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._server is not None:
            await self._server.close()

    @property
    def url(self) -> str:
        assert self._server is not None
        return str(self._server.make_url("")).rstrip("/")

    # ---- test helpers ----------------------------------------------------

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self._counter}"

    def issue_credentials(
        self, user_id: str = "user-1", *, expires_in: float = 3600.0
    ) -> dict[str, Any]:
        token = self._next_id("tok")
        refresh = self._next_id("ref")
        self.valid_tokens[token] = user_id
        self.refresh_tokens[refresh] = user_id
        now = time.time()
        return {
            "user_id": user_id,
            "token": token,
            "expires_at": now + expires_in,
            "refresh_token": refresh,
            "refresh_expires_at": now + 30 * 86400,
        }

    def expire_token(self, token: str) -> None:
        self.valid_tokens.pop(token, None)

    def approve_login(self, user_id: str = "user-1") -> None:
        list(self.tickets.values())[-1]["user_id"] = user_id

    def deny_login(self) -> None:
        list(self.tickets.values())[-1]["denied"] = True

    def add_session(
        self,
        *,
        project_id: str | None,
        agent_id: str = "agent-claude",
        title: str = "Existing session",
        status: str = "idle",
        runner_online: bool | None = True,
    ) -> FakeSession:
        agent = next(a for a in self.agents if a["id"] == agent_id)
        session = FakeSession(
            id=self._next_id("sess"),
            agent_id=agent_id,
            agent_name=agent["name"],
            project_id=project_id,
            title=title,
            status=status,
            runner_online=runner_online,
            harness=agent["harness"],
            permission_mode="read-only" if agent["harness"] == "codex-native" else "default",
        )
        self.sessions[session.id] = session
        return session

    def queue_reply(self, session_id: str, reply: Reply) -> None:
        self.sessions[session_id].replies.append(reply)

    def add_assistant_item(self, session_id: str, text: str) -> None:
        self.sessions[session_id].items.append(
            {
                "id": self._next_id("item"),
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            }
        )

    def emit(self, session_id: str, event_type: str, data: dict[str, Any] | None = None) -> None:
        payload = {"type": event_type, **(data or {})}
        for queue in self._streams.get(session_id, []):
            queue.put_nowait((event_type, payload))

    def end_streams(self, session_id: str) -> None:
        for queue in self._streams.get(session_id, []):
            queue.put_nowait(_DONE)

    def drop_streams(self, session_id: str) -> None:
        for queue in self._streams.get(session_id, []):
            queue.put_nowait(_DROP)

    def stream_count(self, session_id: str) -> int:
        return len(self._streams.get(session_id, []))

    # ---- routing and auth ------------------------------------------------

    def _add_routes(self, app: web.Application) -> None:
        router = app.router
        router.add_get("/v1/info", self._info)
        router.add_get("/v1/me", self._me)
        router.add_post("/auth/cli-login", self._cli_login)
        router.add_get("/auth/cli-poll", self._cli_poll)
        router.add_post("/oauth/token", self._token)
        router.add_post("/oauth/revoke", self._revoke)
        router.add_get("/v1/agents", self._list_agents)
        router.add_get("/v1/hosts", self._list_hosts)
        router.add_get("/v1/projects", self._list_projects)
        router.add_post("/v1/projects", self._create_project)
        router.add_get("/v1/sessions", self._list_sessions)
        router.add_post("/v1/sessions", self._create_session)
        router.add_get("/v1/sessions/{sid}", self._get_session)
        router.add_post("/v1/sessions/{sid}/events", self._post_event)
        router.add_get("/v1/sessions/{sid}/items", self._list_items)
        router.add_get("/v1/sessions/{sid}/stream", self._stream)

    def _user(self, request: web.Request) -> str:
        if self.next_status is not None:
            status, headers = self.next_status
            self.next_status = None
            raise _STATUS_ERRORS[status](
                headers=headers,
                text=json.dumps({"error": "forced"}),
                content_type="application/json",
            )
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if self.deny_all or token not in self.valid_tokens:
            raise web.HTTPUnauthorized(
                text=json.dumps({"error": "unauthorized", "login_url": "/auth/login"}),
                content_type="application/json",
            )
        return self.valid_tokens[token]

    def _session(self, request: web.Request) -> FakeSession:
        session = self.sessions.get(request.match_info["sid"])
        if session is None:
            raise web.HTTPNotFound(
                text=json.dumps({"detail": "Session not found"}), content_type="application/json"
            )
        return session

    # ---- handlers --------------------------------------------------------

    async def _info(self, request: web.Request) -> web.Response:
        if not self.info_ok:
            return web.json_response({"detail": "Not Found"}, status=404)
        return web.json_response({"server_version": "0.25.0", "session_message_max_chars": 100000})

    async def _me(self, request: web.Request) -> web.Response:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token and token in self.valid_tokens and not self.deny_all:
            return web.json_response({"user_id": self.valid_tokens[token]})
        if self.auth_mode == "header":
            return web.json_response({"user_id": "proxy-user"})
        login_url = "/login" if self.auth_mode == "accounts" else "/auth/login"
        return web.json_response({"error": "unauthorized", "login_url": login_url}, status=401)

    async def _cli_login(self, request: web.Request) -> web.Response:
        body = await request.json()
        ticket = self._next_id("ticket")
        self.tickets[ticket] = {
            "challenge": body["code_challenge"],
            "user_id": None,
            "denied": False,
        }
        return web.json_response(
            {
                "ticket": ticket,
                "login_url": f"/auth/login?ticket={ticket}&reauth=1",
                "user_code": "ABCD-1234",
                "expires_in": 300,
            }
        )

    async def _cli_poll(self, request: web.Request) -> web.Response:
        ticket_id = request.query.get("ticket", "")
        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            return web.json_response({"error": "Ticket not found or expired"}, status=410)
        verifier = request.headers.get("X-Omnigent-Code-Verifier", "")
        if _challenge(verifier) != ticket["challenge"]:
            return web.json_response({"error": "code_verifier does not match"}, status=403)
        if ticket["denied"]:
            del self.tickets[ticket_id]
            return web.json_response({"error": "Login request was denied"}, status=410)
        if ticket["user_id"] is None:
            return web.json_response({"status": "pending"}, status=202)
        del self.tickets[ticket_id]
        creds = self.issue_credentials(ticket["user_id"])
        return web.json_response(
            {
                "token": creds["token"],
                "user_id": creds["user_id"],
                "expires_in": 28800,
                "refresh_token": creds["refresh_token"],
                "refresh_expires_at": creds["refresh_expires_at"],
            }
        )

    async def _token(self, request: web.Request) -> web.Response:
        form = await request.post()
        self.refresh_calls += 1
        refresh = str(form.get("refresh_token", ""))
        user = self.refresh_tokens.get(refresh)
        if form.get("grant_type") != "refresh_token" or user is None or self.reject_refresh:
            return web.json_response({"error": "invalid_grant"}, status=400)
        token = self._next_id("tok")
        self.valid_tokens[token] = user
        return web.json_response(
            {"access_token": token, "token_type": "Bearer", "expires_in": 3600}
        )

    async def _revoke(self, request: web.Request) -> web.Response:
        form = await request.post()
        refresh = str(form.get("refresh_token", ""))
        self.revoked.append(refresh)
        self.refresh_tokens.pop(refresh, None)
        return web.json_response({"revoked": True})

    async def _list_agents(self, request: web.Request) -> web.Response:
        self._user(request)
        after = request.query.get("after")
        start = 0
        if after:
            start = next(i for i, a in enumerate(self.agents) if a["id"] == after) + 1
        page = self.agents[start : start + self.agent_page_size]
        return web.json_response(
            {
                "object": "list",
                "data": page,
                "has_more": start + len(page) < len(self.agents),
                "last_id": page[-1]["id"] if page else None,
            }
        )

    async def _list_hosts(self, request: web.Request) -> web.Response:
        self._user(request)
        return web.json_response({"hosts": self.hosts})

    async def _list_projects(self, request: web.Request) -> web.Response:
        self._user(request)
        after = request.query.get("after")
        start = 0
        if after:
            start = next(i for i, p in enumerate(self.projects) if p["id"] == after) + 1
        limit = min(int(request.query.get("limit", "100")), self.project_page_size)
        return web.json_response({"object": "list", "data": self.projects[start : start + limit]})

    async def _create_project(self, request: web.Request) -> web.Response:
        self._user(request)
        body = await request.json()
        project = {"id": self._next_id("proj"), "name": body["name"], "created_at": 1}
        self.projects.append(project)
        return web.json_response(project, status=201)

    async def _list_sessions(self, request: web.Request) -> web.Response:
        self._user(request)
        project = request.query.get("project")
        rows = [
            s.row() for s in self.sessions.values() if project is None or s.project_id == project
        ]
        after = request.query.get("after")
        if after:
            rows = rows[next(index for index, row in enumerate(rows) if row["id"] == after) + 1:]
        limit = min(int(request.query.get("limit", "50")), self.session_page_size)
        page = rows[:limit]
        return web.json_response({"object": "list", "data": page, "has_more": len(rows) > limit, "last_id": page[-1]["id"] if page else None})

    async def _create_session(self, request: web.Request) -> web.Response:
        self._user(request)
        body = await request.json()
        self.created_payloads.append(body)
        session = self.add_session(
            project_id=body.get("project_id"),
            agent_id=body["agent_id"],
            title=body.get("title") or "Untitled",
        )
        session.permission_mode = body.get("permission_mode") or session.permission_mode
        return web.json_response(session.row(), status=201)

    async def _get_session(self, request: web.Request) -> web.Response:
        self._user(request)
        return web.json_response(self._session(request).row())

    async def _post_event(self, request: web.Request) -> web.Response:
        self._user(request)
        session = self._session(request)
        body = await request.json()
        session.events.append(body)
        if body["type"] == "interrupt":
            return web.json_response({"queued": False}, status=202)
        if self.next_receipt is not None:
            receipt, self.next_receipt = self.next_receipt, None
            self.emit(session.id, "response.completed", {"response": {"id": "deny-sentinel", "output": []}})
            return web.json_response(receipt, status=202)
        item_id = self._next_id("item")
        text = body["data"]["content"][0]["text"]
        session.items.append(
            {
                "id": item_id,
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            }
        )
        session.status = "running"
        self.emit(session.id, "session.input.consumed", {"data": {
            "item_id": item_id, "cleared_pending_id": f"pending-{item_id}" if self.omit_item_id else None,
            "type": "message", "data": {"role": "user"},
        }})
        response_id = self._next_id("resp")
        self.emit(session.id, "response.created", {"response": {"id": response_id}})
        reply = session.replies.popleft() if session.replies else self.default_reply
        if reply is not None:
            task = asyncio.create_task(self._play(session, reply, response_id))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        if self.omit_item_id:
            return web.json_response(
                {"queued": True, "pending_id": f"pending-{item_id}"}, status=202
            )
        return web.json_response({"queued": True, "item_id": item_id}, status=202)

    async def _play(self, session: FakeSession, reply: Reply, response_id: str) -> None:
        async with session.lock:
            await asyncio.sleep(reply.delay)
            for delta in reply.deltas:
                self.emit(session.id, "response.output_text.delta", {"delta": delta})
                await asyncio.sleep(0)
            final = reply.final if reply.final is not None else "".join(reply.deltas)
            if reply.status == "completed":
                self.add_assistant_item(session.id, final)
            session.status = "idle"
            if reply.drop_stream:
                self.drop_streams(session.id)
                return
            event_type = f"response.{reply.status}"
            output = (
                [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": final}],
                    }
                ]
                if reply.status == "completed"
                else []
            )
            response = {
                "id": response_id,
                "status": reply.status,
                "output": output,
                "error": {"message": reply.error} if reply.error else None,
            }
            self.emit(session.id, event_type, {"response": response})

    async def _list_items(self, request: web.Request) -> web.Response:
        self._user(request)
        session = self._session(request)
        items = list(session.items)
        if request.query.get("order") == "desc":
            items.reverse()
        after = request.query.get("after")
        if after:
            items = items[next(index for index, item in enumerate(items) if item["id"] == after) + 1:]
        limit = int(request.query.get("limit", "100"))
        page = items[:limit]
        return web.json_response({"object": "list", "data": page, "has_more": len(items) > limit, "last_id": page[-1]["id"] if page else None})

    async def _stream(self, request: web.Request) -> web.StreamResponse:
        self._user(request)
        session = self._session(request)
        if self.stream_delay:
            await asyncio.sleep(self.stream_delay)
        queue: asyncio.Queue[Any] = asyncio.Queue()
        self._streams.setdefault(session.id, []).append(queue)
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        try:
            await response.prepare(request)
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), 0.05)
                except TimeoutError:
                    # aiohttp doesn't cancel handlers when the client goes away; notice it here.
                    if request.transport is None or request.transport.is_closing():
                        break
                    continue
                if item is _DONE:
                    await response.write(b"data: [DONE]\n\n")
                    break
                if item is _DROP:
                    break
                event_type, data = item
                await response.write(f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode())
        except ConnectionResetError, asyncio.CancelledError:
            pass
        finally:
            self._streams[session.id].remove(queue)
        return response
