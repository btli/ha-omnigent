"""Sign-in and token refresh against an Omnigent server (OIDC CLI-ticket flow)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import secrets
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from .errors import AuthExpired, CannotConnect, LoginExpired, ServerError, UnsupportedServer
from .models import AuthMode, Credentials, LoginTicket, ServerInfo

REFRESH_MARGIN_SECONDS = 300
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
TRANSPORT_ERRORS = (aiohttp.ClientError, TimeoutError)


def normalize_server_url(url: str) -> str:
    """Strip whitespace and trailing slashes; require an http(s) URL with a host."""
    cleaned = url.strip().rstrip("/")
    parts = urlsplit(cleaned)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise UnsupportedServer("Enter an HTTPS server address without credentials, query or fragment")
    try:
        loopback = parts.hostname == "localhost" or ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        loopback = False
    if parts.scheme == "http" and not loopback:
        raise UnsupportedServer("HTTPS is required except for loopback servers")
    return cleaned


def generate_pkce() -> tuple[str, str]:
    """Return a PKCE ``(verifier, S256 challenge)`` pair."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


async def read_json_object(resp: aiohttp.ClientResponse) -> dict[str, Any]:
    """Decode a JSON object body; anything else becomes an empty dict."""
    try:
        body = await resp.json(content_type=None)
    except aiohttp.ContentTypeError, ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _optional_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


async def fetch_server_info(session: aiohttp.ClientSession, server_url: str) -> ServerInfo:
    """Confirm the server is Omnigent (``GET /v1/info`` is unauthenticated)."""
    try:
        async with session.get(f"{server_url}/v1/info", timeout=REQUEST_TIMEOUT) as resp:
            status = resp.status
            body = await read_json_object(resp)
    except TRANSPORT_ERRORS as err:
        raise CannotConnect(str(err)) from err
    version = body.get("server_version")
    if status != 200 or not isinstance(version, str):
        raise UnsupportedServer("Not an Omnigent server", status=status)
    max_chars = body.get("session_message_max_chars")
    return ServerInfo(
        server_version=version, message_max_chars=max_chars if isinstance(max_chars, int) else None
    )


async def probe_auth_mode(session: aiohttp.ClientSession, server_url: str) -> AuthMode:
    """Read the auth mode from an unauthenticated ``GET /v1/me``."""
    try:
        async with session.get(f"{server_url}/v1/me", timeout=REQUEST_TIMEOUT) as resp:
            status = resp.status
            body = await read_json_object(resp)
    except TRANSPORT_ERRORS as err:
        raise CannotConnect(str(err)) from err
    if status == 200:
        return AuthMode.HEADER
    if status != 401:
        raise UnsupportedServer(f"Unexpected /v1/me status {status}", status=status)
    if body.get("login_url") == "/auth/login":
        return AuthMode.OIDC
    if body.get("login_url") == "/login":
        return AuthMode.ACCOUNTS
    raise UnsupportedServer("Unknown authentication mode")


async def start_login(session: aiohttp.ClientSession, server_url: str) -> LoginTicket:
    """Create a CLI login ticket the user approves in a browser."""
    verifier, challenge = generate_pkce()
    try:
        async with session.post(
            f"{server_url}/auth/cli-login",
            json={"code_challenge": challenge, "code_challenge_method": "S256"},
            allow_redirects=False,
            timeout=REQUEST_TIMEOUT,
        ) as resp:
            status = resp.status
            body = await read_json_object(resp)
    except TRANSPORT_ERRORS as err:
        raise CannotConnect(str(err)) from err
    ticket = body.get("ticket")
    login_url = body.get("login_url")
    if status != 200 or not isinstance(ticket, str) or not isinstance(login_url, str):
        raise ServerError(f"Sign-in could not start (HTTP {status})", status=status)
    if login_url.startswith("/"):
        login_url = server_url + login_url
    expires_in = body.get("expires_in")
    return LoginTicket(
        ticket=ticket,
        login_url=login_url,
        user_code=str(body.get("user_code") or ""),
        expires_in=expires_in if isinstance(expires_in, int) else 300,
        code_verifier=verifier,
    )


