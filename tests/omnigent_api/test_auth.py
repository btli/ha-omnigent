"""Sign-in and refresh tests against the fake server."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time

import aiohttp
import pytest

from custom_components.omnigent.omnigent_api.auth import (
    TokenSource,
    fetch_server_info,
    generate_pkce,
    normalize_server_url,
    poll_login,
    probe_auth_mode,
    revoke,
    start_login,
)
from custom_components.omnigent.omnigent_api.errors import (
    AuthExpired,
    LoginExpired,
    UnsupportedServer,
)
from custom_components.omnigent.omnigent_api.models import AuthMode, Credentials, LoginTicket

from ..fake_omnigent import FakeOmnigent


def test_normalize_server_url() -> None:
    assert normalize_server_url(" https://omnigent.example.com/ ") == "https://omnigent.example.com"
    assert (
        normalize_server_url("https://omnigent.example.com/base//")
        == "https://omnigent.example.com/base"
    )
    with pytest.raises(UnsupportedServer):
        normalize_server_url("omnigent.example.com")


def test_pkce_pair() -> None:
    verifier, challenge = generate_pkce()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge == expected.decode()


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("oidc", AuthMode.OIDC), ("accounts", AuthMode.ACCOUNTS), ("header", AuthMode.HEADER)],
)
async def test_probe_auth_mode(
    omnigent: FakeOmnigent, http_session: aiohttp.ClientSession, mode: str, expected: AuthMode
) -> None:
    omnigent.auth_mode = mode
    assert await probe_auth_mode(http_session, omnigent.url) is expected


async def test_server_info(omnigent: FakeOmnigent, http_session: aiohttp.ClientSession) -> None:
    info = await fetch_server_info(http_session, omnigent.url)
    assert info.server_version == "0.25.0"
    omnigent.info_ok = False
    with pytest.raises(UnsupportedServer):
        await fetch_server_info(http_session, omnigent.url)


async def test_login_pending_then_approved(
    omnigent: FakeOmnigent, http_session: aiohttp.ClientSession
) -> None:
    ticket = await start_login(http_session, omnigent.url)
    assert ticket.login_url.startswith(omnigent.url + "/auth/login?ticket=")
    assert ticket.user_code == "ABCD-1234"
    assert await poll_login(http_session, omnigent.url, ticket) is None
    omnigent.approve_login("user-1")
    creds = await poll_login(http_session, omnigent.url, ticket, now=lambda: 1000.0)
    assert creds is not None
    assert creds.user_id == "user-1"
    assert creds.expires_at == 1000.0 + 28800
    assert creds.token in omnigent.valid_tokens
    assert creds.refresh_token in omnigent.refresh_tokens


async def test_login_denied(omnigent: FakeOmnigent, http_session: aiohttp.ClientSession) -> None:
    ticket = await start_login(http_session, omnigent.url)
    omnigent.deny_login()
    with pytest.raises(LoginExpired):
        await poll_login(http_session, omnigent.url, ticket)


async def test_login_wrong_verifier(
    omnigent: FakeOmnigent, http_session: aiohttp.ClientSession
) -> None:
    ticket = await start_login(http_session, omnigent.url)
    forged = LoginTicket(
        ticket=ticket.ticket,
        login_url=ticket.login_url,
        user_code=ticket.user_code,
        expires_in=ticket.expires_in,
        code_verifier="x" * 64,
    )
    with pytest.raises(LoginExpired) as err:
        await poll_login(http_session, omnigent.url, forged)
    assert err.value.status == 403


def _near_expiry(omnigent: FakeOmnigent) -> Credentials:
    data = omnigent.issue_credentials("user-1")
    data["expires_at"] = time.time() + 10
    return Credentials.from_dict(data)


async def test_concurrent_get_token_refreshes_once(
    omnigent: FakeOmnigent, http_session: aiohttp.ClientSession
) -> None:
    updates: list[Credentials] = []
    source = TokenSource(
        http_session, omnigent.url, _near_expiry(omnigent), on_update=updates.append
    )
    tokens = await asyncio.gather(*(source.get_token() for _ in range(5)))
    assert omnigent.refresh_calls == 1
    assert len(set(tokens)) == 1
    assert tokens[0] in omnigent.valid_tokens
    assert len(updates) == 1
    assert updates[0].refresh_token == source.credentials.refresh_token


async def test_force_refresh_with_stale_token_reuses_new_one(
    omnigent: FakeOmnigent, http_session: aiohttp.ClientSession
) -> None:
    creds = Credentials.from_dict(omnigent.issue_credentials("user-1"))
    source = TokenSource(http_session, omnigent.url, creds)
    fresh = await source.force_refresh(creds.token)
    again = await source.force_refresh(creds.token)
    assert fresh == again
    assert omnigent.refresh_calls == 1


async def test_rejected_refresh_raises_auth_expired(
    omnigent: FakeOmnigent, http_session: aiohttp.ClientSession
) -> None:
    omnigent.reject_refresh = True
    source = TokenSource(http_session, omnigent.url, _near_expiry(omnigent))
    with pytest.raises(AuthExpired):
        await source.get_token()


async def test_revoke(omnigent: FakeOmnigent, http_session: aiohttp.ClientSession) -> None:
    creds = omnigent.issue_credentials("user-1")
    await revoke(http_session, omnigent.url, creds["refresh_token"])
    assert omnigent.revoked == [creds["refresh_token"]]
