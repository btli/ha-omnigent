"""Typed REST and SSE calls the integration makes to an Omnigent server."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any
from urllib.parse import quote

import aiohttp

from .auth import REQUEST_TIMEOUT, TRANSPORT_ERRORS, TokenSource, read_json_object
from .errors import (
    AuthExpired,
    CannotConnect,
    NotFound,
    OmnigentApiError,
    RateLimited,
    ServerError,
    UnsupportedServer,
)
from .models import MANAGED_HOST, Agent, Host, Project, SendReceipt, SessionInfo
from .sse import StreamEvent, iter_sse_events, message_text

_LOGGER = logging.getLogger(__name__)
_PROJECT_PAGE_SIZE = 100
_STREAM_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=120)


def _error_message(body: object, fallback: str) -> str:
    if isinstance(body, dict):
        for key in ("error", "detail", "message"):
            value = body.get(key)
            if isinstance(value, str) and value:
                return value
    return fallback


def raise_for_status(status: int, body: object, headers: Mapping[str, str]) -> None:
    """Map a non-2xx response to the client's error types."""
    if 200 <= status < 300:
        return
    message = _error_message(body, f"HTTP {status}")
    if status == 404:
        raise NotFound(message, status=status)
    if status == 429:
        retry = headers.get("Retry-After")
        try:
            retry_after = float(retry) if retry is not None else None
        except ValueError:
            retry_after = None
        raise RateLimited(message, retry_after=retry_after)
    if status >= 500:
        raise ServerError(message, status=status)
    raise OmnigentApiError(message, status=status)