async def poll_login(
    session: aiohttp.ClientSession,
    server_url: str,
    ticket: LoginTicket,
    *,
    now: Callable[[], float] = time.time,
) -> Credentials | None:
    """Return credentials once approved, ``None`` while pending."""
    try:
        async with session.get(
            f"{server_url}/auth/cli-poll",
            params={"ticket": ticket.ticket},
            headers={"X-Omnigent-Code-Verifier": ticket.code_verifier},
            allow_redirects=False,
            timeout=REQUEST_TIMEOUT,
        ) as resp:
            status = resp.status
            body = await read_json_object(resp)
    except TRANSPORT_ERRORS as err:
        raise CannotConnect(str(err)) from err
    if status == 202:
        return None
    if status in (403, 410):
        raise LoginExpired(str(body.get("error") or "Sign-in expired or was denied"), status=status)
    token = body.get("token")
    user_id = body.get("user_id")
    if status != 200 or not isinstance(token, str) or not isinstance(user_id, str):
        raise ServerError(f"Sign-in poll failed (HTTP {status})", status=status)
    refresh = body.get("refresh_token")
    return Credentials(
        user_id=user_id,
        token=token,
        expires_at=now() + (_optional_float(body.get("expires_in")) or 3600.0),
        refresh_token=refresh if isinstance(refresh, str) else None,
        refresh_expires_at=_optional_float(body.get("refresh_expires_at")),
    )


class TokenSource:
    """Hands out a valid session token, refreshing it at most once at a time."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        server_url: str,
        credentials: Credentials,
        *,
        on_update: Callable[[Credentials], None] | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._session = session
        self._url = server_url
        self._creds = credentials
        self._on_update = on_update
        self._now = now
        self._lock = asyncio.Lock()

    @property
    def credentials(self) -> Credentials:
        return self._creds

    def _fresh(self) -> bool:
        return self._creds.expires_at - self._now() > REFRESH_MARGIN_SECONDS

    async def get_token(self) -> str:
        if self._fresh():
            return self._creds.token
        return await self._refresh(self._creds.token)

    async def force_refresh(self, stale_token: str) -> str:
        """Refresh after the server rejected ``stale_token`` (unless someone already did)."""
        return await self._refresh(stale_token)

    async def _refresh(self, stale_token: str) -> str:
        async with self._lock:
            if self._creds.token != stale_token and self._fresh():
                return self._creds.token
            refresh = self._creds.refresh_token
            if not refresh:
                raise AuthExpired("No refresh token; sign in again")
            try:
                async with self._session.post(
                    f"{self._url}/oauth/token",
                    data={"grant_type": "refresh_token", "refresh_token": refresh},
                    allow_redirects=False,
                    timeout=REQUEST_TIMEOUT,
                ) as resp:
                    status = resp.status
                    body = await read_json_object(resp)
            except TRANSPORT_ERRORS as err:
                raise CannotConnect(str(err)) from err
            if status in (400, 401, 403, 404):
                raise AuthExpired(f"Refresh rejected (HTTP {status})", status=status)
            access = body.get("access_token")
            if status != 200 or not isinstance(access, str):
                raise ServerError(f"Refresh failed (HTTP {status})", status=status)
            new_refresh = body.get("refresh_token")
            self._creds = replace(
                self._creds,
                token=access,
                grant_bound=True,
                expires_at=self._now() + (_optional_float(body.get("expires_in")) or 3600.0),
                refresh_token=new_refresh if isinstance(new_refresh, str) else refresh,
                refresh_expires_at=_optional_float(body.get("refresh_expires_at"))
                or self._creds.refresh_expires_at,
            )
            if self._on_update is not None:
                self._on_update(self._creds)
            return access


async def revoke(session: aiohttp.ClientSession, server_url: str, refresh_token: str) -> None:
    """Revoke a login grant so its refresh token stops working."""
    try:
        async with session.post(
            f"{server_url}/oauth/revoke",
            data={"refresh_token": refresh_token},
            allow_redirects=False,
            timeout=REQUEST_TIMEOUT,
        ) as resp:
            if resp.status != 200:
                raise ServerError(f"Revocation failed (HTTP {resp.status})", status=resp.status)
    except TRANSPORT_ERRORS as err:
        raise CannotConnect(str(err)) from err