class OmnigentClient:
    """REST client. The only place outside ``auth.py`` that does HTTP."""

    def __init__(
        self, session: aiohttp.ClientSession, server_url: str, tokens: TokenSource
    ) -> None:
        self._session = session
        self._url = server_url
        self._tokens = tokens

    @property
    def server_url(self) -> str:
        return self._url

    def session_url(self, session_id: str) -> str:
        return f"{self._url}/c/{quote(session_id, safe='')}"

    async def _send(
        self,
        method: str,
        path: str,
        token: str,
        params: Mapping[str, str] | None,
        json_body: object,
    ) -> tuple[int, Any, dict[str, str]]:
        try:
            async with self._session.request(
                method,
                f"{self._url}{path}",
                params=params,
                json=json_body,
                headers={"Authorization": f"Bearer {token}"},
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            ) as resp:
                _LOGGER.debug("%s %s -> %s", method, path, resp.status)
                try:
                    body = await resp.json(content_type=None)
                except aiohttp.ContentTypeError, ValueError:
                    body = None
                return resp.status, body, dict(resp.headers)
        except TRANSPORT_ERRORS as err:
            raise CannotConnect(f"{method} {path}: {err}") from err

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: object = None,
    ) -> Any:
        token = await self._tokens.get_token()
        status, body, headers = await self._send(method, path, token, params, json_body)
        if status == 401:
            token = await self._tokens.force_refresh(token)
            status, body, headers = await self._send(method, path, token, params, json_body)
            if status == 401:
                raise AuthExpired("Omnigent rejected the refreshed token", status=401)
        raise_for_status(status, body, headers)
        return body

    async def _request_object(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        body = await self._request(method, path, **kwargs)
        if not isinstance(body, dict):
            raise ServerError(f"{method} {path}: expected a JSON object")
        return body

    async def get_me(self) -> dict[str, Any]:
        return await self._request_object("GET", "/v1/me")

    async def list_agents(self) -> list[Agent]:
        agents: list[Agent] = []
        after: str | None = None
        while True:
            params = {"limit": "100"} if after is None else {"limit": "100", "after": after}
            body = await self._request_object("GET", "/v1/agents", params=params)
            agents.extend(Agent.from_json(a) for a in body.get("data") or [])
            if any(agent.harness is None for agent in agents):
                raise UnsupportedServer("Agent discovery must include harness metadata")
            last_id = body.get("last_id")
            if not body.get("has_more") or not isinstance(last_id, str):
                return agents
            after = last_id

    async def list_hosts(self) -> list[Host]:
        body = await self._request_object("GET", "/v1/hosts")
        return [Host.from_json(h) for h in body.get("hosts") or [] if h.get("host_id")]

    async def list_projects(self) -> list[Project]:
        """All projects, following ``after`` paging while pages come back full."""
        projects: list[Project] = []
        seen: set[str] = set()
        after: str | None = None
        while True:
            params = {"limit": str(_PROJECT_PAGE_SIZE)}
            if after is not None:
                params["after"] = after
            body = await self._request_object("GET", "/v1/projects", params=params)
            rows = body.get("data") or []
            page = [Project.from_json(p) for p in rows]
            new = [p for p in page if p.id not in seen]
            seen.update(p.id for p in new)
            projects.extend(new)
            if len(page) < _PROJECT_PAGE_SIZE or not new:
                return projects
            after = page[-1].id

    async def create_project(self, name: str) -> Project:
        body = await self._request_object("POST", "/v1/projects", json_body={"name": name})
        return Project(id=str(body["id"]), name=str(body.get("name") or name))

    async def ensure_project(self, name: str) -> Project:
        """Return the project named ``name`` (case-insensitive), creating it if missing."""
        wanted = name.casefold()
        for project in await self.list_projects():
            if project.name.casefold() == wanted:
                return project
        return await self.create_project(name)

    async def create_session(
        self,
        *,
        agent_id: str,
        host_id: str,
        workspace: str | None,
        project_id: str,
        permission_mode: str | None,
        title: str | None,
        labels: Mapping[str, str],
    ) -> str:
        payload: dict[str, Any] = {
            "agent_id": agent_id,
            "project_id": project_id,
            "labels": dict(labels),
        }
        if host_id == MANAGED_HOST:
            payload["host_type"] = "managed"
        else:
            payload["host_id"] = host_id
        if workspace:
            payload["workspace"] = workspace
        if permission_mode:
            payload["permission_mode"] = permission_mode
        if title:
            payload["title"] = title
        body = await self._request_object("POST", "/v1/sessions", json_body=payload)
        return str(body["id"])

    async def send_message(self, session_id: str, text: str, *, stable_id: str | None = None) -> SendReceipt:
        event = {
            "type": "message",
            "data": {"role": "user", "content": [{"type": "input_text", "text": text}]},
        }
        if stable_id is not None:
            event["data"]["stable_id"] = stable_id
        body = await self._request(
            "POST", f"/v1/sessions/{quote(session_id, safe='')}/events", json_body=event
        )
        if not isinstance(body, dict) or not isinstance(body.get("queued"), bool):
            raise ServerError("Message receipt is missing acceptance status")
        return SendReceipt(
            queued=body["queued"],
            item_id=body.get("item_id") if isinstance(body.get("item_id"), str) else None,
            pending_id=body.get("pending_id") if isinstance(body.get("pending_id"), str) else None,
            denied=body.get("denied") is True,
            rejected=body.get("rejected") is True,
            reason=body.get("reason") if isinstance(body.get("reason"), str) else None,
        )

    async def interrupt(self, session_id: str) -> None:
        await self._request(
            "POST",
            f"/v1/sessions/{quote(session_id, safe='')}/events",
            json_body={"type": "interrupt"},
        )

    async def get_session(self, session_id: str) -> SessionInfo:
        body = await self._request_object(
            "GET", f"/v1/sessions/{quote(session_id, safe='')}", params={"include_liveness": "true"}
        )
        return SessionInfo.from_json(body)

    async def list_sessions(self, project_id: str, *, limit: int = 50) -> list[SessionInfo]:
        params = {
            "project": project_id,
            "limit": str(limit),
            "order": "desc",
            "sort_by": "updated_at",
            "kind": "any",
        }
        sessions: list[SessionInfo] = []
        seen: set[str] = set()
        while True:
            body = await self._request_object("GET", "/v1/sessions", params=params)
            rows = body.get("data") or []
            if any("pending_elicitations_revision" not in row for row in rows):
                raise UnsupportedServer("Session discovery requires approval revisions")
            page = [SessionInfo.from_json(row) for row in rows]
            sessions.extend(row for row in page if row.id not in seen)
            seen.update(row.id for row in page)
            if not body.get("has_more"):
                return sessions
            cursor = body.get("last_id")
            if not isinstance(cursor, str) or params.get("after") == cursor:
                raise ServerError("Session pagination did not advance")
            params["after"] = cursor

    async def session_items(self, session_id: str) -> list[dict[str, Any]]:
        """Page chronological history; bound recovery work rather than silently truncating it."""
        params = {"order": "asc", "limit": "100"}
        items: list[dict[str, Any]] = []
        for _page in range(100):
            body = await self._request_object("GET", f"/v1/sessions/{quote(session_id, safe='')}/items", params=params)
            items.extend(body.get("data") or [])
            if not body.get("has_more"):
                return items
            cursor = body.get("last_id")
            if not isinstance(cursor, str) or params.get("after") == cursor:
                raise ServerError("History pagination did not advance")
            params["after"] = cursor
        raise ServerError("History exceeds the recovery budget; open the session in Omnigent")

    async def latest_assistant_text(
        self, session_id: str, *, after_item_id: str | None = None
    ) -> str | None:
        """Newest assistant message text, or ``None`` if none came after ``after_item_id``."""
        body = await self._request_object(
            "GET",
            f"/v1/sessions/{quote(session_id, safe='')}/items",
            params={"order": "desc", "limit": "30"},
        )
        for item in body.get("data") or []:
            if after_item_id is not None and item.get("id") == after_item_id:
                return None
            if item.get("type") == "message" and item.get("role") == "assistant":
                text = message_text(item)
                if text:
                    return text
        return None

    async def stream_events(
        self, session_id: str, *, on_connected: Callable[[], None] | None = None
    ) -> AsyncIterator[StreamEvent]:
        """Live session events. Ends at ``[DONE]``; raises on transport or HTTP errors."""
        token = await self._tokens.get_token()
        path = f"/v1/sessions/{quote(session_id, safe='')}/stream"
        refreshed = False
        try:
            while True:
                async with self._session.get(
                    f"{self._url}{path}",
                    headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
                    timeout=_STREAM_TIMEOUT,
                    allow_redirects=False,
                ) as resp:
                    _LOGGER.debug("GET %s -> %s", path, resp.status)
                    if resp.status == 401:
                        if refreshed:
                            raise AuthExpired("Omnigent rejected the refreshed token", status=401)
                        token = await self._tokens.force_refresh(token)
                        refreshed = True
                        continue
                    if resp.status >= 300:
                        raise_for_status(
                            resp.status, await read_json_object(resp), dict(resp.headers)
                        )
                    if on_connected is not None:
                        on_connected()
                    async for event in iter_sse_events(resp.content.iter_any()):
                        yield event
                    return
        except TRANSPORT_ERRORS as err:
            raise CannotConnect(f"GET {path}: {err}") from err
