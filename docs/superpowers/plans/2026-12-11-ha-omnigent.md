# ha-omnigent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `btli/ha-omnigent`, a HACS custom integration (domain `omnigent`). It lets Home Assistant Assist, automations and dashboards use Omnigent agents through the Omnigent server's HTTP + SSE API.

**Architecture:** A pure-Python client package, `custom_components/omnigent/omnigent_api/`, does all HTTP work and has no Home Assistant imports. On top of it sit three HA-side modules: `policy.py` (the only "may HA touch this?" gate), `session_tracker.py` (the only opener of SSE streams, which owns turn state and persistence) and `text.py` (speech formatting). The HA features are a config flow, an options flow, actions, a conversation agent, an LLM API, entities, an announcer and diagnostics. Each reads from the tracker and never talks to the server directly, except for discovery lists in flows.

**Tech Stack:** Python 3.14 and Home Assistant 2026.8. `aiohttp` comes from HA; the integration has no PyPI requirements. Tests use `pytest-homeassistant-custom-component==0.13.357`, which pins `homeassistant==2026.8.3`, and an in-process aiohttp fake Omnigent server. Tooling: `ruff`, `mypy --strict` (on `omnigent_api` only), `hassfest` and the HACS action.

**Spec:** `docs/superpowers/specs/2026-12-08-ha-omnigent-design.md`

## Global Constraints

- Minimum Home Assistant `2026.8.0`. Python `>=3.14.2` (HA 2026.8 requires it).
- Domain `omnigent`. Repo `btli/ha-omnigent`, installed through HACS as a custom repository.
- `manifest.json` `"requirements": []`. Do not depend on `omnigent-client`; it can't install alongside HA 2026.8 (see the spec).
- `custom_components/omnigent/omnigent_api/` never imports `homeassistant`.
- Sign in **as the user** with `POST /auth/cli-login` and `GET /auth/cli-poll` (PKCE S256, verifier in the `X-Omnigent-Code-Verifier` header). Support only OIDC-mode servers.
- Refresh with `POST /oauth/token` (`grant_type=refresh_token`) when the token has < 5 minutes left or after a 401. Only one refresh may be in flight. Revoke with `POST /oauth/revoke` (`refresh_token=…`) when the entry is removed.
- Never offer or send approval-skipping permission modes: `bypassPermissions`, `dontAsk`, `full-access`, `bypass`, `yolo`, `skip`, `dangerous`.
- Never resolve approvals. Never call HA services on Omnigent's behalf (announce and notify for HA's own results are the only service calls). Never put HA state in prompts. No file uploads.
- Defaults:
  - voice wait 8 s (range 3–20);
  - background tracking limit 30 min (5–240);
  - new session after 60 idle minutes;
  - home project "Home Assistant";
  - spoken summary ≤ 300 characters;
  - coordinator poll 60 s;
  - stream reconnect backoff capped at 60 s, with jitter;
  - login poll every 2 s;
  - sign-in-expiry repair 14 days before `refresh_expires_at`.
- Tokens never appear in logs or diagnostics. Request logging records only method, path and status.
- Tests and fixtures use generic names only: `https://omnigent.example.com`, `user-1`, `agent-claude`, `host-1` and so on. No real hostnames, IPs or account names.
- Every commit is authored by the repo's configured identity (`15131870+btli@users.noreply.github.com`) and its message ends with the line `Co-authored-by: Isaac <no-reply@databricks.com>`. Never use `--no-verify`.

## Spec refinements found while planning

These came from reading Omnigent's code and HA 2026.8's code. Each is consistent with the spec; implement them as written here.

1. **Auth mode** comes from an unauthenticated `GET /v1/me`: a 401 with `login_url == "/auth/login"` means OIDC, `"/login"` means accounts mode and a 200 means header mode. This matches Omnigent's Slack integration. `GET /v1/info` only proves the server is Omnigent (`server_version`).
2. **Sessions HA creates** carry the label `ha_omnigent.entry_id=<entry id>`. `GET /v1/sessions/{id}` is called with `include_liveness=true` so `runner_online` is filled in.
3. **`/v1/inbox/items` is not used.** Approvals come from `response.elicitation_request` stream events and from `pending_elicitations_count` on `GET /v1/sessions?project=…` rows.
4. **Background announcements:** the announcer speaks or notifies only for `voice` and `tool` turns. Turns started by actions report through events and action responses, so automations decide what to do.
5. **Permission modes offered:** agent default, `default`, `plan`, `acceptEdits`, `ask-for-approval`, `read-only`, `ask`, `normal`, `accept-edits`. Auto-approving modes (`auto`, `approve-for-me`, `auto-review`, `smart`) are left out along with the approval-skipping set.
6. **Session links** are `{server_url}/c/{session_id}`.
7. **Busy sessions:** if HA messages a session that is already mid-reply, the tracker ignores that in-progress reply's deltas and its first finish.

## Review Focus

These are inputs and conditions the spec implies but no spec test covers. Each has a test added to the task named.

1. **Server URL typed with a trailing slash** (`https://omnigent.example.com/`). Expect it to be normalized, so the unique ID and stored URL have no slash and re-adding the same account aborts as already configured. Test in Task 5.
2. **Two requests to the same session back-to-back.** Expect each reply to pair with its own request, in order. Test in Task 9.
3. **The stream closes with no terminal event** (server restart, proxy timeout). Expect the tracker to catch up from `/items` and finish the turn with the right text. Test in Task 9.
4. **The allowlist is edited so a conversation agent's Omnigent agent is no longer allowed.** Expect a spoken refusal, not an exception or a stuck pipeline. Test in Task 11.
5. **A long, markdown-heavy reply.** Expect spoken text to have no markdown, be at most 300 characters and be cut at a word boundary with "…". Test in Task 9 (`text.py`).

## File structure

```
ha-omnigent/
  .github/workflows/ci.yml          # pytest, ruff, mypy, hassfest, HACS (Task 5)
  .gitignore
  README.md                         # install, setup, limits (Task 15)
  hacs.json                         # Task 5
  pyproject.toml                    # tool config: pytest, ruff, mypy (Task 1)
  requirements_test.txt             # Task 1
  scripts/refresh_fixtures.py       # re-record contract fixtures from a real server (Task 15)
  custom_components/omnigent/
    __init__.py                     # setup/unload/remove, runtime data (Task 5; extended 7, 9, 10, 11, 12, 13, 14)
    manifest.json                   # Task 5
    const.py                        # all constants (Task 5)
    config_flow.py                  # user, login progress, reauth (5); options (6); subentry hook (11)
    options_flow.py                 # allowlist, launch targets, timings, notify (Task 6)
    signin.py                       # sign-in-expiry repair issue (Task 7)
    policy.py                       # the reach gate (Task 8)
    text.py                         # speech formatting (Task 9)
    session_tracker.py              # turns, streams, persistence, approvals (Task 9)
    error_map.py                    # API errors → HA exceptions / spoken text (Task 10)
    services.py, services.yaml      # actions (Task 10)
    conversation.py                 # conversation entity + subentry flow (Task 11)
    llm_api.py                      # LLM API "Omnigent" (Task 12)
    coordinator.py                  # 60 s poll: approvals, connectivity (Task 13)
    entity.py                       # shared device info (Task 13)
    sensor.py, binary_sensor.py, event.py   # Task 13
    announcer.py                    # background announce / notify (Task 14)
    diagnostics.py                  # Task 14
    strings.json                    # all UI strings (Task 5)
    translations/en.json            # copy of strings.json (Task 5)
    omnigent_api/
      __init__.py                   # re-exports (Task 4)
      errors.py, models.py          # Task 1
      auth.py                       # Task 2
      sse.py                        # Task 3
      client.py                     # Task 4
  tests/
    __init__.py
    conftest.py                     # fixtures (Task 2; extended 5)
    fake_omnigent.py                # in-process fake server (Task 2)
    omnigent_api/  test_models.py test_auth.py test_sse.py test_client.py
    test_config_flow.py test_init.py test_options_flow.py test_signin.py test_policy.py
    test_text.py test_session_tracker.py test_services.py test_conversation.py
    test_llm_api.py test_entities.py test_announcer.py test_diagnostics.py test_strings.py
    contract/  openapi.json  fixtures/  test_openapi_contract.py  test_recorded_fixtures.py
```

## How to run things

From the repo root (`~/Projects/btli/ha-omnigent`):

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv -r requirements_test.txt
.venv/bin/pytest -q                       # all tests
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy                            # strict, omnigent_api only (configured in pyproject)
```

Never run `git commit` in the same shell command as other flags-heavy commands; keep each `git commit` in its own command.

---

## Phase 1 — Client, sign-in, setup and options

### Task 1: Repo tooling, API errors and models

**Files:**
- Create: `pyproject.toml`, `requirements_test.txt`, `.gitignore`
- Create: `custom_components/omnigent/__init__.py` (docstring only for now)
- Create: `custom_components/omnigent/omnigent_api/__init__.py` (docstring only for now)
- Create: `custom_components/omnigent/omnigent_api/errors.py`
- Create: `custom_components/omnigent/omnigent_api/models.py`
- Create: `tests/__init__.py`, `tests/omnigent_api/__init__.py`
- Test: `tests/omnigent_api/test_models.py`

**Interfaces:**
- Produces:
  - **Errors:** `OmnigentApiError(message, *, status=None)` and its subclasses `CannotConnect`, `AuthExpired`, `NotFound`, `RateLimited(message, *, retry_after: float | None)`, `ServerError`, `LoginExpired`, `UnsupportedServer` and `HostOffline`.
  - **Models:** `AuthMode` (`OIDC`, `ACCOUNTS`, `HEADER`), `ServerInfo`, `Credentials` (with `as_dict()` and `from_dict()`), `LoginTicket`, `Agent`, `Host`, `Project` and `SessionInfo`, each with `from_json()`. Also the constant `MANAGED_HOST = "managed"`.

- [ ] **Step 1: Write the tooling files**

`pyproject.toml`:

```toml
[project]
name = "ha-omnigent"
version = "0.1.0"
requires-python = ">=3.14.2"

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
testpaths = ["tests"]
pythonpath = ["."]

[tool.ruff]
line-length = 100
target-version = "py313"

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "SIM", "ASYNC"]

[tool.mypy]
python_version = "3.14"
strict = true
files = ["custom_components/omnigent/omnigent_api"]
follow_imports = "silent"
```

`requirements_test.txt`:

```
pytest-homeassistant-custom-component==0.13.357
ruff>=0.6
mypy>=1.11
```

`.gitignore`:

```
.venv/
__pycache__/
.pytest_cache/
.mypy_cache/
.ruff_cache/
*.pyc
```

`custom_components/omnigent/__init__.py` and `custom_components/omnigent/omnigent_api/__init__.py` each contain one line for now:

```python
"""The Omnigent integration."""
```

```python
"""Client for the Omnigent server API. Never import homeassistant here."""
```

`tests/__init__.py` and `tests/omnigent_api/__init__.py` are empty files.

- [ ] **Step 2: Write the failing model tests**

`tests/omnigent_api/test_models.py`:

```python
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
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/omnigent_api/test_models.py -q`
Expected: FAIL with `ModuleNotFoundError: ... omnigent_api.models`

- [ ] **Step 4: Write `errors.py`**

```python
"""Errors raised by the Omnigent client."""

from __future__ import annotations


class OmnigentApiError(Exception):
    """Base error. ``status`` is the HTTP status when there was a response."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class CannotConnect(OmnigentApiError):
    """Transport failure or timeout."""


class AuthExpired(OmnigentApiError):
    """The server rejected the credentials and refreshing them failed."""


class NotFound(OmnigentApiError):
    """The requested resource does not exist (HTTP 404)."""


class RateLimited(OmnigentApiError):
    """HTTP 429. ``retry_after`` is the server's wait in seconds, if it sent one."""

    def __init__(self, message: str, *, retry_after: float | None) -> None:
        super().__init__(message, status=429)
        self.retry_after = retry_after


class ServerError(OmnigentApiError):
    """5xx or an unexpected response shape."""


class LoginExpired(OmnigentApiError):
    """The sign-in ticket expired, was denied, or the verifier did not match."""


class UnsupportedServer(OmnigentApiError):
    """Not an Omnigent server, not an http(s) URL, or not in a supported auth mode."""


class HostOffline(OmnigentApiError):
    """The session's host is not connected, so a message would not run."""
```

- [ ] **Step 5: Write `models.py`**

```python
"""Plain data models for the fields the integration reads."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

MANAGED_HOST = "managed"


class AuthMode(StrEnum):
    """How the server authenticates users."""

    OIDC = "oidc"
    ACCOUNTS = "accounts"
    HEADER = "header"


def _optional_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


@dataclass(frozen=True, slots=True)
class ServerInfo:
    """Facts from ``GET /v1/info``."""

    server_version: str
    message_max_chars: int | None


@dataclass(frozen=True, slots=True)
class Credentials:
    """A signed-in user's session token and refresh material."""

    user_id: str
    token: str
    expires_at: float
    refresh_token: str | None = None
    refresh_expires_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Credentials:
        return cls(
            user_id=str(data["user_id"]),
            token=str(data["token"]),
            expires_at=float(data["expires_at"]),
            refresh_token=_optional_str(data.get("refresh_token")),
            refresh_expires_at=_optional_float(data.get("refresh_expires_at")),
        )


@dataclass(frozen=True, slots=True)
class LoginTicket:
    """A pending CLI-ticket sign-in."""

    ticket: str
    login_url: str
    user_code: str
    expires_in: int
    code_verifier: str


@dataclass(frozen=True, slots=True)
class Agent:
    id: str
    name: str
    description: str | None

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Agent:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=_optional_str(data.get("description")),
        )


@dataclass(frozen=True, slots=True)
class Host:
    host_id: str
    name: str
    online: bool

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Host:
        host_id = str(data["host_id"])
        return cls(
            host_id=host_id,
            name=_optional_str(data.get("name")) or host_id,
            online=data.get("status") == "online",
        )


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    name: str

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Project:
        return cls(id=str(data["id"]), name=str(data["name"]))


@dataclass(frozen=True, slots=True)
class SessionInfo:
    """A session snapshot or list row."""

    id: str
    status: str
    title: str | None
    agent_id: str | None
    agent_name: str | None
    project_id: str | None
    runner_online: bool | None
    pending_approvals: int

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> SessionInfo:
        count = data.get("pending_elicitations_count")
        if not isinstance(count, int):
            pending = data.get("pending_elicitations")
            count = len(pending) if isinstance(pending, list) else 0
        online = data.get("runner_online")
        return cls(
            id=str(data["id"]),
            status=str(data.get("status") or "idle"),
            title=_optional_str(data.get("title")),
            agent_id=_optional_str(data.get("agent_id")),
            agent_name=_optional_str(data.get("agent_name")),
            project_id=_optional_str(data.get("project_id")),
            runner_online=online if isinstance(online, bool) else None,
            pending_approvals=count,
        )
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/omnigent_api/test_models.py -q`
Expected: `4 passed`

- [ ] **Step 7: Lint, type-check and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format . && .venv/bin/mypy`
Expected: no remaining findings.

```bash
git add pyproject.toml requirements_test.txt .gitignore custom_components tests
```

```bash
git commit -m "feat: add Omnigent API errors and models

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 2: Sign-in, token refresh and the fake Omnigent server

**Files:**
- Create: `custom_components/omnigent/omnigent_api/auth.py`
- Create: `tests/fake_omnigent.py` (the complete fake; later tasks only use it)
- Create: `tests/conftest.py`
- Test: `tests/omnigent_api/test_auth.py`

**Interfaces:**
- Consumes: Task 1 errors and models.
- Produces from `auth.py`:
  - `normalize_server_url(url: str) -> str`
  - `generate_pkce() -> tuple[str, str]`
  - `read_json_object(resp) -> dict[str, Any]`
  - `REQUEST_TIMEOUT` and `TRANSPORT_ERRORS`
  - `async fetch_server_info(session, server_url) -> ServerInfo`
  - `async probe_auth_mode(session, server_url) -> AuthMode`
  - `async start_login(session, server_url) -> LoginTicket`
  - `async poll_login(session, server_url, ticket, *, now=time.time) -> Credentials | None` (`None` while pending)
  - `class TokenSource(session, server_url, credentials, *, on_update=None, now=time.time)`, with `credentials`, `async get_token() -> str` and `async force_refresh(stale_token: str) -> str`
  - `async revoke(session, server_url, refresh_token) -> None`
- Produces from `tests/fake_omnigent.py`:
  - `FakeOmnigent`, with `start()`, `stop()` and `url`.
  - Sign-in helpers: `issue_credentials(user_id="user-1", *, expires_in=3600.0) -> dict`, `expire_token(token)`, `approve_login(user_id="user-1")` and `deny_login()`.
  - Session helpers: `add_session(...) -> FakeSession`, `queue_reply(session_id, Reply)`, `add_assistant_item(session_id, text)`, `emit(session_id, event_type, data)`, `end_streams(session_id)`, `drop_streams(session_id)` and `stream_count(session_id)`.
  - Behaviour switches and counters: `auth_mode`, `info_ok`, `reject_refresh`, `deny_all`, `next_status`, `default_reply`, `agent_page_size`, `refresh_calls`, `revoked`, `created_payloads`, `sessions`, `agents`, `hosts` and `projects`.
  - `Reply(deltas, final=None, delay=0.0, drop_stream=False, status="completed", error=None)`.
- Produces from `tests/conftest.py`: the fixtures `omnigent` (a started fake) and `http_session` (an `aiohttp.ClientSession`).

- [ ] **Step 1: Write the fake server**

`tests/fake_omnigent.py`:

```python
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
            {"id": "agent-claude", "name": "Claude", "description": "Coding agent", "created_at": 1},
            {"id": "agent-codex", "name": "Codex", "description": None, "created_at": 1},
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
        self.sessions: dict[str, FakeSession] = {}
        self.created_payloads: list[dict[str, Any]] = []
        self.valid_tokens: dict[str, str] = {}
        self.refresh_tokens: dict[str, str] = {}
        self.reject_refresh = False
        self.deny_all = False
        self.refresh_calls = 0
        self.revoked: list[str] = []
        self.next_status: tuple[int, dict[str, str]] | None = None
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

    def issue_credentials(self, user_id: str = "user-1", *, expires_in: float = 3600.0) -> dict[str, Any]:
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
                headers=headers, text=json.dumps({"error": "forced"}), content_type="application/json"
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
        self.tickets[ticket] = {"challenge": body["code_challenge"], "user_id": None, "denied": False}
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
        return web.json_response({"access_token": token, "token_type": "Bearer", "expires_in": 3600})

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
        return web.json_response({"object": "list", "data": self.projects})

    async def _create_project(self, request: web.Request) -> web.Response:
        self._user(request)
        body = await request.json()
        project = {"id": self._next_id("proj"), "name": body["name"], "created_at": 1}
        self.projects.append(project)
        return web.json_response(project, status=201)

    async def _list_sessions(self, request: web.Request) -> web.Response:
        self._user(request)
        project = request.query.get("project")
        rows = [s.row() for s in self.sessions.values() if project is None or s.project_id == project]
        return web.json_response({"object": "list", "data": rows, "has_more": False})

    async def _create_session(self, request: web.Request) -> web.Response:
        self._user(request)
        body = await request.json()
        self.created_payloads.append(body)
        session = self.add_session(
            project_id=body.get("project_id"),
            agent_id=body["agent_id"],
            title=body.get("title") or "Untitled",
        )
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
        reply = session.replies.popleft() if session.replies else self.default_reply
        if reply is not None:
            task = asyncio.create_task(self._play(session, reply))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return web.json_response({"queued": True, "item_id": item_id}, status=202)

    async def _play(self, session: FakeSession, reply: Reply) -> None:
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
                [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": final}]}]
                if reply.status == "completed"
                else []
            )
            response = {
                "id": self._next_id("resp"),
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
        limit = int(request.query.get("limit", "100"))
        return web.json_response({"object": "list", "data": items[:limit], "has_more": False})

    async def _stream(self, request: web.Request) -> web.StreamResponse:
        self._user(request)
        session = self._session(request)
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
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self._streams[session.id].remove(queue)
        return response
```

- [ ] **Step 2: Write the shared fixtures**

`tests/conftest.py`:

```python
"""Shared fixtures."""

from __future__ import annotations

from collections.abc import AsyncIterator

import aiohttp
import pytest

from .fake_omnigent import FakeOmnigent


@pytest.fixture
async def omnigent() -> AsyncIterator[FakeOmnigent]:
    fake = FakeOmnigent()
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
async def http_session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session
```

- [ ] **Step 3: Write the failing auth tests**

`tests/omnigent_api/test_auth.py`:

```python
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
    assert normalize_server_url("https://omnigent.example.com/base//") == "https://omnigent.example.com/base"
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


async def test_login_wrong_verifier(omnigent: FakeOmnigent, http_session: aiohttp.ClientSession) -> None:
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
    source = TokenSource(http_session, omnigent.url, _near_expiry(omnigent), on_update=updates.append)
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
```

- [ ] **Step 4: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/omnigent_api/test_auth.py -q`
Expected: FAIL with `ModuleNotFoundError: ... omnigent_api.auth`

- [ ] **Step 5: Write `auth.py`**

```python
"""Sign-in and token refresh against an Omnigent server (OIDC CLI-ticket flow)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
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
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise UnsupportedServer("Enter a full http:// or https:// address")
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
    except (aiohttp.ContentTypeError, ValueError):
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
    return AuthMode.ACCOUNTS if body.get("login_url") == "/login" else AuthMode.OIDC


async def start_login(session: aiohttp.ClientSession, server_url: str) -> LoginTicket:
    """Create a CLI login ticket the user approves in a browser."""
    verifier, challenge = generate_pkce()
    try:
        async with session.post(
            f"{server_url}/auth/cli-login",
            json={"code_challenge": challenge, "code_challenge_method": "S256"},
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
            timeout=REQUEST_TIMEOUT,
        ):
            pass
    except TRANSPORT_ERRORS as err:
        raise CannotConnect(str(err)) from err
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/omnigent_api -q`
Expected: `17 passed` (4 model tests, 13 auth tests).

- [ ] **Step 7: Lint, type-check and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format . && .venv/bin/mypy`
Expected: no remaining findings.

```bash
git add custom_components/omnigent/omnigent_api/auth.py tests/fake_omnigent.py tests/conftest.py tests/omnigent_api/test_auth.py
```

```bash
git commit -m "feat: add CLI-ticket sign-in, token refresh and a fake Omnigent server

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 3: SSE parsing

**Files:**
- Create: `custom_components/omnigent/omnigent_api/sse.py`
- Test: `tests/omnigent_api/test_sse.py`

**Interfaces:**
- Produces from `sse.py`:
  - Event dataclasses: `TextDelta(text)`, `TurnFinished(status, text, error=None)` (status is one of `completed`, `failed`, `cancelled` or `incomplete`), `StatusChanged(status)` and `ApprovalRequested(elicitation_id, message)`. `StreamEvent` is their union.
  - `parse_event(event_type, data) -> StreamEvent | None`, `message_text(item) -> str` and `response_text(response) -> str | None`.
  - `async iter_sse_events(chunks: AsyncIterable[bytes]) -> AsyncIterator[StreamEvent]`

- [ ] **Step 1: Write the failing SSE tests**

`tests/omnigent_api/test_sse.py`:

```python
"""SSE framing and event parsing tests."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from custom_components.omnigent.omnigent_api.sse import (
    ApprovalRequested,
    StatusChanged,
    TextDelta,
    TurnFinished,
    iter_sse_events,
    parse_event,
)


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


def _frame(event_type: str, data: dict[str, object]) -> bytes:
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode()


async def _collect(*parts: bytes) -> list[object]:
    return [event async for event in iter_sse_events(_chunks(*parts))]


async def test_frames_split_across_chunks_and_done() -> None:
    raw = (
        _frame("response.output_text.delta", {"type": "response.output_text.delta", "delta": "Hel"})
        + _frame("response.output_text.delta", {"type": "response.output_text.delta", "delta": "lo"})
        + b"data: [DONE]\n\n"
        + _frame("response.output_text.delta", {"delta": "never"})
    )
    events = await _collect(raw[:17], raw[17:60], raw[60:])
    assert events == [TextDelta("Hel"), TextDelta("lo")]


async def test_ignores_bad_json_data_without_event_and_unknown_types() -> None:
    raw = (
        b"data: {\"orphan\": true}\n\n"
        + b"event: response.output_text.delta\ndata: {not json\n\n"
        + _frame("session.presence", {"viewers": []})
        + _frame("session.status", {"status": "idle"})
    )
    assert await _collect(raw) == [StatusChanged("idle")]


def test_completed_carries_assistant_text() -> None:
    response = {
        "status": "completed",
        "output": [
            {"type": "function_call", "name": "x"},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hi"}]},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "there"}]},
        ],
    }
    assert parse_event("response.completed", {"response": response}) == TurnFinished(
        status="completed", text="Hi\n\nthere"
    )


def test_task_status_enum_rendering_is_normalized() -> None:
    event = parse_event("response.TaskStatus.FAILED", {"response": {"error": {"message": "boom"}}})
    assert event == TurnFinished(status="failed", text=None, error="boom")


def test_incomplete_and_cancelled() -> None:
    assert parse_event("response.incomplete", {"response": {}}) == TurnFinished("incomplete", None)
    assert parse_event("response.cancelled", {}) == TurnFinished("cancelled", None)


def test_elicitation_request() -> None:
    event = parse_event(
        "response.elicitation_request",
        {"elicitation_id": "el-1", "params": {"message": "Run tests?"}},
    )
    assert event == ApprovalRequested(elicitation_id="el-1", message="Run tests?")
    fallback = parse_event("response.elicitation_request", {"elicitation_id": "el-2"})
    assert isinstance(fallback, ApprovalRequested)
    assert fallback.message == "An agent needs your approval"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/omnigent_api/test_sse.py -q`
Expected: FAIL with `ModuleNotFoundError: ... omnigent_api.sse`

- [ ] **Step 3: Write `sse.py`**

```python
"""Parse the session SSE stream into the few events the integration acts on."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterable, AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

_LOGGER = logging.getLogger(__name__)

_TERMINAL = {
    "response.completed": "completed",
    "response.failed": "failed",
    "response.cancelled": "cancelled",
    "response.incomplete": "incomplete",
}


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class TurnFinished:
    status: str
    text: str | None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class StatusChanged:
    status: str


@dataclass(frozen=True, slots=True)
class ApprovalRequested:
    elicitation_id: str
    message: str


StreamEvent = TextDelta | TurnFinished | StatusChanged | ApprovalRequested


def message_text(item: Mapping[str, Any]) -> str:
    """Join the text blocks of a message item."""
    content = item.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(
        str(block.get("text", ""))
        for block in content
        if isinstance(block, dict) and block.get("type") in ("output_text", "text")
    )


def response_text(response: Mapping[str, Any]) -> str | None:
    """Assistant text from a finished response object's ``output`` items."""
    output = response.get("output")
    if not isinstance(output, list):
        return None
    texts = [
        message_text(item)
        for item in output
        if isinstance(item, dict)
        and item.get("type") == "message"
        and item.get("role", "assistant") == "assistant"
    ]
    joined = "\n\n".join(text for text in texts if text)
    return joined or None


def _normalize_event_type(event_type: str) -> str:
    # Some servers render terminal events as "response.TaskStatus.COMPLETED".
    if ".TaskStatus." in event_type:
        return f"response.{event_type.rsplit('.', 1)[-1].lower()}"
    return event_type


def parse_event(event_type: str, data: Mapping[str, Any]) -> StreamEvent | None:
    """Map one SSE frame to an event, or ``None`` for frames the integration ignores."""
    event_type = _normalize_event_type(event_type)
    if event_type == "response.output_text.delta":
        delta = data.get("delta")
        return TextDelta(delta) if isinstance(delta, str) and delta else None
    if event_type in _TERMINAL:
        response = data.get("response")
        response = response if isinstance(response, dict) else {}
        error = response.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        return TurnFinished(
            status=_TERMINAL[event_type],
            text=response_text(response),
            error=message if isinstance(message, str) else None,
        )
    if event_type == "session.status":
        status = data.get("status")
        return StatusChanged(status) if isinstance(status, str) else None
    if event_type == "response.elicitation_request":
        params = data.get("params")
        params = params if isinstance(params, dict) else {}
        message = params.get("message")
        return ApprovalRequested(
            elicitation_id=str(data.get("elicitation_id") or ""),
            message=message if isinstance(message, str) and message else "An agent needs your approval",
        )
    return None


async def iter_sse_events(chunks: AsyncIterable[bytes]) -> AsyncIterator[StreamEvent]:
    """Decode ``event:`` / ``data:`` frames; stop at ``data: [DONE]``."""
    buffer = ""
    event_type: str | None = None
    async for chunk in chunks:
        buffer += chunk.decode("utf-8", errors="replace")
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.rstrip("\r")
            if line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:"):
                payload = line[5:].strip()
                if payload == "[DONE]":
                    return
                if event_type is None:
                    continue
                try:
                    data = json.loads(payload)
                except ValueError:
                    _LOGGER.debug("Skipping undecodable SSE data for %s", event_type)
                    event_type = None
                    continue
                if isinstance(data, dict) and (event := parse_event(event_type, data)) is not None:
                    yield event
                event_type = None
            elif line == "":
                event_type = None
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/omnigent_api/test_sse.py -q`
Expected: `6 passed`

- [ ] **Step 5: Lint, type-check and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format . && .venv/bin/mypy`
Expected: no remaining findings.

```bash
git add custom_components/omnigent/omnigent_api/sse.py tests/omnigent_api/test_sse.py
```

```bash
git commit -m "feat: parse Omnigent session SSE events

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---


### Task 4: REST client and package exports

**Files:**
- Create: `custom_components/omnigent/omnigent_api/client.py`
- Modify: `custom_components/omnigent/omnigent_api/__init__.py` (re-exports)
- Test: `tests/omnigent_api/test_client.py`

**Interfaces:**
- Consumes: `TokenSource`, `REQUEST_TIMEOUT`, `TRANSPORT_ERRORS` and `read_json_object` from Task 2; the models and errors from Task 1; `StreamEvent`, `iter_sse_events` and `message_text` from Task 3.
- Produces `class OmnigentClient(session, server_url, tokens)` with:
  - `server_url` and `session_url(session_id) -> str` (`{server_url}/c/{id}`)
  - `async get_me() -> dict[str, Any]`
  - `async list_agents() -> list[Agent]`, `async list_hosts() -> list[Host]` and `async list_projects() -> list[Project]`
  - `async create_project(name) -> Project` and `async ensure_project(name) -> Project`
  - `async create_session(*, agent_id, host_id, workspace, project_id, permission_mode, title, labels) -> str`
  - `async send_message(session_id, text) -> str | None` (returns the item id) and `async interrupt(session_id) -> None`
  - `async get_session(session_id) -> SessionInfo` and `async list_sessions(project_id, *, limit=50) -> list[SessionInfo]`
  - `async latest_assistant_text(session_id, *, after_item_id=None) -> str | None`
  - `stream_events(session_id, *, on_connected=None) -> AsyncIterator[StreamEvent]`
- Produces from `omnigent_api/__init__.py`: every public name from Tasks 1–4, so HA code imports `from .omnigent_api import …`.
- Error mapping: 401 triggers one `force_refresh` and a retry, and a second 401 raises `AuthExpired`. 404 raises `NotFound`. 429 raises `RateLimited(retry_after=<Retry-After>)`. 5xx raises `ServerError`. Other 4xx raise `OmnigentApiError`. Transport errors raise `CannotConnect`.

- [ ] **Step 1: Write the failing client tests**

`tests/omnigent_api/test_client.py`:

```python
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
    return OmnigentClient(http_session, omnigent.url, TokenSource(http_session, omnigent.url, creds))


async def test_retries_once_after_401(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
    omnigent.expire_token(client._tokens.credentials.token)
    assert (await client.get_me())["user_id"] == "user-1"
    assert omnigent.refresh_calls == 1


async def test_second_401_raises_auth_expired(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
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


async def test_stream_events_yields_parsed_events(omnigent: FakeOmnigent, client: OmnigentClient) -> None:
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/omnigent_api/test_client.py -q`
Expected: FAIL with `ModuleNotFoundError: ... omnigent_api.client`

- [ ] **Step 3: Write `client.py`**

```python
"""Typed REST and SSE calls the integration makes to an Omnigent server."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any
from urllib.parse import quote

import aiohttp

from .auth import REQUEST_TIMEOUT, TRANSPORT_ERRORS, TokenSource, read_json_object
from .errors import AuthExpired, CannotConnect, NotFound, OmnigentApiError, RateLimited, ServerError
from .models import MANAGED_HOST, Agent, Host, Project, SessionInfo
from .sse import StreamEvent, iter_sse_events, message_text

_LOGGER = logging.getLogger(__name__)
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

    def __init__(self, session: aiohttp.ClientSession, server_url: str, tokens: TokenSource) -> None:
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
            ) as resp:
                _LOGGER.debug("%s %s -> %s", method, path, resp.status)
                try:
                    body = await resp.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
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
            last_id = body.get("last_id")
            if not body.get("has_more") or not isinstance(last_id, str):
                return agents
            after = last_id

    async def list_hosts(self) -> list[Host]:
        body = await self._request_object("GET", "/v1/hosts")
        return [Host.from_json(h) for h in body.get("hosts") or [] if h.get("host_id")]

    async def list_projects(self) -> list[Project]:
        body = await self._request_object("GET", "/v1/projects", params={"limit": "100"})
        return [Project.from_json(p) for p in body.get("data") or []]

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
        payload: dict[str, Any] = {"agent_id": agent_id, "project_id": project_id, "labels": dict(labels)}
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

    async def send_message(self, session_id: str, text: str) -> str | None:
        event = {
            "type": "message",
            "data": {"role": "user", "content": [{"type": "input_text", "text": text}]},
        }
        body = await self._request("POST", f"/v1/sessions/{quote(session_id, safe='')}/events", json_body=event)
        item_id = body.get("item_id") if isinstance(body, dict) else None
        return item_id if isinstance(item_id, str) else None

    async def interrupt(self, session_id: str) -> None:
        await self._request(
            "POST", f"/v1/sessions/{quote(session_id, safe='')}/events", json_body={"type": "interrupt"}
        )

    async def get_session(self, session_id: str) -> SessionInfo:
        body = await self._request_object(
            "GET", f"/v1/sessions/{quote(session_id, safe='')}", params={"include_liveness": "true"}
        )
        return SessionInfo.from_json(body)

    async def list_sessions(self, project_id: str, *, limit: int = 50) -> list[SessionInfo]:
        params = {"project": project_id, "limit": str(limit), "order": "desc", "sort_by": "updated_at"}
        body = await self._request_object("GET", "/v1/sessions", params=params)
        return [SessionInfo.from_json(row) for row in body.get("data") or []]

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
        try:
            async with self._session.get(
                f"{self._url}{path}",
                headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
                timeout=_STREAM_TIMEOUT,
            ) as resp:
                _LOGGER.debug("GET %s -> %s", path, resp.status)
                if resp.status == 401:
                    await self._tokens.force_refresh(token)
                    raise CannotConnect("Stream token rejected; reconnect with the refreshed token")
                if resp.status >= 300:
                    raise_for_status(resp.status, await read_json_object(resp), dict(resp.headers))
                if on_connected is not None:
                    on_connected()
                async for event in iter_sse_events(resp.content.iter_any()):
                    yield event
        except TRANSPORT_ERRORS as err:
            raise CannotConnect(f"GET {path}: {err}") from err
```

- [ ] **Step 4: Write the package exports**

Replace `custom_components/omnigent/omnigent_api/__init__.py` with:

```python
"""Client for the Omnigent server API. Never import homeassistant here."""

from .auth import (
    TokenSource,
    fetch_server_info,
    generate_pkce,
    normalize_server_url,
    poll_login,
    probe_auth_mode,
    revoke,
    start_login,
)
from .client import OmnigentClient
from .errors import (
    AuthExpired,
    CannotConnect,
    HostOffline,
    LoginExpired,
    NotFound,
    OmnigentApiError,
    RateLimited,
    ServerError,
    UnsupportedServer,
)
from .models import (
    MANAGED_HOST,
    Agent,
    AuthMode,
    Credentials,
    Host,
    LoginTicket,
    Project,
    ServerInfo,
    SessionInfo,
)
from .sse import (
    ApprovalRequested,
    StatusChanged,
    StreamEvent,
    TextDelta,
    TurnFinished,
    iter_sse_events,
    message_text,
    parse_event,
    response_text,
)

__all__ = [
    "MANAGED_HOST",
    "Agent",
    "ApprovalRequested",
    "AuthExpired",
    "AuthMode",
    "CannotConnect",
    "Credentials",
    "Host",
    "HostOffline",
    "LoginExpired",
    "LoginTicket",
    "NotFound",
    "OmnigentApiError",
    "OmnigentClient",
    "Project",
    "RateLimited",
    "ServerError",
    "ServerInfo",
    "SessionInfo",
    "StatusChanged",
    "StreamEvent",
    "TextDelta",
    "TokenSource",
    "TurnFinished",
    "UnsupportedServer",
    "fetch_server_info",
    "generate_pkce",
    "iter_sse_events",
    "message_text",
    "normalize_server_url",
    "parse_event",
    "poll_login",
    "probe_auth_mode",
    "response_text",
    "revoke",
    "start_login",
]
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/omnigent_api -q`
Expected: all pass.

- [ ] **Step 6: Lint, type-check and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format . && .venv/bin/mypy`
Expected: no remaining findings.

```bash
git add custom_components/omnigent/omnigent_api tests/omnigent_api/test_client.py
```

```bash
git commit -m "feat: add the Omnigent REST client

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---
### Task 5: Integration setup, config flow, reauth and CI

**Files:**
- Create: `custom_components/omnigent/manifest.json`, `hacs.json`, `.github/workflows/ci.yml`
- Create: `custom_components/omnigent/const.py`
- Replace: `custom_components/omnigent/__init__.py`
- Create: `custom_components/omnigent/config_flow.py`
- Create: `custom_components/omnigent/strings.json`, `custom_components/omnigent/translations/en.json`
- Replace: `tests/conftest.py` (adds the HA fixtures)
- Test: `tests/test_config_flow.py`, `tests/test_init.py`, `tests/test_strings.py`

**Interfaces:**
- Consumes: `omnigent_api` (Tasks 1–4) and the fake server's sign-in helpers (Task 2).
- Produces:
  - `const.py`, with every constant later tasks import. Names and values are exactly as listed in Step 1.
  - `OmnigentRuntime` (dataclass: `client`, `tokens`, `reload_key`) and the type `OmnigentConfigEntry = ConfigEntry[OmnigentRuntime]`.
  - `PLATFORMS: list[Platform]` (empty for now).
  - `_reload_key(entry) -> str`. The update listener reloads only when options or subentries change, never on a token refresh.
  - `OmnigentConfigFlow`, with steps `user`, `login` (progress), `login_expired`, `login_failed`, `finish`, `reauth` and `reauth_confirm`.
  - Test fixtures: `entry_options`, `config_entry` and `loaded_entry`.

- [ ] **Step 1: Write the metadata files and `const.py`**

`custom_components/omnigent/manifest.json`:

```json
{
  "domain": "omnigent",
  "name": "Omnigent",
  "after_dependencies": ["assist_satellite", "notify"],
  "codeowners": ["@btli"],
  "config_flow": true,
  "dependencies": ["conversation"],
  "documentation": "https://github.com/btli/ha-omnigent",
  "integration_type": "service",
  "iot_class": "cloud_push",
  "issue_tracker": "https://github.com/btli/ha-omnigent/issues",
  "requirements": [],
  "version": "0.1.0"
}
```

`hacs.json`:

```json
{
  "name": "Omnigent",
  "homeassistant": "2026.8.0",
  "render_readme": true
}
```

`.github/workflows/ci.yml`:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  tests:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.14"
      - run: pip install -r requirements_test.txt
      - run: ruff check . && ruff format --check .
      - run: mypy
      - run: pytest -q

  hassfest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: home-assistant/actions/hassfest@master

  hacs:
    runs-on: ubuntu-latest
    steps:
      - uses: hacs/action@main
        with:
          category: integration
          ignore: brands
```

`custom_components/omnigent/const.py`:

```python
"""Constants for the Omnigent integration."""

from __future__ import annotations

from typing import Any, Final

DOMAIN: Final = "omnigent"

# Config entry data. Credential keys match omnigent_api.Credentials fields.
CONF_SERVER_URL: Final = "server_url"
CONF_TOKEN: Final = "token"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_REFRESH_EXPIRES_AT: Final = "refresh_expires_at"

# Options.
OPT_AGENTS: Final = "agents"  # {agent_id: {name, host_id, workspace, permission_mode}}
OPT_PROJECTS: Final = "projects"  # [project_id] whose existing sessions HA may message
OPT_HOME_PROJECT_NAME: Final = "home_project_name"
OPT_HOME_PROJECT_ID: Final = "home_project_id"
OPT_VOICE_WAIT: Final = "voice_wait_seconds"
OPT_TRACK_LIMIT: Final = "track_limit_minutes"
OPT_NOTIFY: Final = "notify_service"

AGENT_NAME: Final = "name"
AGENT_HOST: Final = "host_id"
AGENT_WORKSPACE: Final = "workspace"
AGENT_PERMISSION_MODE: Final = "permission_mode"
AGENT_DEFAULT_MODE: Final = "agent_default"  # select value meaning "send no permission_mode"

DEFAULT_HOME_PROJECT: Final = "Home Assistant"
DEFAULT_VOICE_WAIT: Final = 8
VOICE_WAIT_MIN: Final = 3
VOICE_WAIT_MAX: Final = 20
DEFAULT_TRACK_LIMIT: Final = 30
TRACK_LIMIT_MIN: Final = 5
TRACK_LIMIT_MAX: Final = 240

DEFAULT_OPTIONS: Final[dict[str, Any]] = {
    OPT_AGENTS: {},
    OPT_PROJECTS: [],
    OPT_HOME_PROJECT_NAME: DEFAULT_HOME_PROJECT,
    OPT_HOME_PROJECT_ID: None,
    OPT_VOICE_WAIT: DEFAULT_VOICE_WAIT,
    OPT_TRACK_LIMIT: DEFAULT_TRACK_LIMIT,
    OPT_NOTIFY: "",
}

# Conversation subentries.
SUBENTRY_CONVERSATION: Final = "conversation"
SUB_AGENT_ID: Final = "agent_id"
SUB_IDLE_MINUTES: Final = "idle_minutes"
SUB_ALLOWED_USERS: Final = "allowed_users"
DEFAULT_IDLE_MINUTES: Final = 60

# Omnigent never runs these without asking; HA must never send them.
APPROVAL_SKIPPING_MODES: Final = frozenset(
    {"bypassPermissions", "dontAsk", "full-access", "bypass", "yolo", "skip", "dangerous"}
)
PERMISSION_MODE_CHOICES: Final = (
    "default",
    "plan",
    "acceptEdits",
    "ask-for-approval",
    "read-only",
    "ask",
    "normal",
    "accept-edits",
)

LABEL_ENTRY: Final = "ha_omnigent.entry_id"

EVENT_TURN_FINISHED: Final = "omnigent_turn_finished"
EVENT_TURN_FAILED: Final = "omnigent_turn_failed"
EVENT_APPROVAL_NEEDED: Final = "omnigent_approval_needed"

LOGIN_POLL_INTERVAL: Final = 2.0
STREAM_CONNECT_TIMEOUT: Final = 5.0
STREAM_BACKOFF_CAP: Final = 60.0
COORDINATOR_INTERVAL_SECONDS: Final = 60
SPOKEN_SUMMARY_LIMIT: Final = 300
LLM_REPLY_LIMIT: Final = 2000
SIGNIN_WARNING_DAYS: Final = 14
HOST_OFFLINE_GRACE_SECONDS: Final = 120
STORE_VERSION: Final = 1
```

- [ ] **Step 2: Write the UI strings**

This file holds every string the integration will ever need, so later tasks don't edit it.

`custom_components/omnigent/strings.json`:

```json
{
  "config": {
    "step": {
      "user": {
        "title": "Connect to Omnigent",
        "description": "Enter the address of your Omnigent server.",
        "data": { "server_url": "Server URL" },
        "data_description": { "server_url": "For example https://omnigent.example.com" }
      },
      "reauth_confirm": {
        "title": "Sign in to Omnigent again",
        "description": "Your Omnigent sign-in has ended. Select Submit to sign in again."
      },
      "login_expired": {
        "title": "Sign-in expired",
        "description": "The sign-in request expired or was denied. Select Submit to try again."
      },
      "login_failed": {
        "title": "Sign-in failed",
        "description": "Home Assistant couldn't finish signing in to Omnigent. Select Submit to try again."
      }
    },
    "progress": {
      "wait_for_login": "Open {login_url}, sign in, and confirm the code **{user_code}**. This page continues once you approve."
    },
    "error": {
      "cannot_connect": "Can't reach the server.",
      "invalid_url": "Enter a full address that starts with http:// or https://.",
      "not_omnigent": "That address isn't an Omnigent server.",
      "unsupported_auth_mode": "This server doesn't use single sign-on (OIDC). Home Assistant can only sign in to OIDC servers."
    },
    "abort": {
      "already_configured": "This Omnigent account is already set up.",
      "cannot_connect": "Can't reach the server.",
      "login_failed": "Home Assistant couldn't start signing in.",
      "reauth_successful": "Signed in again.",
      "wrong_account": "Sign in with the same account you used before."
    }
  },
  "options": {
    "step": {
      "init": {
        "title": "What Home Assistant may use",
        "data": {
          "agents": "Agents Home Assistant may start",
          "projects": "Projects whose sessions Home Assistant may message",
          "home_project_name": "Project for sessions Home Assistant starts",
          "voice_wait_seconds": "Seconds to wait before a holding reply",
          "track_limit_minutes": "Minutes to follow a background request",
          "notify_service": "Notify service for results and approvals (optional)"
        },
        "data_description": { "notify_service": "For example mobile_app_my_phone" }
      },
      "agent": {
        "title": "Launch settings for {agent}",
        "data": {
          "host_id": "Host",
          "workspace": "Workspace folder (optional)",
          "permission_mode": "Permission mode"
        }
      }
    },
    "error": { "unknown_notify": "No notify service by that name." },
    "abort": { "cannot_connect": "Can't reach the server." }
  },
  "config_subentries": {
    "conversation": {
      "initiate_flow": {
        "user": "Add conversation agent",
        "reconfigure": "Reconfigure conversation agent"
      },
      "entry_type": "Conversation agent",
      "step": {
        "user": {
          "title": "Omnigent conversation agent",
          "data": {
            "name": "Name",
            "agent_id": "Omnigent agent",
            "idle_minutes": "Start a new session after this many idle minutes",
            "allowed_users": "Only these users (applies to chat; voice has no user)"
          }
        },
        "reconfigure": {
          "title": "Omnigent conversation agent",
          "data": {
            "name": "Name",
            "agent_id": "Omnigent agent",
            "idle_minutes": "Start a new session after this many idle minutes",
            "allowed_users": "Only these users (applies to chat; voice has no user)"
          }
        }
      },
      "abort": {
        "no_agents": "Allow at least one agent in the integration options first.",
        "reconfigure_successful": "Saved."
      }
    }
  },
  "entity": {
    "sensor": {
      "active_turns": { "name": "Active requests" },
      "pending_approvals": { "name": "Pending approvals" }
    },
    "binary_sensor": { "connected": { "name": "Connected" } },
    "event": {
      "activity": {
        "name": "Activity",
        "state_attributes": {
          "event_type": {
            "state": {
              "turn_finished": "Request finished",
              "turn_failed": "Request failed",
              "approval_needed": "Approval needed"
            }
          }
        }
      }
    }
  },
  "issues": {
    "signin_expiring": {
      "title": "Omnigent sign-in ends soon",
      "description": "The Omnigent sign-in for {title} ends on {date}. Home Assistant will then ask you to sign in again."
    }
  },
  "services": {
    "start_session": {
      "name": "Start session",
      "description": "Starts a new Omnigent session with an allowed agent, optionally with a first message.",
      "fields": {
        "config_entry_id": { "name": "Omnigent account", "description": "Needed only when more than one account is set up." },
        "agent": { "name": "Agent", "description": "Name or ID of an allowed agent." },
        "message": { "name": "Message", "description": "Optional first message." }
      }
    },
    "send_message": {
      "name": "Send message",
      "description": "Sends a message to a session, or to a new session with an allowed agent, and optionally waits for the reply.",
      "fields": {
        "config_entry_id": { "name": "Omnigent account", "description": "Needed only when more than one account is set up." },
        "session_id": { "name": "Session ID", "description": "An existing session Home Assistant may message." },
        "agent": { "name": "Agent", "description": "Name or ID of an allowed agent, used when no session is given." },
        "message": { "name": "Message", "description": "What to send." },
        "wait": { "name": "Wait", "description": "Seconds to wait for the reply before returning." }
      }
    },
    "get_status": {
      "name": "Get status",
      "description": "Returns the status and latest reply of a request or session.",
      "fields": {
        "config_entry_id": { "name": "Omnigent account", "description": "Needed only when more than one account is set up." },
        "handle": { "name": "Request handle", "description": "The handle returned by Send message." },
        "session_id": { "name": "Session ID", "description": "A session Home Assistant may read." }
      }
    }
  }
}
```

Copy it verbatim:

```bash
mkdir -p custom_components/omnigent/translations && cp custom_components/omnigent/strings.json custom_components/omnigent/translations/en.json
```

- [ ] **Step 3: Replace the test fixtures**

`tests/conftest.py`:

```python
"""Shared fixtures."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from typing import Any

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import (
    CONF_SERVER_URL,
    DEFAULT_OPTIONS,
    DOMAIN,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_PROJECTS,
)

from .fake_omnigent import FakeOmnigent


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture
async def omnigent() -> AsyncIterator[FakeOmnigent]:
    fake = FakeOmnigent()
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
async def http_session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session


@pytest.fixture
def entry_options() -> dict[str, Any]:
    options = copy.deepcopy(DEFAULT_OPTIONS)
    options[OPT_AGENTS] = {
        "agent-claude": {
            "name": "Claude",
            "host_id": "host-1",
            "workspace": "/work",
            "permission_mode": None,
        }
    }
    options[OPT_PROJECTS] = ["proj-ops"]
    options[OPT_HOME_PROJECT_ID] = "proj-home"
    return options


@pytest.fixture
def config_entry(
    hass: HomeAssistant, omnigent: FakeOmnigent, entry_options: dict[str, Any]
) -> MockConfigEntry:
    creds = omnigent.issue_credentials("user-1")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Omnigent (127.0.0.1)",
        unique_id=f"{omnigent.url}|user-1",
        data={CONF_SERVER_URL: omnigent.url, **creds},
        options=entry_options,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded_entry(hass: HomeAssistant, config_entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
```

- [ ] **Step 4: Write the failing config-flow, setup and strings tests**

`tests/test_config_flow.py`:

```python
"""Config flow tests."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import CONF_SERVER_URL, DOMAIN, OPT_HOME_PROJECT_NAME

from .fake_omnigent import FakeOmnigent


@pytest.fixture(autouse=True)
def fast_login_poll() -> Iterator[None]:
    with patch("custom_components.omnigent.config_flow.LOGIN_POLL_INTERVAL", 0.01):
        yield


async def _start(hass: HomeAssistant, url: str) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SERVER_URL: url})


async def test_full_flow(hass: HomeAssistant, omnigent: FakeOmnigent) -> None:
    result = await _start(hass, omnigent.url)
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "wait_for_login"
    assert result["description_placeholders"]["user_code"] == "ABCD-1234"
    assert result["description_placeholders"]["login_url"].startswith(omnigent.url + "/auth/login")

    omnigent.approve_login("user-1")
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == f"{omnigent.url}|user-1"
    assert entry.data[CONF_SERVER_URL] == omnigent.url
    assert entry.data["token"] in omnigent.valid_tokens
    assert entry.data["refresh_token"] in omnigent.refresh_tokens
    assert entry.options[OPT_HOME_PROJECT_NAME] == "Home Assistant"


async def test_trailing_slash_is_normalized_and_duplicates_abort(
    hass: HomeAssistant, omnigent: FakeOmnigent
) -> None:
    result = await _start(hass, omnigent.url + "/")
    omnigent.approve_login("user-1")
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].data[CONF_SERVER_URL] == omnigent.url

    again = await _start(hass, omnigent.url + "//")
    omnigent.approve_login("user-1")
    await hass.async_block_till_done()
    again = await hass.config_entries.flow.async_configure(again["flow_id"])
    assert again["type"] is FlowResultType.ABORT
    assert again["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("setup", "url_suffix", "error_key", "error"),
    [
        (lambda fake: setattr(fake, "auth_mode", "accounts"), "", "base", "unsupported_auth_mode"),
        (lambda fake: setattr(fake, "info_ok", False), "", "base", "not_omnigent"),
    ],
)
async def test_server_errors(
    hass: HomeAssistant, omnigent: FakeOmnigent, setup, url_suffix: str, error_key: str, error: str
) -> None:
    setup(omnigent)
    result = await _start(hass, omnigent.url + url_suffix)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {error_key: error}


async def test_invalid_and_unreachable_urls(hass: HomeAssistant) -> None:
    result = await _start(hass, "omnigent.example.com")
    assert result["errors"] == {CONF_SERVER_URL: "invalid_url"}
    result = await _start(hass, "http://127.0.0.1:9")
    assert result["errors"] == {"base": "cannot_connect"}


async def test_denied_login_offers_retry(hass: HomeAssistant, omnigent: FakeOmnigent) -> None:
    result = await _start(hass, omnigent.url)
    omnigent.deny_login()
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "login_expired"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    omnigent.approve_login("user-1")
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reauth_updates_token(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    old_token = loaded_entry.data["token"]
    result = await loaded_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    omnigent.approve_login("user-1")
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert loaded_entry.data["token"] != old_token


async def test_reauth_with_other_account_aborts(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    result = await loaded_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    omnigent.approve_login("user-2")
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
```

`tests/test_init.py`:

```python
"""Setup, refresh persistence and unload tests."""

from __future__ import annotations

import time

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import CONF_SERVER_URL, DOMAIN

from .fake_omnigent import FakeOmnigent


async def test_setup_and_unload(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED


async def test_refresh_is_saved_without_reload(
    hass: HomeAssistant, omnigent: FakeOmnigent, config_entry: MockConfigEntry
) -> None:
    data = dict(config_entry.data)
    data["expires_at"] = time.time() + 10
    hass.config_entries.async_update_entry(config_entry, data=data)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    runtime = config_entry.runtime_data
    assert omnigent.refresh_calls == 1
    assert config_entry.data["token"] != data["token"]
    assert config_entry.data["token"] in omnigent.valid_tokens

    await runtime.tokens.force_refresh(runtime.tokens.credentials.token)
    await hass.async_block_till_done()
    assert omnigent.refresh_calls == 2
    assert config_entry.data["token"] == runtime.tokens.credentials.token
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data is runtime  # saved without a reload


async def test_rejected_credentials_start_reauth(
    hass: HomeAssistant, omnigent: FakeOmnigent, config_entry: MockConfigEntry
) -> None:
    omnigent.expire_token(config_entry.data["token"])
    omnigent.reject_refresh = True
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_unreachable_server_retries(hass: HomeAssistant, omnigent: FakeOmnigent) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_SERVER_URL: "http://127.0.0.1:9", **omnigent.issue_credentials("user-1")},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
```

`tests/test_strings.py`:

```python
"""The shipped English translation must match strings.json."""

import json
from pathlib import Path

ROOT = Path(__file__).parent.parent / "custom_components" / "omnigent"


def test_translation_matches_strings() -> None:
    strings = json.loads((ROOT / "strings.json").read_text())
    english = json.loads((ROOT / "translations" / "en.json").read_text())
    assert strings == english
```

- [ ] **Step 5: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_config_flow.py tests/test_init.py tests/test_strings.py -q`
Expected: config-flow and init tests FAIL (no `config_flow` module; setup not implemented). The strings test passes.

- [ ] **Step 6: Write `__init__.py`**

```python
"""The Omnigent integration."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_SERVER_URL
from .omnigent_api import (
    AuthExpired,
    Credentials,
    OmnigentApiError,
    OmnigentClient,
    TokenSource,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = []


@dataclass
class OmnigentRuntime:
    """Objects shared by the integration's platforms."""

    client: OmnigentClient
    tokens: TokenSource
    reload_key: str


type OmnigentConfigEntry = ConfigEntry[OmnigentRuntime]


def _reload_key(entry: ConfigEntry) -> str:
    """Options and subentries. A change to either needs a reload; a token refresh does not."""
    subentries = {sid: dict(sub.data) for sid, sub in entry.subentries.items()}
    return json.dumps([dict(entry.options), subentries], sort_keys=True, default=str)


async def async_setup_entry(hass: HomeAssistant, entry: OmnigentConfigEntry) -> bool:
    """Set up Omnigent from a config entry."""
    session = async_get_clientsession(hass)
    server_url: str = entry.data[CONF_SERVER_URL]

    def _store_credentials(credentials: Credentials) -> None:
        hass.config_entries.async_update_entry(entry, data={**entry.data, **credentials.as_dict()})

    tokens = TokenSource(
        session, server_url, Credentials.from_dict(entry.data), on_update=_store_credentials
    )
    client = OmnigentClient(session, server_url, tokens)
    try:
        await client.get_me()
    except AuthExpired as err:
        raise ConfigEntryAuthFailed("Omnigent sign-in has ended") from err
    except OmnigentApiError as err:
        raise ConfigEntryNotReady(f"Can't reach Omnigent: {err}") from err

    entry.runtime_data = OmnigentRuntime(client=client, tokens=tokens, reload_key=_reload_key(entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def _async_entry_updated(hass: HomeAssistant, entry: OmnigentConfigEntry) -> None:
    """Reload when options or subentries change."""
    if _reload_key(entry) != entry.runtime_data.reload_key:
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: OmnigentConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
```

- [ ] **Step 7: Write `config_flow.py`**

```python
"""Config flow: server URL, browser sign-in, reauth."""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_SERVER_URL, DEFAULT_OPTIONS, DOMAIN, LOGIN_POLL_INTERVAL
from .omnigent_api import (
    AuthMode,
    CannotConnect,
    Credentials,
    LoginExpired,
    LoginTicket,
    OmnigentApiError,
    UnsupportedServer,
    fetch_server_info,
    normalize_server_url,
    poll_login,
    probe_auth_mode,
    start_login,
)


class OmnigentConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sign in to an Omnigent server as the user."""

    VERSION = 1

    def __init__(self) -> None:
        self._server_url: str | None = None
        self._ticket: LoginTicket | None = None
        self._login_task: asyncio.Task[Credentials] | None = None
        self._credentials: Credentials | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_server_url(user_input[CONF_SERVER_URL])
            except UnsupportedServer:
                errors[CONF_SERVER_URL] = "invalid_url"
            else:
                session = async_get_clientsession(self.hass)
                try:
                    await fetch_server_info(session, url)
                    mode = await probe_auth_mode(session, url)
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                except UnsupportedServer:
                    errors["base"] = "not_omnigent"
                else:
                    if mode is AuthMode.OIDC:
                        self._server_url = url
                        return await self.async_step_login()
                    errors["base"] = "unsupported_auth_mode"
        default = (user_input or {}).get(CONF_SERVER_URL, "")
        schema = vol.Schema({vol.Required(CONF_SERVER_URL, default=default): str})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._server_url is not None
        if self._login_task is None:
            session = async_get_clientsession(self.hass)
            try:
                self._ticket = await start_login(session, self._server_url)
            except CannotConnect:
                return self.async_abort(reason="cannot_connect")
            except OmnigentApiError:
                return self.async_abort(reason="login_failed")
            self._login_task = self.hass.async_create_task(self._async_wait_for_login(session))
        if not self._login_task.done():
            assert self._ticket is not None
            return self.async_show_progress(
                step_id="login",
                progress_action="wait_for_login",
                description_placeholders={
                    "login_url": self._ticket.login_url,
                    "user_code": self._ticket.user_code,
                },
                progress_task=self._login_task,
            )
        task, self._login_task = self._login_task, None
        error = task.exception()
        if error is not None:
            next_step = "login_expired" if isinstance(error, LoginExpired) else "login_failed"
            return self.async_show_progress_done(next_step_id=next_step)
        self._credentials = task.result()
        return self.async_show_progress_done(next_step_id="finish")

    async def _async_wait_for_login(self, session: aiohttp.ClientSession) -> Credentials:
        assert self._ticket is not None and self._server_url is not None
        deadline = time.monotonic() + self._ticket.expires_in
        while time.monotonic() < deadline:
            credentials = await poll_login(session, self._server_url, self._ticket)
            if credentials is not None:
                return credentials
            await asyncio.sleep(LOGIN_POLL_INTERVAL)
        raise LoginExpired("Sign-in timed out")

    async def async_step_login_expired(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_login()
        return self.async_show_form(step_id="login_expired")

    async def async_step_login_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_login()
        return self.async_show_form(step_id="login_failed")

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._credentials is not None and self._server_url is not None
        credentials = self._credentials
        await self.async_set_unique_id(f"{self._server_url}|{credentials.user_id}")
        data = {CONF_SERVER_URL: self._server_url, **credentials.as_dict()}
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        self._abort_if_unique_id_configured()
        host = urlsplit(self._server_url).hostname or self._server_url
        return self.async_create_entry(
            title=f"Omnigent ({host})", data=data, options=copy.deepcopy(DEFAULT_OPTIONS)
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._server_url = entry_data[CONF_SERVER_URL]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_login()

    @callback
    def async_remove(self) -> None:
        """Stop polling when the user closes the flow."""
        if self._login_task is not None:
            self._login_task.cancel()
```

- [ ] **Step 8: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests -q`
Expected: all pass.

- [ ] **Step 9: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format . && .venv/bin/mypy`
Expected: no remaining findings.

```bash
git add .github hacs.json custom_components tests
```

```bash
git commit -m "feat: add config flow with browser sign-in, reauth and CI

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 6: Options flow (allowlist, launch targets, timings, notify)

**Files:**
- Create: `custom_components/omnigent/options_flow.py`
- Modify: `custom_components/omnigent/config_flow.py` (add `async_get_options_flow`)
- Test: `tests/test_options_flow.py`

**Interfaces:**
- Consumes: `OmnigentClient.list_agents/list_projects/list_hosts/ensure_project` (Task 4); the constants (Task 5).
- Produces:
  - `OmnigentOptionsFlow`, with steps `init` and `agent` (one per selected agent).
  - The options shape every later task reads:

```python
{
    "agents": {"<agent_id>": {"name": str, "host_id": str, "workspace": str | None, "permission_mode": str | None}},
    "projects": ["<project_id>", ...],
    "home_project_name": str,
    "home_project_id": str,
    "voice_wait_seconds": int,
    "track_limit_minutes": int,
    "notify_service": str,   # "" or a notify service name without the "notify." prefix
}
```

- [ ] **Step 1: Write the failing tests**

`tests/test_options_flow.py`:

```python
"""Options flow tests."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.omnigent.const import (
    AGENT_DEFAULT_MODE,
    AGENT_HOST,
    AGENT_PERMISSION_MODE,
    AGENT_WORKSPACE,
    APPROVAL_SKIPPING_MODES,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_HOME_PROJECT_NAME,
    OPT_NOTIFY,
    OPT_PROJECTS,
    OPT_TRACK_LIMIT,
    OPT_VOICE_WAIT,
)

from .fake_omnigent import FakeOmnigent

GENERAL = {
    OPT_AGENTS: ["agent-codex"],
    OPT_PROJECTS: ["proj-ops"],
    OPT_HOME_PROJECT_NAME: "Garage",
    OPT_VOICE_WAIT: 10,
    OPT_TRACK_LIMIT: 45,
}


def _field(result: dict, name: str):
    return next(value for key, value in result["data_schema"].schema.items() if str(key) == name)


async def test_sets_agents_projects_and_creates_home_project(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(result["flow_id"], GENERAL)
    assert result["step_id"] == "agent"
    assert result["description_placeholders"] == {"agent": "Codex"}

    modes = [option["value"] for option in _field(result, AGENT_PERMISSION_MODE).config["options"]]
    assert AGENT_DEFAULT_MODE in modes
    assert not APPROVAL_SKIPPING_MODES & set(modes)
    assert "auto" not in modes

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {AGENT_HOST: "host-1", AGENT_WORKSPACE: " /srv/garage ", AGENT_PERMISSION_MODE: "plan"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    options = loaded_entry.options
    assert options[OPT_AGENTS] == {
        "agent-codex": {
            "name": "Codex",
            "host_id": "host-1",
            "workspace": "/srv/garage",
            "permission_mode": "plan",
        }
    }
    garage = next(p for p in omnigent.projects if p["name"] == "Garage")
    assert options[OPT_HOME_PROJECT_ID] == garage["id"]
    assert options[OPT_PROJECTS] == ["proj-ops"]
    assert (options[OPT_VOICE_WAIT], options[OPT_TRACK_LIMIT]) == (10, 45)


async def test_existing_home_project_and_agent_default_mode(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**GENERAL, OPT_AGENTS: ["agent-claude"], OPT_HOME_PROJECT_NAME: "home assistant"},
    )
    assert _field(result, AGENT_HOST).config["options"][-1]["value"] == "managed"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {AGENT_HOST: "managed", AGENT_PERMISSION_MODE: AGENT_DEFAULT_MODE}
    )
    await hass.async_block_till_done()
    agent = loaded_entry.options[OPT_AGENTS]["agent-claude"]
    assert agent == {"name": "Claude", "host_id": "managed", "workspace": None, "permission_mode": None}
    assert loaded_entry.options[OPT_HOME_PROJECT_ID] == "proj-home"


async def test_unknown_notify_service(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**GENERAL, OPT_NOTIFY: "nope"}
    )
    assert result["errors"] == {OPT_NOTIFY: "unknown_notify"}

    async_mock_service(hass, "notify", "phone")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**GENERAL, OPT_NOTIFY: "notify.phone"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {AGENT_HOST: "host-1", AGENT_PERMISSION_MODE: AGENT_DEFAULT_MODE}
    )
    await hass.async_block_till_done()
    assert loaded_entry.options[OPT_NOTIFY] == "phone"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_options_flow.py -q`
Expected: FAIL with `data_entry_flow.UnknownHandler` (no options flow).

- [ ] **Step 3: Write `options_flow.py`**

```python
"""Options: which agents and projects Home Assistant may use, and how."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    AGENT_DEFAULT_MODE,
    AGENT_HOST,
    AGENT_NAME,
    AGENT_PERMISSION_MODE,
    AGENT_WORKSPACE,
    DEFAULT_HOME_PROJECT,
    DEFAULT_TRACK_LIMIT,
    DEFAULT_VOICE_WAIT,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_HOME_PROJECT_NAME,
    OPT_NOTIFY,
    OPT_PROJECTS,
    OPT_TRACK_LIMIT,
    OPT_VOICE_WAIT,
    PERMISSION_MODE_CHOICES,
    TRACK_LIMIT_MAX,
    TRACK_LIMIT_MIN,
    VOICE_WAIT_MAX,
    VOICE_WAIT_MIN,
)
from .omnigent_api import MANAGED_HOST, Agent, Host, OmnigentApiError, OmnigentClient


def _multi_select(options: list[SelectOptionDict]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.DROPDOWN)
    )


class OmnigentOptionsFlow(OptionsFlow):
    """Two steps: general settings, then launch settings for each selected agent."""

    def __init__(self) -> None:
        self._agents: dict[str, Agent] = {}
        self._hosts: list[Host] = []
        self._general: dict[str, Any] = {}
        self._agent_settings: dict[str, dict[str, Any]] = {}
        self._pending: list[str] = []

    @property
    def _client(self) -> OmnigentClient:
        client: OmnigentClient = self.config_entry.runtime_data.client
        return client

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        try:
            agents = await self._client.list_agents()
            projects = await self._client.list_projects()
            self._hosts = await self._client.list_hosts()
        except OmnigentApiError:
            return self.async_abort(reason="cannot_connect")
        self._agents = {agent.id: agent for agent in agents}
        options = self.config_entry.options
        errors: dict[str, str] = {}

        if user_input is not None:
            notify = str(user_input.get(OPT_NOTIFY) or "").strip().removeprefix("notify.")
            if notify and not self.hass.services.has_service("notify", notify):
                errors[OPT_NOTIFY] = "unknown_notify"
            else:
                selected = [a for a in user_input.get(OPT_AGENTS, []) if a in self._agents]
                previous = options.get(OPT_AGENTS) or {}
                self._agent_settings = {a: dict(previous[a]) for a in selected if a in previous}
                self._pending = selected
                self._general = {
                    OPT_PROJECTS: list(user_input.get(OPT_PROJECTS, [])),
                    OPT_HOME_PROJECT_NAME: str(user_input[OPT_HOME_PROJECT_NAME]).strip()
                    or DEFAULT_HOME_PROJECT,
                    OPT_VOICE_WAIT: int(user_input[OPT_VOICE_WAIT]),
                    OPT_TRACK_LIMIT: int(user_input[OPT_TRACK_LIMIT]),
                    OPT_NOTIFY: notify,
                }
                return await self.async_step_agent()

        project_ids = {project.id for project in projects}
        schema = vol.Schema(
            {
                vol.Optional(
                    OPT_AGENTS,
                    default=[a for a in options.get(OPT_AGENTS, {}) if a in self._agents],
                ): _multi_select([SelectOptionDict(value=a.id, label=a.name) for a in agents]),
                vol.Optional(
                    OPT_PROJECTS,
                    default=[p for p in options.get(OPT_PROJECTS, []) if p in project_ids],
                ): _multi_select([SelectOptionDict(value=p.id, label=p.name) for p in projects]),
                vol.Required(
                    OPT_HOME_PROJECT_NAME,
                    default=options.get(OPT_HOME_PROJECT_NAME, DEFAULT_HOME_PROJECT),
                ): TextSelector(),
                vol.Required(
                    OPT_VOICE_WAIT, default=options.get(OPT_VOICE_WAIT, DEFAULT_VOICE_WAIT)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=VOICE_WAIT_MIN,
                        max=VOICE_WAIT_MAX,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="s",
                    )
                ),
                vol.Required(
                    OPT_TRACK_LIMIT, default=options.get(OPT_TRACK_LIMIT, DEFAULT_TRACK_LIMIT)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=TRACK_LIMIT_MIN,
                        max=TRACK_LIMIT_MAX,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="min",
                    )
                ),
                vol.Optional(
                    OPT_NOTIFY, description={"suggested_value": options.get(OPT_NOTIFY) or None}
                ): TextSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_agent(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            agent_id = self._pending.pop(0)
            mode = user_input.get(AGENT_PERMISSION_MODE, AGENT_DEFAULT_MODE)
            self._agent_settings[agent_id] = {
                AGENT_NAME: self._agents[agent_id].name,
                AGENT_HOST: user_input[AGENT_HOST],
                AGENT_WORKSPACE: str(user_input.get(AGENT_WORKSPACE) or "").strip() or None,
                AGENT_PERMISSION_MODE: None if mode == AGENT_DEFAULT_MODE else mode,
            }
        if not self._pending:
            return await self._async_finish()

        agent_id = self._pending[0]
        current = self._agent_settings.get(agent_id, {})
        host_options = [
            SelectOptionDict(value=h.host_id, label=h.name if h.online else f"{h.name} (offline)")
            for h in self._hosts
        ] + [SelectOptionDict(value=MANAGED_HOST, label="Managed sandbox")]
        mode_options = [SelectOptionDict(value=AGENT_DEFAULT_MODE, label="Agent default")] + [
            SelectOptionDict(value=mode, label=mode) for mode in PERMISSION_MODE_CHOICES
        ]
        default_host = current.get(AGENT_HOST) or (
            self._hosts[0].host_id if self._hosts else MANAGED_HOST
        )
        schema = vol.Schema(
            {
                vol.Required(AGENT_HOST, default=default_host): SelectSelector(
                    SelectSelectorConfig(options=host_options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional(
                    AGENT_WORKSPACE, description={"suggested_value": current.get(AGENT_WORKSPACE)}
                ): TextSelector(),
                vol.Required(
                    AGENT_PERMISSION_MODE,
                    default=current.get(AGENT_PERMISSION_MODE) or AGENT_DEFAULT_MODE,
                ): SelectSelector(
                    SelectSelectorConfig(options=mode_options, mode=SelectSelectorMode.DROPDOWN)
                ),
            }
        )
        return self.async_show_form(
            step_id="agent",
            data_schema=schema,
            description_placeholders={"agent": self._agents[agent_id].name},
        )

    async def _async_finish(self) -> ConfigFlowResult:
        try:
            project = await self._client.ensure_project(self._general[OPT_HOME_PROJECT_NAME])
        except OmnigentApiError:
            return self.async_abort(reason="cannot_connect")
        return self.async_create_entry(
            data={**self._general, OPT_AGENTS: self._agent_settings, OPT_HOME_PROJECT_ID: project.id}
        )
```

- [ ] **Step 4: Register the options flow**

In `custom_components/omnigent/config_flow.py`, replace the line
`from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult` with:

```python
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
```

Add this import after the `from .omnigent_api import (...)` block:

```python
from .options_flow import OmnigentOptionsFlow
```

Add this method to `OmnigentConfigFlow`, directly below `VERSION = 1`:

```python
    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return OmnigentOptionsFlow()
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_options_flow.py -q`
Expected: `3 passed`

- [ ] **Step 6: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`
Expected: no remaining findings.

```bash
git add custom_components/omnigent/options_flow.py custom_components/omnigent/config_flow.py tests/test_options_flow.py
```

```bash
git commit -m "feat: add options flow for allowed agents, projects and timings

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 7: Sign-in expiry warning and revoke on removal

**Files:**
- Create: `custom_components/omnigent/signin.py`
- Modify: `custom_components/omnigent/__init__.py`
- Test: `tests/test_signin.py`

**Interfaces:**
- Consumes: `revoke` (Task 2); `CONF_REFRESH_EXPIRES_AT`, `CONF_REFRESH_TOKEN` and `SIGNIN_WARNING_DAYS` (Task 5).
- Produces:
  - `signin.issue_id(entry) -> str`
  - `async_check_signin_expiry(hass, entry, now=None)` (callback)
  - `async_track_signin_expiry(hass, entry) -> CALLBACK_TYPE`
  - `async_remove_entry(hass, entry)` in `__init__.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_signin.py`:

```python
"""Sign-in expiry repair and revoke-on-remove tests."""

from __future__ import annotations

import time

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import CONF_REFRESH_EXPIRES_AT, DOMAIN
from custom_components.omnigent.signin import async_check_signin_expiry, issue_id

from .fake_omnigent import FakeOmnigent


async def test_issue_appears_inside_warning_window_and_clears(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, issue_id(loaded_entry)) is None

    soon = {**loaded_entry.data, CONF_REFRESH_EXPIRES_AT: time.time() + 5 * 86400}
    hass.config_entries.async_update_entry(loaded_entry, data=soon)
    async_check_signin_expiry(hass, loaded_entry)
    issue = registry.async_get_issue(DOMAIN, issue_id(loaded_entry))
    assert issue is not None
    assert issue.translation_key == "signin_expiring"
    assert issue.translation_placeholders["title"] == loaded_entry.title

    later = {**loaded_entry.data, CONF_REFRESH_EXPIRES_AT: time.time() + 29 * 86400}
    hass.config_entries.async_update_entry(loaded_entry, data=later)
    async_check_signin_expiry(hass, loaded_entry)
    assert registry.async_get_issue(DOMAIN, issue_id(loaded_entry)) is None


async def test_removing_entry_revokes_sign_in(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    refresh = loaded_entry.data["refresh_token"]
    await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert omnigent.revoked == [refresh]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_signin.py -q`
Expected: FAIL with `ModuleNotFoundError: ... omnigent.signin`

- [ ] **Step 3: Write `signin.py`**

```python
"""Warn before the Omnigent sign-in grant ends."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import CONF_REFRESH_EXPIRES_AT, DOMAIN, SIGNIN_WARNING_DAYS


def issue_id(entry: ConfigEntry) -> str:
    return f"signin_expiring_{entry.entry_id}"


@callback
def async_check_signin_expiry(
    hass: HomeAssistant, entry: ConfigEntry, now: float | None = None
) -> None:
    """Create the repair issue inside the warning window; delete it otherwise."""
    expires = entry.data.get(CONF_REFRESH_EXPIRES_AT)
    current = time.time() if now is None else now
    if not isinstance(expires, (int, float)) or expires - current > SIGNIN_WARNING_DAYS * 86400:
        ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
        return
    ends = dt_util.as_local(dt_util.utc_from_timestamp(expires)).date().isoformat()
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="signin_expiring",
        translation_placeholders={"title": entry.title, "date": ends},
    )


@callback
def async_track_signin_expiry(hass: HomeAssistant, entry: ConfigEntry) -> CALLBACK_TYPE:
    """Check now and every 12 hours; returns the unsubscribe callback."""

    @callback
    def _check(_now: datetime) -> None:
        async_check_signin_expiry(hass, entry)

    async_check_signin_expiry(hass, entry)
    return async_track_time_interval(hass, _check, timedelta(hours=12))
```

- [ ] **Step 4: Wire it into `__init__.py`**

Replace the import block at the top of `custom_components/omnigent/__init__.py` (from `from homeassistant.config_entries import ConfigEntry` through the closing `)` of the `from .omnigent_api import (...)` block) with:

```python
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_REFRESH_TOKEN, CONF_SERVER_URL, DOMAIN
from .omnigent_api import (
    AuthExpired,
    Credentials,
    OmnigentApiError,
    OmnigentClient,
    TokenSource,
    revoke,
)
from .signin import async_track_signin_expiry, issue_id
```

In `async_setup_entry`, directly after the `entry.runtime_data = OmnigentRuntime(...)` line, add:

```python
    entry.async_on_unload(async_track_signin_expiry(hass, entry))
```

Append to the end of the file:

```python
async def async_remove_entry(hass: HomeAssistant, entry: OmnigentConfigEntry) -> None:
    """Revoke the sign-in grant and clear the expiry warning when the entry is deleted."""
    ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
    refresh = entry.data.get(CONF_REFRESH_TOKEN)
    if not isinstance(refresh, str) or not refresh:
        return
    try:
        await revoke(async_get_clientsession(hass), entry.data[CONF_SERVER_URL], refresh)
    except OmnigentApiError:
        _LOGGER.debug("Could not revoke the Omnigent sign-in; it will expire on its own")
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests -q`
Expected: all pass.

- [ ] **Step 6: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`

```bash
git add custom_components/omnigent/signin.py custom_components/omnigent/__init__.py tests/test_signin.py
```

```bash
git commit -m "feat: warn before sign-in ends and revoke it on removal

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

## Phase 2 — Policy, tracker and actions

### Task 8: Policy (the reach gate)

**Files:**
- Create: `custom_components/omnigent/policy.py`
- Test: `tests/test_policy.py`

**Interfaces:**
- Consumes: the options shape from Task 6, `APPROVAL_SKIPPING_MODES` (Task 5) and `MANAGED_HOST` (Task 1).
- Produces:
  - `class PolicyDenied(Exception)`. Its message is safe to show or speak.
  - `@dataclass AgentLaunch(agent_id, name, host_id, workspace, permission_mode)`
  - `class Policy(options)`, with:
    - `home_project_id: str | None`
    - `allowed_agents -> dict[str, str]` (agent id to display name)
    - `find_agent(name_or_id) -> str | None`
    - `agent_launch(agent_id) -> AgentLaunch` (raises `PolicyDenied`)
    - `check_message(*, project_id, created_here, label) -> None` (raises `PolicyDenied`)
    - `reachable_project_ids() -> set[str]`

- [ ] **Step 1: Write the failing tests**

`tests/test_policy.py`:

```python
"""Policy allow/deny matrix."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.omnigent.policy import AgentLaunch, Policy, PolicyDenied

OPTIONS: dict[str, Any] = {
    "agents": {
        "agent-claude": {"name": "Claude", "host_id": "host-1", "workspace": "/work", "permission_mode": "plan"},
        "agent-risky": {"name": "Risky", "host_id": "host-1", "workspace": None, "permission_mode": "bypassPermissions"},
    },
    "projects": ["proj-ops"],
    "home_project_id": "proj-home",
}


def test_agent_launch_for_allowed_agent() -> None:
    assert Policy(OPTIONS).agent_launch("agent-claude") == AgentLaunch(
        agent_id="agent-claude", name="Claude", host_id="host-1", workspace="/work", permission_mode="plan"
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_policy.py -q`
Expected: FAIL with `ModuleNotFoundError: ... omnigent.policy`

- [ ] **Step 3: Write `policy.py`**

```python
"""The single place that decides what Home Assistant may reach in Omnigent."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .const import (
    AGENT_HOST,
    AGENT_NAME,
    AGENT_PERMISSION_MODE,
    AGENT_WORKSPACE,
    APPROVAL_SKIPPING_MODES,
    OPT_AGENTS,
    OPT_HOME_PROJECT_ID,
    OPT_PROJECTS,
)
from .omnigent_api import MANAGED_HOST


class PolicyDenied(Exception):
    """Home Assistant isn't allowed to do this. The message is safe to show or speak."""


@dataclass(frozen=True, slots=True)
class AgentLaunch:
    agent_id: str
    name: str
    host_id: str
    workspace: str | None
    permission_mode: str | None


class Policy:
    """Built from the entry's options; a new one is made on every reload."""

    def __init__(self, options: Mapping[str, Any]) -> None:
        self._agents: dict[str, Mapping[str, Any]] = dict(options.get(OPT_AGENTS) or {})
        self._projects = frozenset(options.get(OPT_PROJECTS) or [])
        home = options.get(OPT_HOME_PROJECT_ID)
        self.home_project_id: str | None = home if isinstance(home, str) and home else None

    @property
    def allowed_agents(self) -> dict[str, str]:
        return {agent_id: str(cfg.get(AGENT_NAME) or agent_id) for agent_id, cfg in self._agents.items()}

    def find_agent(self, name_or_id: str) -> str | None:
        wanted = name_or_id.strip().casefold()
        for agent_id, name in self.allowed_agents.items():
            if wanted in (agent_id.casefold(), name.casefold()):
                return agent_id
        return None

    def agent_launch(self, agent_id: str) -> AgentLaunch:
        cfg = self._agents.get(agent_id)
        if cfg is None:
            raise PolicyDenied(f"The agent {agent_id} isn't allowed for Home Assistant.")
        name = str(cfg.get(AGENT_NAME) or agent_id)
        mode = cfg.get(AGENT_PERMISSION_MODE) or None
        if mode in APPROVAL_SKIPPING_MODES:
            raise PolicyDenied(
                f"{name} uses a permission mode that skips approvals; pick another in the options."
            )
        if self.home_project_id is None:
            raise PolicyDenied(
                "Open the Omnigent integration options and save them to set up its project."
            )
        return AgentLaunch(
            agent_id=agent_id,
            name=name,
            host_id=str(cfg.get(AGENT_HOST) or MANAGED_HOST),
            workspace=cfg.get(AGENT_WORKSPACE) or None,
            permission_mode=mode,
        )

    def check_message(self, *, project_id: str | None, created_here: bool, label: str) -> None:
        if created_here:
            return
        if project_id is not None and project_id in self._projects:
            return
        raise PolicyDenied(f'Home Assistant isn\'t allowed to message "{label}".')

    def reachable_project_ids(self) -> set[str]:
        ids = set(self._projects)
        if self.home_project_id:
            ids.add(self.home_project_id)
        return ids
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_policy.py -q`
Expected: `11 passed`

- [ ] **Step 5: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`

```bash
git add custom_components/omnigent/policy.py tests/test_policy.py
```

```bash
git commit -m "feat: add the policy gate for agents and sessions

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 9: Speech text helpers and the session tracker

**Files:**
- Create: `custom_components/omnigent/text.py`
- Create: `custom_components/omnigent/session_tracker.py`
- Modify: `custom_components/omnigent/__init__.py` (build, load and shut down the tracker)
- Test: `tests/test_text.py`, `tests/test_session_tracker.py`

**Interfaces:**
- Consumes:
  - `OmnigentClient` (Task 4): `create_session`, `send_message`, `get_session`, `latest_assistant_text`, `stream_events` and `session_url`.
  - `Policy` and `PolicyDenied` (Task 8).
  - Constants from Task 5.
- Produces from `text.py`: `strip_markdown(text) -> str`, `summarize_for_speech(text, limit=300) -> str`, `holding_reply(agent_name) -> str` and `failure_reply(agent_name, status, error=None) -> str`.
- Produces from `session_tracker.py`:
  - `TurnState`, a dataclass with fields `handle`, `session_id`, `agent_name`, `origin`, `started_at`, `item_id`, `satellite_id`, `status`, `text`, `error`, `finished_at`, `background` and `skip_finishes`; property `done`; methods `as_dict()` and `from_dict()`.
  - `TurnHandle`, with `state`, `handle`, `async wait(timeout) -> bool` and `iter_text(timeout) -> AsyncIterator[str]`.
  - `SessionTracker(hass, entry_id, client, policy, *, track_limit_seconds, on_auth_failed)`, with:
    - `policy`, `async_load()` and `async_shutdown()`
    - `async start_session(agent_id, *, title=None) -> str`
    - `async session_for_conversation(*, conversation_id, scope, agent_id, idle_seconds) -> str` and `forget_session(session_id)`
    - `async start_turn(session_id, text, *, origin, satellite_id=None) -> TurnHandle`
    - `async read_session(session_id) -> tuple[SessionInfo, str | None]`
    - `get_turn(handle) -> TurnState | None`, `active_turns -> list[TurnState]` and `approvals -> dict[str, dict[str, str]]`
    - `note_approval(session_id, *, title, message)` and `sync_approvals(pending: dict[str, dict[str, str]])`
    - `is_created_here(session_id)` and `session_url(session_id)`
    - `async_add_listener(cb)`, `async_add_turn_listener(cb)` and `async_add_approval_listener(cb)`, each returning an unsubscribe callback
    - `snapshot() -> dict`
- Bus events:
  - `omnigent_turn_finished` and `omnigent_turn_failed`, with data `{entry_id, handle, session_id, agent, status, summary, reply, url, origin, background}`.
  - `omnigent_approval_needed`, with data `{entry_id, session_id, title, message, url}`.
- `OmnigentRuntime` gains the field `tracker: SessionTracker`.

- [ ] **Step 1: Write the failing text tests**

`tests/test_text.py`:

```python
"""Speech text helpers."""

from custom_components.omnigent.text import (
    failure_reply,
    holding_reply,
    strip_markdown,
    summarize_for_speech,
)


FENCE = "`" * 3


def test_strip_markdown() -> None:
    raw = f"# Done\n\n- **Fixed** the [build](https://example.com/x)\n{FENCE}py\nprint(1)\n{FENCE}\n> ok `now`"
    assert strip_markdown(raw) == "Done Fixed the build ok now"


def test_long_markdown_reply_is_trimmed_at_a_word() -> None:
    reply = "## Summary\n" + " ".join(["**word**"] * 200)
    spoken = summarize_for_speech(reply)
    assert len(spoken) <= 300
    assert spoken.endswith("…")
    assert "*" not in spoken and "#" not in spoken
    assert spoken[:-1].endswith("word")


def test_short_text_and_none() -> None:
    assert summarize_for_speech("All set.") == "All set."
    assert summarize_for_speech(None) == ""


def test_replies() -> None:
    assert holding_reply("Claude") == "Started on that with Claude. I'll let you know when it's done."
    assert failure_reply("Claude", "failed", "disk full") == "Claude ran into a problem: disk full."
    assert failure_reply("Claude", "cancelled") == "Claude's request was cancelled."
    assert failure_reply("Claude", "untracked") == "Claude is still working; check Omnigent for the result."
```

- [ ] **Step 2: Write `text.py` and check it passes**

```python
"""Shape agent replies for speech and notifications."""

from __future__ import annotations

import re

from .const import SPOKEN_SUMMARY_LIMIT

_CODE_BLOCK = re.compile(r"`{3}.*?`{3}", re.DOTALL)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_LINE_PREFIX = re.compile(r"^\s{0,3}(?:#{1,6}|>|[-*+]|\d+\.)\s+", re.MULTILINE)
_EMPHASIS = re.compile(r"[*_`~]+")
_SPACE = re.compile(r"\s+")

_FAILURES = {
    "failed": "{agent} ran into a problem",
    "cancelled": "{agent}'s request was cancelled",
    "incomplete": "{agent} stopped before finishing",
    "untracked": "{agent} is still working; check Omnigent for the result",
}


def strip_markdown(text: str) -> str:
    text = _CODE_BLOCK.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _LINE_PREFIX.sub("", text)
    text = _EMPHASIS.sub("", text)
    return _SPACE.sub(" ", text).strip()


def summarize_for_speech(text: str | None, limit: int = SPOKEN_SUMMARY_LIMIT) -> str:
    """Plain text of at most ``limit`` characters, cut at a word boundary."""
    plain = strip_markdown(text or "")
    if len(plain) <= limit:
        return plain
    cut = plain[: limit - 1]
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip(" ,;:.") + "…"


def holding_reply(agent_name: str) -> str:
    return f"Started on that with {agent_name}. I'll let you know when it's done."


def failure_reply(agent_name: str, status: str, error: str | None = None) -> str:
    base = _FAILURES.get(status, "{agent} didn't finish").format(agent=agent_name)
    if error and status == "failed":
        return f"{base}: {error}."
    return f"{base}."
```

Run: `.venv/bin/pytest tests/test_text.py -q`
Expected: `4 passed`

- [ ] **Step 3: Write the failing tracker tests**

`tests/test_session_tracker.py`:

```python
"""Session tracker tests against the fake server."""

from __future__ import annotations

import asyncio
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
    OmnigentClient,
    TokenSource,
)
from custom_components.omnigent.policy import Policy, PolicyDenied
from custom_components.omnigent.session_tracker import SessionTracker

from .fake_omnigent import FakeOmnigent, Reply


async def until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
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


async def test_start_session_uses_launch_settings(tracker: SessionTracker, omnigent: FakeOmnigent) -> None:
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


async def test_failed_reply(hass: HomeAssistant, tracker: SessionTracker, omnigent: FakeOmnigent) -> None:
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
    await tracker.start_turn(sid, "long job", origin="voice", satellite_id="assist_satellite.kitchen")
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
        omnigent.emit(sid, "response.elicitation_request", {"elicitation_id": "el-1", "params": {"message": "Deploy?"}})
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
```

- [ ] **Step 4: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_session_tracker.py -q`
Expected: FAIL with `ModuleNotFoundError: ... omnigent.session_tracker`

- [ ] **Step 5: Write `session_tracker.py`**

```python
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

    @property
    def done(self) -> bool:
        return self.status in DONE_STATUSES

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TurnState:
        names = {f.name for f in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in names})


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

    async def wait(self, timeout: float) -> bool:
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

    async def iter_text(self, timeout: float) -> AsyncIterator[str]:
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
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}.tracker")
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

    # ---- lifecycle -------------------------------------------------------

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._created = {str(k): float(v) for k, v in (data.get("created") or {}).items()}
        self._conversations = {str(k): dict(v) for k, v in (data.get("conversations") or {}).items()}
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
        if self._unsub_limits is not None:
            self._unsub_limits()
            self._unsub_limits = None
        tasks = [stream.task for stream in self._streams.values() if stream.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._streams.clear()
        await self._store.async_save(self._data())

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
            self._conversations[key] = {"session_id": session_id, "agent_id": agent_id, "last_used": now}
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
        info = await self._client.get_session(session_id)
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
        connected = self._ensure_stream(session_id)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(STREAM_CONNECT_TIMEOUT):
                await connected.wait()
        try:
            state.item_id = await self._client.send_message(session_id, text)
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
                    self._finish(handle, "untracked", error="Stopped following after the time limit")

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
                        self._client.stream_events(session_id, on_connected=stream.connected.set)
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
                stream.connected.set()  # don't hold up start_turn while backing off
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
        """After a dropped stream or a restart, finish turns the server already answered."""
        running = self._running.get(session_id)
        if not running:
            return
        try:
            info = await self._client.get_session(session_id)
            if info.status == "failed":
                self._finish_all(session_id, "failed", error="The session failed")
                return
            if info.status != "idle":
                return
            text = await self._client.latest_assistant_text(
                session_id, after_item_id=running[-1].state.item_id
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
        self._finish_all(session_id, "completed", text=text)

    # ---- persistence -----------------------------------------------------

    def _data(self) -> dict[str, Any]:
        return {
            "created": self._created,
            "conversations": self._conversations,
            "turns": [state.as_dict() for state in self.active_turns],
        }

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(self._data, 1)
```

- [ ] **Step 6: Run the tracker tests to verify they pass**

Run: `.venv/bin/pytest tests/test_session_tracker.py tests/test_text.py -q`
Expected: all pass. If a test hangs, a stream task is not ending; check `_close_stream_if_idle` is reached from `_finish`.

- [ ] **Step 7: Wire the tracker into `__init__.py`**

In `custom_components/omnigent/__init__.py`:

1. Replace `from .const import CONF_REFRESH_TOKEN, CONF_SERVER_URL, DOMAIN` with:

```python
from .const import (
    CONF_REFRESH_TOKEN,
    CONF_SERVER_URL,
    DEFAULT_TRACK_LIMIT,
    DOMAIN,
    OPT_TRACK_LIMIT,
)
```

2. Add these imports after the `from .omnigent_api import (...)` block:

```python
from .policy import Policy
from .session_tracker import SessionTracker
```

3. Add a field to `OmnigentRuntime`, below `reload_key: str`:

```python
    tracker: SessionTracker
```

4. Replace

```python
    entry.runtime_data = OmnigentRuntime(client=client, tokens=tokens, reload_key=_reload_key(entry))
```

with

```python
    tracker = SessionTracker(
        hass,
        entry.entry_id,
        client,
        Policy(entry.options),
        track_limit_seconds=60 * float(entry.options.get(OPT_TRACK_LIMIT, DEFAULT_TRACK_LIMIT)),
        on_auth_failed=lambda: entry.async_start_reauth(hass),
    )
    await tracker.async_load()
    entry.async_on_unload(tracker.async_shutdown)
    entry.runtime_data = OmnigentRuntime(
        client=client, tokens=tokens, reload_key=_reload_key(entry), tracker=tracker
    )
```

- [ ] **Step 8: Run all tests**

Run: `.venv/bin/pytest tests -q`
Expected: all pass.

- [ ] **Step 9: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`

```bash
git add custom_components/omnigent/text.py custom_components/omnigent/session_tracker.py custom_components/omnigent/__init__.py tests/test_text.py tests/test_session_tracker.py
```

```bash
git commit -m "feat: add the session tracker for streamed and background turns

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 10: Error mapping and actions

**Files:**
- Create: `custom_components/omnigent/error_map.py`
- Create: `custom_components/omnigent/services.py`, `custom_components/omnigent/services.yaml`
- Modify: `custom_components/omnigent/__init__.py` (`CONFIG_SCHEMA`, `async_setup`)
- Test: `tests/test_services.py`, plus one new test in `tests/test_strings.py`

**Interfaces:**
- Consumes: `SessionTracker` (Task 9) and `PolicyDenied` (Task 8).
- Produces from `error_map.py`: `spoken_error(err) -> str` and `to_ha_error(err) -> HomeAssistantError`.
- Produces from `services.py`: `async_setup_services(hass)`, which registers three actions:
  - `omnigent.start_session` returns `{session_id, url, handle?}`.
  - `omnigent.send_message` returns `{session_id, handle, status, reply, error, url}`.
  - `omnigent.get_status` returns `{session_id, handle?, status, reply, pending_approval, url}`.

- [ ] **Step 1: Write the failing tests**

`tests/test_services.py`:

```python
"""Action tests."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import DOMAIN

from .fake_omnigent import FakeOmnigent, Reply


async def _call(hass: HomeAssistant, service: str, data: dict) -> dict:
    return await hass.services.async_call(DOMAIN, service, data, blocking=True, return_response=True)


async def test_start_session_then_send_and_wait(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    started = await _call(hass, "start_session", {"agent": "claude"})
    sid = started["session_id"]
    assert started["url"] == f"{omnigent.url}/c/{sid}"
    assert omnigent.created_payloads[-1]["project_id"] == "proj-home"

    omnigent.queue_reply(sid, Reply(deltas=["po", "ng"]))
    sent = await _call(hass, "send_message", {"session_id": sid, "message": "ping", "wait": 5})
    assert (sent["status"], sent["reply"]) == ("completed", "pong")

    status = await _call(hass, "get_status", {"handle": sent["handle"]})
    assert status["status"] == "completed"
    assert status["pending_approval"] is False


async def test_send_message_to_agent_without_waiting(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    sent = await _call(hass, "send_message", {"agent": "agent-claude", "message": "start"})
    assert sent["status"] == "running"
    assert sent["reply"] is None
    assert omnigent.sessions[sent["session_id"]].events[-1]["type"] == "message"


async def test_get_status_for_allowed_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    ops = omnigent.add_session(project_id="proj-ops")
    omnigent.add_assistant_item(ops.id, "green")
    status = await _call(hass, "get_status", {"session_id": ops.id})
    assert (status["status"], status["reply"]) == ("idle", "green")


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("start_session", {"agent": "Codex"}),
        ("send_message", {"message": "hi"}),
        ("get_status", {"handle": "nope"}),
    ],
)
async def test_validation_errors(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, service: str, data: dict
) -> None:
    with pytest.raises(ServiceValidationError):
        await _call(hass, service, data)


async def test_disallowed_session_is_refused(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    private = omnigent.add_session(project_id="proj-private", title="Secrets")
    with pytest.raises(ServiceValidationError, match="Secrets"):
        await _call(hass, "send_message", {"session_id": private.id, "message": "hi"})
    assert private.events == []
```

Append to `tests/test_strings.py`:

```python
def test_every_action_has_strings() -> None:
    import yaml

    services = yaml.safe_load((ROOT / "services.yaml").read_text())
    strings = json.loads((ROOT / "strings.json").read_text())["services"]
    assert set(services) == set(strings)
    for name, spec in services.items():
        assert set(spec.get("fields", {})) == set(strings[name]["fields"])
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_services.py tests/test_strings.py -q`
Expected: FAIL. The actions are not registered (`ServiceNotFound`), and `services.yaml` is missing.

- [ ] **Step 3: Write `error_map.py`**

```python
"""Turn client and policy errors into HA exceptions or spoken replies."""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .omnigent_api import AuthExpired, CannotConnect, HostOffline, NotFound, RateLimited
from .policy import PolicyDenied


def spoken_error(err: Exception) -> str:
    if isinstance(err, PolicyDenied):
        return str(err)
    if isinstance(err, AuthExpired):
        return "Omnigent needs you to sign in again in Home Assistant."
    if isinstance(err, RateLimited):
        return "Omnigent is busy right now; try again in a moment."
    if isinstance(err, HostOffline):
        return "That agent's computer is offline right now."
    if isinstance(err, NotFound):
        return "That Omnigent session no longer exists."
    if isinstance(err, CannotConnect):
        return "I can't reach Omnigent right now."
    return "Omnigent ran into a problem with that request."


def to_ha_error(err: Exception) -> HomeAssistantError:
    if isinstance(err, PolicyDenied | NotFound | HostOffline):
        return ServiceValidationError(spoken_error(err))
    if isinstance(err, RateLimited) and err.retry_after:
        return HomeAssistantError(
            f"Omnigent is rate limiting requests; retry in {err.retry_after:.0f} seconds."
        )
    return HomeAssistantError(spoken_error(err))
```

- [ ] **Step 4: Write `services.yaml`**

```yaml
start_session:
  fields:
    config_entry_id:
      selector:
        config_entry:
          integration: omnigent
    agent:
      required: true
      example: Claude
      selector:
        text:
    message:
      selector:
        text:
          multiline: true

send_message:
  fields:
    config_entry_id:
      selector:
        config_entry:
          integration: omnigent
    session_id:
      selector:
        text:
    agent:
      example: Claude
      selector:
        text:
    message:
      required: true
      selector:
        text:
          multiline: true
    wait:
      default: 0
      selector:
        number:
          min: 0
          max: 300
          unit_of_measurement: s

get_status:
  fields:
    config_entry_id:
      selector:
        config_entry:
          integration: omnigent
    handle:
      selector:
        text:
    session_id:
      selector:
        text:
```

- [ ] **Step 5: Write `services.py`**

```python
"""Actions: start_session, send_message, get_status."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, LLM_REPLY_LIMIT
from .error_map import to_ha_error
from .omnigent_api import AuthExpired, OmnigentApiError
from .policy import PolicyDenied

if TYPE_CHECKING:
    from . import OmnigentConfigEntry
    from .session_tracker import SessionTracker, TurnState

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_AGENT = "agent"
ATTR_MESSAGE = "message"
ATTR_SESSION_ID = "session_id"
ATTR_WAIT = "wait"
ATTR_HANDLE = "handle"

START_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_AGENT): cv.string,
        vol.Optional(ATTR_MESSAGE): cv.string,
    }
)
SEND_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Exclusive(ATTR_SESSION_ID, "target"): cv.string,
        vol.Exclusive(ATTR_AGENT, "target"): cv.string,
        vol.Required(ATTR_MESSAGE): cv.string,
        vol.Optional(ATTR_WAIT, default=0): vol.All(vol.Coerce(float), vol.Range(min=0, max=300)),
    }
)
STATUS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Exclusive(ATTR_HANDLE, "target"): cv.string,
        vol.Exclusive(ATTR_SESSION_ID, "target"): cv.string,
    }
)


def _entry(hass: HomeAssistant, call: ServiceCall) -> OmnigentConfigEntry:
    entries = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED
    ]
    if wanted := call.data.get(ATTR_CONFIG_ENTRY_ID):
        entries = [e for e in entries if e.entry_id == wanted]
    if not entries:
        raise ServiceValidationError("No loaded Omnigent account matches.")
    if len(entries) > 1:
        raise ServiceValidationError("More than one Omnigent account is set up; set config_entry_id.")
    return entries[0]


async def _run[T](hass: HomeAssistant, entry: OmnigentConfigEntry, work: Callable[[], Awaitable[T]]) -> T:
    try:
        return await work()
    except AuthExpired as err:
        entry.async_start_reauth(hass)
        raise to_ha_error(err) from err
    except (PolicyDenied, OmnigentApiError) as err:
        raise to_ha_error(err) from err


def _agent_id(tracker: SessionTracker, name: str) -> str:
    agent_id = tracker.policy.find_agent(name)
    if agent_id is None:
        raise ServiceValidationError(f"The agent {name} isn't allowed for Home Assistant.")
    return agent_id


def _turn_response(tracker: SessionTracker, state: TurnState) -> dict[str, Any]:
    return {
        "session_id": state.session_id,
        "handle": state.handle,
        "status": state.status,
        "reply": state.text[:LLM_REPLY_LIMIT] if state.done else None,
        "error": state.error,
        "url": tracker.session_url(state.session_id),
    }


async def _start_session(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call.hass, call)
    tracker = entry.runtime_data.tracker
    agent_id = _agent_id(tracker, call.data[ATTR_AGENT])

    async def work() -> dict[str, Any]:
        session_id = await tracker.start_session(agent_id)
        result: dict[str, Any] = {"session_id": session_id, "url": tracker.session_url(session_id)}
        if message := call.data.get(ATTR_MESSAGE):
            handle = await tracker.start_turn(session_id, message, origin="action")
            result["handle"] = handle.handle
        return result

    return await _run(call.hass, entry, work)


async def _send_message(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call.hass, call)
    tracker = entry.runtime_data.tracker
    session_id: str | None = call.data.get(ATTR_SESSION_ID)
    agent_id = _agent_id(tracker, call.data[ATTR_AGENT]) if ATTR_AGENT in call.data else None
    if session_id is None and agent_id is None:
        raise ServiceValidationError("Give either session_id or agent.")

    async def work() -> dict[str, Any]:
        target = session_id if session_id is not None else await tracker.start_session(str(agent_id))
        handle = await tracker.start_turn(target, call.data[ATTR_MESSAGE], origin="action")
        await handle.wait(call.data[ATTR_WAIT])
        return _turn_response(tracker, handle.state)

    return await _run(call.hass, entry, work)


async def _get_status(call: ServiceCall) -> ServiceResponse:
    entry = _entry(call.hass, call)
    tracker = entry.runtime_data.tracker
    if handle := call.data.get(ATTR_HANDLE):
        state = tracker.get_turn(handle)
        if state is None:
            raise ServiceValidationError("Unknown request handle; it may have expired.")
        return {
            **_turn_response(tracker, state),
            "pending_approval": state.session_id in tracker.approvals,
        }
    session_id = call.data.get(ATTR_SESSION_ID)
    if session_id is None:
        raise ServiceValidationError("Give either handle or session_id.")

    async def work() -> dict[str, Any]:
        info, text = await tracker.read_session(session_id)
        return {
            "session_id": session_id,
            "status": info.status,
            "reply": text[:LLM_REPLY_LIMIT] if text else None,
            "pending_approval": info.pending_approvals > 0 or session_id in tracker.approvals,
            "url": tracker.session_url(session_id),
        }

    return await _run(call.hass, entry, work)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN, "start_session", _start_session, schema=START_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "send_message", _send_message, schema=SEND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "get_status", _get_status, schema=STATUS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
```

- [ ] **Step 6: Register the actions at component setup**

In `custom_components/omnigent/__init__.py`, add these imports:

```python
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .services import async_setup_services
```

Below `PLATFORMS: list[Platform] = []`, add:

```python
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions once, for all entries."""
    async_setup_services(hass)
    return True
```

- [ ] **Step 7: Run all tests**

Run: `.venv/bin/pytest tests -q`
Expected: all pass.

- [ ] **Step 8: Lint and commit**

Run: `.venv/bin/ruff check . && .venv/bin/ruff format .` (formatting fixes the hand-wrapped `async_register` calls), then `.venv/bin/ruff format --check .`

```bash
git add custom_components/omnigent tests/test_services.py tests/test_strings.py
```

```bash
git commit -m "feat: add start_session, send_message and get_status actions

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

## Phase 3 — Conversation agent

### Task 11: Conversation agent and its subentry flow

**Files:**
- Create: `custom_components/omnigent/conversation.py`
- Modify: `custom_components/omnigent/config_flow.py` (subentry hook)
- Modify: `custom_components/omnigent/__init__.py` (add `Platform.CONVERSATION`)
- Test: `tests/test_conversation.py`

**Interfaces:**
- Consumes:
  - `SessionTracker.session_for_conversation`, `start_turn`, `forget_session` and `policy.agent_launch` (Tasks 8–9).
  - `TurnHandle.iter_text` (Task 9).
  - `spoken_error` (Task 10), and `holding_reply` and `failure_reply` (Task 9).
  - `FakeOmnigent.default_reply` (Task 2).
- Produces:
  - `OmnigentConversationEntity`, one per `conversation` subentry, with unique ID = subentry ID.
  - `ConversationSubentryFlow`, with steps `user` and `reconfigure`.
  - Subentry data `{agent_id, idle_minutes, allowed_users}`; the title is the agent's display name in HA.

- [ ] **Step 1: Write the failing tests**

`tests/test_conversation.py`:

```python
"""Conversation agent tests."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import (
    CONF_SERVER_URL,
    DOMAIN,
    OPT_AGENTS,
    OPT_VOICE_WAIT,
    SUB_AGENT_ID,
    SUB_ALLOWED_USERS,
    SUB_IDLE_MINUTES,
    SUBENTRY_CONVERSATION,
)
from custom_components.omnigent.text import holding_reply

from .fake_omnigent import FakeOmnigent, Reply


@pytest.fixture
def allowed_users() -> list[str]:
    return []


@pytest.fixture
def config_entry(
    hass: HomeAssistant,
    omnigent: FakeOmnigent,
    entry_options: dict[str, Any],
    allowed_users: list[str],
) -> MockConfigEntry:
    options = {**copy.deepcopy(entry_options), OPT_VOICE_WAIT: 1}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Omnigent (127.0.0.1)",
        unique_id=f"{omnigent.url}|user-1",
        data={CONF_SERVER_URL: omnigent.url, **omnigent.issue_credentials("user-1")},
        options=options,
        subentries_data=[
            ConfigSubentryData(
                data={SUB_AGENT_ID: "agent-claude", SUB_IDLE_MINUTES: 60, SUB_ALLOWED_USERS: allowed_users},
                subentry_type=SUBENTRY_CONVERSATION,
                title="House agent",
                unique_id=None,
            )
        ],
    )
    entry.add_to_hass(hass)
    return entry


def _agent_entity(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    subentry_id = next(iter(entry.subentries))
    entity_id = er.async_get(hass).async_get_entity_id("conversation", DOMAIN, subentry_id)
    assert entity_id is not None
    return entity_id


async def _ask(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    text: str,
    conversation_id: str | None = None,
    context: Context | None = None,
) -> conversation.ConversationResult:
    return await conversation.async_converse(
        hass, text, conversation_id, context or Context(), agent_id=_agent_entity(hass, entry)
    )


def _speech(result: conversation.ConversationResult) -> str:
    return result.response.speech["plain"]["speech"]


async def test_inline_reply(hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry) -> None:
    omnigent.default_reply = Reply(deltas=["po", "ng"])
    result = await _ask(hass, loaded_entry, "ping")
    assert _speech(result) == "pong"
    assert omnigent.created_payloads[-1]["project_id"] == "proj-home"


async def test_holding_reply_when_slow(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=[], final="done later", delay=3)
    result = await _ask(hass, loaded_entry, "big job")
    assert _speech(result) == holding_reply("Claude")


async def test_same_conversation_reuses_the_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    first = await _ask(hass, loaded_entry, "one")
    await _ask(hass, loaded_entry, "two", conversation_id=first.conversation_id)
    assert len(omnigent.created_payloads) == 1


async def test_deleted_session_is_replaced_once(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    first = await _ask(hass, loaded_entry, "one")
    omnigent.sessions.clear()
    second = await _ask(hass, loaded_entry, "two", conversation_id=first.conversation_id)
    assert _speech(second) == "ok"
    assert len(omnigent.created_payloads) == 2


async def test_agent_removed_from_allowlist_is_refused(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    first = await _ask(hass, loaded_entry, "one")
    hass.config_entries.async_update_entry(
        loaded_entry, options={**loaded_entry.options, OPT_AGENTS: {}}
    )
    await hass.async_block_till_done()
    result = await _ask(hass, loaded_entry, "two", conversation_id=first.conversation_id)
    assert "isn't allowed" in _speech(result)


@pytest.mark.parametrize("allowed_users", [["user-allowed"]])
async def test_allowed_users_apply_to_chat_not_voice(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"])
    refused = await _ask(hass, loaded_entry, "hi", context=Context(user_id="someone-else"))
    assert "aren't allowed" in _speech(refused)
    voice = await _ask(hass, loaded_entry, "hi", context=Context())
    assert _speech(voice) == "ok"


async def test_subentry_flow_creates_agent(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await hass.config_entries.subentries.async_init(
        (loaded_entry.entry_id, SUBENTRY_CONVERSATION), context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"name": "Garage helper", SUB_AGENT_ID: "agent-claude", SUB_IDLE_MINUTES: 30},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    created = [s for s in loaded_entry.subentries.values() if s.title == "Garage helper"]
    assert created[0].data == {SUB_AGENT_ID: "agent-claude", SUB_IDLE_MINUTES: 30, SUB_ALLOWED_USERS: []}


async def test_subentry_flow_needs_an_allowed_agent(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(loaded_entry, options={**loaded_entry.options, OPT_AGENTS: {}})
    await hass.async_block_till_done()
    result = await hass.config_entries.subentries.async_init(
        (loaded_entry.entry_id, SUBENTRY_CONVERSATION), context={"source": "user"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_agents"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_conversation.py -q`
Expected: FAIL. No conversation entity exists, so `_agent_entity` asserts.

- [ ] **Step 3: Write `conversation.py`**

```python
"""Omnigent as an Assist conversation agent, one entity per subentry."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, Literal

import voluptuous as vol
from homeassistant.components import conversation
from homeassistant.config_entries import ConfigSubentry, ConfigSubentryFlow, SubentryFlowResult
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    AGENT_NAME,
    DEFAULT_IDLE_MINUTES,
    DEFAULT_VOICE_WAIT,
    DOMAIN,
    OPT_AGENTS,
    OPT_VOICE_WAIT,
    SUB_AGENT_ID,
    SUB_ALLOWED_USERS,
    SUB_IDLE_MINUTES,
    SUBENTRY_CONVERSATION,
)
from .error_map import spoken_error
from .omnigent_api import AuthExpired, HostOffline, NotFound, OmnigentApiError
from .policy import PolicyDenied
from .session_tracker import SessionTracker, TurnHandle
from .text import failure_reply, holding_reply

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

PARALLEL_UPDATES = 0
CONF_NAME = "name"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OmnigentConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_CONVERSATION:
            continue
        async_add_entities(
            [OmnigentConversationEntity(entry, subentry)], config_subentry_id=subentry.subentry_id
        )


async def _deltas(
    handle: TurnHandle, wait: float
) -> AsyncIterator[conversation.AssistantContentDeltaDict]:
    yield {"role": "assistant"}
    got_text = False
    async for piece in handle.iter_text(wait):
        got_text = True
        yield {"content": piece}
    state = handle.state
    if not state.done:
        yield {"content": ("\n\n" if got_text else "") + holding_reply(state.agent_name)}
    elif state.status != "completed":
        yield {"content": failure_reply(state.agent_name, state.status, state.error)}
    elif not got_text:
        yield {"content": "Done."}


class OmnigentConversationEntity(conversation.ConversationEntity):
    """Sends each Assist utterance to one Omnigent agent."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supports_streaming = True

    def __init__(self, entry: OmnigentConfigEntry, subentry: ConfigSubentry) -> None:
        self._entry = entry
        self._subentry = subentry
        self._attr_unique_id = subentry.subentry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="Omnigent",
            model="Conversation agent",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        allowed = self._subentry.data.get(SUB_ALLOWED_USERS) or []
        user_id = user_input.context.user_id
        if allowed and user_id is not None and user_id not in allowed:
            return self._reply(user_input, chat_log, "You aren't allowed to use this Omnigent agent.")
        tracker = self._entry.runtime_data.tracker
        try:
            handle = await self._start_turn(tracker, user_input, chat_log)
        except (PolicyDenied, OmnigentApiError) as err:
            if isinstance(err, AuthExpired):
                self._entry.async_start_reauth(self.hass)
            return self._reply(user_input, chat_log, spoken_error(err))
        wait = float(self._entry.options.get(OPT_VOICE_WAIT, DEFAULT_VOICE_WAIT))
        async for _content in chat_log.async_add_delta_content_stream(
            self.entity_id, _deltas(handle, wait)
        ):
            pass
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    async def _start_turn(
        self,
        tracker: SessionTracker,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> TurnHandle:
        data = self._subentry.data
        agent_id = str(data[SUB_AGENT_ID])
        tracker.policy.agent_launch(agent_id)  # refuse even when a session already exists
        idle_seconds = 60 * float(data.get(SUB_IDLE_MINUTES, DEFAULT_IDLE_MINUTES))
        for attempt in (1, 2):
            session_id = await tracker.session_for_conversation(
                conversation_id=chat_log.conversation_id,
                scope=self._subentry.subentry_id,
                agent_id=agent_id,
                idle_seconds=idle_seconds,
            )
            try:
                return await tracker.start_turn(
                    session_id, user_input.text, origin="voice", satellite_id=user_input.satellite_id
                )
            except (NotFound, HostOffline):
                tracker.forget_session(session_id)
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def _reply(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
        text: str,
    ) -> conversation.ConversationResult:
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=text)
        )
        return conversation.async_get_result_from_chat_log(user_input, chat_log)


class ConversationSubentryFlow(ConfigSubentryFlow):
    """Add or change an Omnigent conversation agent."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("user", user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        return await self._form("reconfigure", user_input, {**subentry.data, CONF_NAME: subentry.title})

    async def _form(
        self, step_id: str, user_input: dict[str, Any] | None, current: dict[str, Any]
    ) -> SubentryFlowResult:
        entry = self._get_entry()
        agents = {
            agent_id: str(cfg.get(AGENT_NAME) or agent_id)
            for agent_id, cfg in (entry.options.get(OPT_AGENTS) or {}).items()
        }
        if not agents:
            return self.async_abort(reason="no_agents")
        if user_input is not None:
            data = {
                SUB_AGENT_ID: user_input[SUB_AGENT_ID],
                SUB_IDLE_MINUTES: int(user_input[SUB_IDLE_MINUTES]),
                SUB_ALLOWED_USERS: list(user_input.get(SUB_ALLOWED_USERS, [])),
            }
            title = str(user_input[CONF_NAME]).strip() or agents[data[SUB_AGENT_ID]]
            if step_id == "reconfigure":
                return self.async_update_and_abort(
                    entry, self._get_reconfigure_subentry(), data=data, title=title
                )
            return self.async_create_entry(title=title, data=data)

        users = [
            user
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=current.get(CONF_NAME, "Omnigent")): TextSelector(),
                vol.Required(
                    SUB_AGENT_ID, default=current.get(SUB_AGENT_ID, next(iter(agents)))
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[SelectOptionDict(value=a, label=n) for a, n in agents.items()],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    SUB_IDLE_MINUTES, default=current.get(SUB_IDLE_MINUTES, DEFAULT_IDLE_MINUTES)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=5, max=1440, step=5, mode=NumberSelectorMode.BOX, unit_of_measurement="min"
                    )
                ),
                vol.Optional(
                    SUB_ALLOWED_USERS, default=current.get(SUB_ALLOWED_USERS, [])
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[SelectOptionDict(value=u.id, label=u.name or u.id) for u in users],
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema)
```

- [ ] **Step 4: Register the platform and the subentry type**

In `custom_components/omnigent/__init__.py`, replace `PLATFORMS: list[Platform] = []` with:

```python
PLATFORMS: list[Platform] = [Platform.CONVERSATION]
```

In `custom_components/omnigent/config_flow.py`:

1. In the `homeassistant.config_entries` import, add `ConfigSubentryFlow` to the imported names.
2. Add `from .conversation import ConversationSubentryFlow` after `from .options_flow import OmnigentOptionsFlow`.
3. Add `SUBENTRY_CONVERSATION` to the `from .const import ...` names.
4. Add this method to `OmnigentConfigFlow`, below `async_get_options_flow`:

```python
    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Conversation agents are subentries."""
        return {SUBENTRY_CONVERSATION: ConversationSubentryFlow}
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests -q`
Expected: all pass. `test_holding_reply_when_slow` takes about 1 s because of the 1 s voice wait.

- [ ] **Step 6: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`

```bash
git add custom_components/omnigent tests/test_conversation.py
```

```bash
git commit -m "feat: add Omnigent conversation agents as config subentries

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

## Phase 4 — LLM API

### Task 12: LLM API "Omnigent"

**Files:**
- Create: `custom_components/omnigent/llm_api.py`
- Modify: `custom_components/omnigent/__init__.py` (register the API per entry)
- Test: `tests/test_llm_api.py`

**Interfaces:**
- Consumes: `SessionTracker` (Task 9), `OmnigentClient.list_sessions` (Task 4) and `spoken_error` (Task 10).
- Produces:
  - `OmnigentLLMApi(hass=, id=f"omnigent-{entry_id}", name="Omnigent", entry=)`, with three tools:
    - `list_omnigent_targets()`
    - `ask_omnigent(target, request, wait_seconds=8)`
    - `get_omnigent_status(handle)`
  - `satellite_for_device(hass, device_id) -> str | None`

- [ ] **Step 1: Write the failing tests**

`tests/test_llm_api.py`:

```python
"""LLM API tests."""

from __future__ import annotations

from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er, llm
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .fake_omnigent import FakeOmnigent, Reply


def _context(device_id: str | None = None) -> llm.LLMContext:
    return llm.LLMContext(
        platform="test", context=Context(), language="en", assistant="conversation", device_id=device_id
    )


async def _call(hass: HomeAssistant, entry: MockConfigEntry, tool: str, args: dict, device_id: str | None = None):
    api = await llm.async_get_api(hass, f"omnigent-{entry.entry_id}", _context(device_id))
    return await api.async_call_tool(llm.ToolInput(tool_name=tool, tool_args=args))


async def test_api_is_registered(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    ids = [api.id for api in llm.async_get_apis(hass)]
    assert f"omnigent-{loaded_entry.entry_id}" in ids


async def test_ask_answers_inline_and_reuses_the_agent_session(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["pong"])
    first = await _call(hass, loaded_entry, "ask_omnigent", {"target": "Claude", "request": "ping"})
    assert (first["status"], first["reply"]) == ("completed", "pong")
    await _call(hass, loaded_entry, "ask_omnigent", {"target": "Claude", "request": "again"})
    assert len(omnigent.created_payloads) == 1


async def test_ask_without_waiting_then_status(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["later"], delay=0.2)
    started = await _call(
        hass, loaded_entry, "ask_omnigent", {"target": "Claude", "request": "go", "wait_seconds": 0}
    )
    assert started["status"] == "running"
    assert "Started on that" in started["message"]
    handle = loaded_entry.runtime_data.tracker.get_turn(started["handle"])
    assert handle is not None
    status = await _call(hass, loaded_entry, "get_omnigent_status", {"handle": started["handle"]})
    assert status["status"] in ("running", "completed")


async def test_list_shows_only_reachable_targets(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    ops = omnigent.add_session(project_id="proj-ops", title="Deploys")
    omnigent.add_session(project_id="proj-private", title="Secrets")
    result = await _call(hass, loaded_entry, "list_omnigent_targets", {})
    assert result["agents"] == [{"id": "agent-claude", "name": "Claude"}]
    assert [s["id"] for s in result["sessions"]] == [ops.id]


async def test_disallowed_session_returns_an_error(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    private = omnigent.add_session(project_id="proj-private", title="Secrets")
    result = await _call(hass, loaded_entry, "ask_omnigent", {"target": private.id, "request": "hi"})
    assert "Secrets" in result["error"]
    assert private.events == []


async def test_device_maps_to_its_satellite(
    hass: HomeAssistant,
    omnigent: FakeOmnigent,
    loaded_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    device = device_registry.async_get_or_create(
        config_entry_id=loaded_entry.entry_id, identifiers={("test", "kitchen")}
    )
    satellite = entity_registry.async_get_or_create(
        "assist_satellite", "test", "kitchen-sat", device_id=device.id
    )
    started = await _call(
        hass,
        loaded_entry,
        "ask_omnigent",
        {"target": "Claude", "request": "go", "wait_seconds": 0},
        device_id=device.id,
    )
    turn = loaded_entry.runtime_data.tracker.get_turn(started["handle"])
    assert turn is not None and turn.satellite_id == satellite.entity_id
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_llm_api.py -q`
Expected: FAIL with `HomeAssistantError: API omnigent-... not found`.

- [ ] **Step 3: Write `llm_api.py`**

```python
"""LLM API "Omnigent": tools any LLM conversation agent can use."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, llm
from homeassistant.util.json import JsonObjectType

from .const import DEFAULT_IDLE_MINUTES, LLM_REPLY_LIMIT
from .error_map import spoken_error
from .omnigent_api import AuthExpired, OmnigentApiError
from .policy import PolicyDenied
from .text import holding_reply

if TYPE_CHECKING:
    from . import OmnigentConfigEntry
    from .session_tracker import SessionTracker

API_PROMPT = (
    "Omnigent runs software agents on the user's computers. Use these tools only when the user "
    "asks for work done by an Omnigent agent, such as coding, research or operations. They "
    "cannot control the home. Long requests keep running after you reply; say it has started."
)
MAX_TOOL_WAIT = 8


def satellite_for_device(hass: HomeAssistant, device_id: str | None) -> str | None:
    if device_id is None:
        return None
    for entity in er.async_entries_for_device(er.async_get(hass), device_id):
        if entity.domain == "assist_satellite":
            return entity.entity_id
    return None


class _OmnigentTool(llm.Tool):
    def __init__(self, entry: OmnigentConfigEntry) -> None:
        self._entry = entry

    @property
    def _tracker(self) -> SessionTracker:
        return self._entry.runtime_data.tracker

    async def _guard(
        self, hass: HomeAssistant, work: Callable[[], Awaitable[JsonObjectType]]
    ) -> JsonObjectType:
        try:
            return await work()
        except (PolicyDenied, OmnigentApiError) as err:
            if isinstance(err, AuthExpired):
                self._entry.async_start_reauth(hass)
            return {"error": spoken_error(err)}


class ListTargetsTool(_OmnigentTool):
    name = "list_omnigent_targets"
    description = "List the Omnigent agents and sessions Home Assistant may use."
    parameters = vol.Schema({})

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> JsonObjectType:
        async def work() -> JsonObjectType:
            tracker = self._tracker
            client = self._entry.runtime_data.client
            sessions = []
            for project_id in sorted(tracker.policy.reachable_project_ids()):
                for info in await client.list_sessions(project_id, limit=10):
                    if project_id == tracker.policy.home_project_id and not tracker.is_created_here(info.id):
                        continue
                    sessions.append({"id": info.id, "title": info.title, "status": info.status})
            agents = [{"id": a, "name": n} for a, n in tracker.policy.allowed_agents.items()]
            return {"agents": agents, "sessions": sessions}

        return await self._guard(hass, work)


class AskTool(_OmnigentTool):
    name = "ask_omnigent"
    description = (
        "Send a request to an Omnigent agent (by agent name) or session (by session id). "
        "Returns the reply, or a handle if it is still running. Does not control the home."
    )
    parameters = vol.Schema(
        {
            vol.Required("target"): str,
            vol.Required("request"): str,
            vol.Optional("wait_seconds", default=MAX_TOOL_WAIT): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=MAX_TOOL_WAIT)
            ),
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> JsonObjectType:
        args = tool_input.tool_args

        async def work() -> JsonObjectType:
            tracker = self._tracker
            agent_id = tracker.policy.find_agent(args["target"])
            if agent_id is not None:
                session_id = await tracker.session_for_conversation(
                    conversation_id=None,
                    scope=f"llm:{agent_id}",
                    agent_id=agent_id,
                    idle_seconds=DEFAULT_IDLE_MINUTES * 60,
                )
            else:
                session_id = str(args["target"])
            handle = await tracker.start_turn(
                session_id,
                args["request"],
                origin="tool",
                satellite_id=satellite_for_device(hass, llm_context.device_id),
            )
            state = handle.state
            if await handle.wait(args.get("wait_seconds", MAX_TOOL_WAIT)):
                return {
                    "status": state.status,
                    "reply": state.text[:LLM_REPLY_LIMIT],
                    "error": state.error,
                    "handle": state.handle,
                }
            return {"status": "running", "handle": state.handle, "message": holding_reply(state.agent_name)}

        return await self._guard(hass, work)


class StatusTool(_OmnigentTool):
    name = "get_omnigent_status"
    description = "Get the status and latest reply of a request started with ask_omnigent."
    parameters = vol.Schema({vol.Required("handle"): str})

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> JsonObjectType:
        state = self._tracker.get_turn(tool_input.tool_args["handle"])
        if state is None:
            return {"error": "Unknown handle; it may have expired."}
        return {
            "status": state.status,
            "reply": state.text[:LLM_REPLY_LIMIT] if state.done else None,
            "pending_approval": state.session_id in self._tracker.approvals,
        }


@dataclass(slots=True, kw_only=True)
class OmnigentLLMApi(llm.API):
    entry: OmnigentConfigEntry

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        return llm.APIInstance(
            api=self,
            api_prompt=API_PROMPT,
            llm_context=llm_context,
            tools=[ListTargetsTool(self.entry), AskTool(self.entry), StatusTool(self.entry)],
        )
```

- [ ] **Step 4: Register the API in `__init__.py`**

Add the imports:

```python
from homeassistant.helpers import llm

from .llm_api import OmnigentLLMApi
```

In `async_setup_entry`, directly after the `entry.runtime_data = OmnigentRuntime(...)` statement, add:

```python
    entry.async_on_unload(
        llm.async_register_api(
            hass,
            OmnigentLLMApi(hass=hass, id=f"{DOMAIN}-{entry.entry_id}", name="Omnigent", entry=entry),
        )
    )
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests -q`
Expected: all pass.

- [ ] **Step 6: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`

```bash
git add custom_components/omnigent tests/test_llm_api.py
```

```bash
git commit -m "feat: add the Omnigent LLM API for other Assist agents

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

## Phase 5 — Entities, announcements, diagnostics and contracts

### Task 13: Coordinator and status entities

**Files:**
- Create: `custom_components/omnigent/coordinator.py`, `custom_components/omnigent/entity.py`
- Create: `custom_components/omnigent/sensor.py`, `custom_components/omnigent/binary_sensor.py`, `custom_components/omnigent/event.py`
- Modify: `custom_components/omnigent/__init__.py`
- Test: `tests/test_entities.py`

**Interfaces:**
- Consumes: `SessionTracker.sync_approvals`, `approvals`, `active_turns` and its listeners (Task 9); `OmnigentClient.list_sessions` (Task 4).
- Produces:
  - `OmnigentCoordinator`, a `DataUpdateCoordinator[dict[str, dict[str, str]]]` polling every 60 s.
  - `OmnigentRuntime.coordinator`.
  - Entities, each with unique ID `f"{entry_id}_{key}"`:
    - `sensor` keys `active_turns` and `pending_approvals`
    - `binary_sensor` key `connected`
    - `event` key `activity`, with event types `turn_finished`, `turn_failed` and `approval_needed`

- [ ] **Step 1: Write the failing tests**

`tests/test_entities.py`:

```python
"""Coordinator and entity tests."""

from __future__ import annotations

import asyncio

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.const import DOMAIN

from .fake_omnigent import FakeOmnigent, Reply


def _entity(hass: HomeAssistant, platform: str, entry: MockConfigEntry, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{key}")
    assert entity_id is not None
    return entity_id


async def test_pending_approvals_from_poll(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    coordinator = loaded_entry.runtime_data.coordinator
    ops = omnigent.add_session(project_id="proj-ops", title="Deploys")
    omnigent.add_session(project_id="proj-private").pending_approvals = 1
    ops.pending_approvals = 1
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    pending = hass.states.get(_entity(hass, "sensor", loaded_entry, "pending_approvals"))
    assert pending.state == "1"
    assert pending.attributes["sessions"] == [
        {"session_id": ops.id, "title": "Deploys", "url": f"{omnigent.url}/c/{ops.id}"}
    ]
    activity = hass.states.get(_entity(hass, "event", loaded_entry, "activity"))
    assert activity.attributes["event_type"] == "approval_needed"

    ops.pending_approvals = 0
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(_entity(hass, "sensor", loaded_entry, "pending_approvals")).state == "0"


async def test_active_turns_and_finish_event(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    omnigent.default_reply = Reply(deltas=["ok"], delay=0.2)
    await hass.services.async_call(
        DOMAIN, "send_message", {"agent": "Claude", "message": "go"}, blocking=True, return_response=True
    )
    active = _entity(hass, "sensor", loaded_entry, "active_turns")
    assert hass.states.get(active).state == "1"
    await asyncio.sleep(0.5)
    await hass.async_block_till_done()
    assert hass.states.get(active).state == "0"
    activity = hass.states.get(_entity(hass, "event", loaded_entry, "activity"))
    assert activity.attributes["event_type"] == "turn_finished"
    assert activity.attributes["summary"] == "ok"


async def test_connected_follows_the_poll(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    connected = _entity(hass, "binary_sensor", loaded_entry, "connected")
    assert hass.states.get(connected).state == STATE_ON
    omnigent.next_status = (500, {})
    await loaded_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(connected).state == STATE_OFF
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_entities.py -q`
Expected: FAIL. No sensor entities exist.

- [ ] **Step 3: Write `coordinator.py` and `entity.py`**

`custom_components/omnigent/coordinator.py`:

```python
"""Poll reachable projects for sessions waiting on an approval."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import COORDINATOR_INTERVAL_SECONDS, DOMAIN
from .omnigent_api import AuthExpired, OmnigentApiError, OmnigentClient
from .session_tracker import SessionTracker

_LOGGER = logging.getLogger(__name__)


class OmnigentCoordinator(DataUpdateCoordinator[dict[str, dict[str, str]]]):
    """Data is ``{session_id: {"title", "message"}}`` for sessions waiting on the user."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: OmnigentClient, tracker: SessionTracker
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} approvals",
            update_interval=timedelta(seconds=COORDINATOR_INTERVAL_SECONDS),
        )
        self._client = client
        self._tracker = tracker

    async def _async_update_data(self) -> dict[str, dict[str, str]]:
        policy = self._tracker.policy
        pending: dict[str, dict[str, str]] = {}
        try:
            for project_id in sorted(policy.reachable_project_ids()):
                for session in await self._client.list_sessions(project_id):
                    if session.pending_approvals <= 0:
                        continue
                    if project_id == policy.home_project_id and not self._tracker.is_created_here(session.id):
                        continue
                    pending[session.id] = {
                        "title": session.title or session.agent_name or session.id,
                        "message": "Waiting for your approval",
                    }
        except AuthExpired as err:
            raise ConfigEntryAuthFailed("Omnigent sign-in has ended") from err
        except OmnigentApiError as err:
            raise UpdateFailed(str(err)) from err
        self._tracker.sync_approvals(pending)
        return pending
```

`custom_components/omnigent/entity.py`:

```python
"""Shared base for the integration's status entities."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CONF_SERVER_URL, DOMAIN

if TYPE_CHECKING:
    from . import OmnigentConfigEntry
    from .session_tracker import SessionTracker


class OmnigentEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: OmnigentConfigEntry, key: str) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Omnigent",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entry.data[CONF_SERVER_URL],
        )

    @property
    def _tracker(self) -> SessionTracker:
        return self._entry.runtime_data.tracker
```

- [ ] **Step 4: Write the three platforms**

`custom_components/omnigent/sensor.py`:

```python
"""Active-request and pending-approval counts."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import OmnigentEntity

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: OmnigentConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([ActiveTurnsSensor(entry), PendingApprovalsSensor(entry)])


class _TrackerSensor(OmnigentEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.async_add_listener(self.async_write_ha_state))


class ActiveTurnsSensor(_TrackerSensor):
    def __init__(self, entry: OmnigentConfigEntry) -> None:
        super().__init__(entry, "active_turns")

    @property
    def native_value(self) -> int:
        return len(self._tracker.active_turns)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "requests": [
                {
                    "session_id": t.session_id,
                    "agent": t.agent_name,
                    "origin": t.origin,
                    "started": datetime.fromtimestamp(t.started_at, UTC).isoformat(),
                }
                for t in self._tracker.active_turns
            ]
        }


class PendingApprovalsSensor(_TrackerSensor):
    def __init__(self, entry: OmnigentConfigEntry) -> None:
        super().__init__(entry, "pending_approvals")

    @property
    def native_value(self) -> int:
        return len(self._tracker.approvals)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "sessions": [
                {"session_id": a["session_id"], "title": a["title"], "url": a["url"]}
                for a in self._tracker.approvals.values()
            ]
        }
```

`custom_components/omnigent/binary_sensor.py`:

```python
"""Whether the last poll reached the Omnigent server."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import OmnigentCoordinator
from .entity import OmnigentEntity

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: OmnigentConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([ConnectedBinarySensor(entry)])


class ConnectedBinarySensor(CoordinatorEntity[OmnigentCoordinator], OmnigentEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: OmnigentConfigEntry) -> None:
        CoordinatorEntity.__init__(self, entry.runtime_data.coordinator)
        OmnigentEntity.__init__(self, entry, "connected")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success
```

`custom_components/omnigent/event.py`:

```python
"""Activity events: request finished, request failed, approval needed."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import OmnigentEntity
from .session_tracker import TurnState
from .text import summarize_for_speech

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: OmnigentConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([OmnigentActivityEvent(entry)])


class OmnigentActivityEvent(OmnigentEntity, EventEntity):
    _attr_event_types = ["turn_finished", "turn_failed", "approval_needed"]

    def __init__(self, entry: OmnigentConfigEntry) -> None:
        super().__init__(entry, "activity")

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.async_add_turn_listener(self._on_turn))
        self.async_on_remove(self._tracker.async_add_approval_listener(self._on_approval))

    @callback
    def _on_turn(self, state: TurnState) -> None:
        self._trigger_event(
            "turn_finished" if state.status == "completed" else "turn_failed",
            {
                "session_id": state.session_id,
                "agent": state.agent_name,
                "status": state.status,
                "summary": summarize_for_speech(state.text),
                "url": self._tracker.session_url(state.session_id),
            },
        )
        self.async_write_ha_state()

    @callback
    def _on_approval(self, approval: dict[str, str]) -> None:
        self._trigger_event(
            "approval_needed",
            {key: approval[key] for key in ("session_id", "title", "message", "url")},
        )
        self.async_write_ha_state()
```

- [ ] **Step 5: Wire the coordinator and platforms into `__init__.py`**

1. Replace `PLATFORMS: list[Platform] = [Platform.CONVERSATION]` with:

```python
PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CONVERSATION,
    Platform.EVENT,
    Platform.SENSOR,
]
```

2. Add `from .coordinator import OmnigentCoordinator` to the imports.
3. Add a field to `OmnigentRuntime`, below `tracker: SessionTracker`:

```python
    coordinator: OmnigentCoordinator
```

4. Replace the `entry.runtime_data = OmnigentRuntime(...)` statement with:

```python
    coordinator = OmnigentCoordinator(hass, entry, client, tracker)
    entry.runtime_data = OmnigentRuntime(
        client=client,
        tokens=tokens,
        reload_key=_reload_key(entry),
        tracker=tracker,
        coordinator=coordinator,
    )
    await coordinator.async_config_entry_first_refresh()
```

The runtime data has to exist before the first refresh: `sync_approvals` fires approval listeners, and the event entity reads `runtime_data` when it is added afterwards.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests -q`
Expected: all pass.

- [ ] **Step 7: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`

```bash
git add custom_components/omnigent tests/test_entities.py
```

```bash
git commit -m "feat: add approval polling and status entities

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 14: Background announcements and diagnostics

**Files:**
- Create: `custom_components/omnigent/announcer.py`, `custom_components/omnigent/diagnostics.py`
- Modify: `custom_components/omnigent/__init__.py`
- Test: `tests/test_announcer.py`, `tests/test_diagnostics.py`

**Interfaces:**
- Consumes: the tracker's turn and approval listeners and `session_url` (Task 9), and `summarize_for_speech` and `failure_reply` (Task 9).
- Produces:
  - `Announcer(hass, entry, tracker).async_start() -> CALLBACK_TYPE`.
    - It announces only background turns whose origin is `voice` or `tool`. It uses `assist_satellite.announce` on the turn's satellite when that entity exists; otherwise it uses `notify.<OPT_NOTIFY>`.
    - Approvals always go to the notify service, if one is configured.
  - `async_get_config_entry_diagnostics(hass, entry)`, which redacts `token`, `refresh_token` and `user_id`.

- [ ] **Step 1: Write the failing tests**

`tests/test_announcer.py`:

```python
"""Background announcement tests."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.omnigent.const import OPT_NOTIFY

from .fake_omnigent import FakeOmnigent, Reply


@pytest.fixture
def entry_options(entry_options: dict[str, Any]) -> dict[str, Any]:
    return {**copy.deepcopy(entry_options), OPT_NOTIFY: "phone"}


async def _background_turn(
    entry: MockConfigEntry, omnigent: FakeOmnigent, *, origin: str, satellite_id: str | None
) -> None:
    tracker = entry.runtime_data.tracker
    sid = await tracker.start_session("agent-claude")
    omnigent.queue_reply(sid, Reply(deltas=["pong"], delay=0.1))
    handle = await tracker.start_turn(sid, "ping", origin=origin, satellite_id=satellite_id)
    assert not await handle.wait(0)
    assert await handle.wait(5)


async def test_voice_turn_announces_on_its_satellite(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    hass.states.async_set("assist_satellite.kitchen", "idle")
    announce = async_mock_service(hass, "assist_satellite", "announce")
    notify = async_mock_service(hass, "notify", "phone")
    await _background_turn(loaded_entry, omnigent, origin="voice", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [call.data["message"] for call in announce] == ["Claude: pong"]
    assert notify == []


async def test_without_a_satellite_it_notifies_with_the_link(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    notify = async_mock_service(hass, "notify", "phone")
    await _background_turn(loaded_entry, omnigent, origin="tool", satellite_id=None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(notify) == 1
    assert notify[0].data["message"].startswith("Claude: pong\n")
    assert f"{omnigent.url}/c/" in notify[0].data["message"]


async def test_action_turns_are_not_announced(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    notify = async_mock_service(hass, "notify", "phone")
    await _background_turn(loaded_entry, omnigent, origin="action", satellite_id=None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert notify == []


async def test_approval_is_notified(
    hass: HomeAssistant, omnigent: FakeOmnigent, loaded_entry: MockConfigEntry
) -> None:
    notify = async_mock_service(hass, "notify", "phone")
    loaded_entry.runtime_data.tracker.note_approval("sess-x", title="Deploys", message="Ship it?")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert notify[0].data["message"].startswith("Deploys needs your approval: Ship it?")
```

`tests/test_diagnostics.py`:

```python
"""Diagnostics must not leak credentials."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.omnigent.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redacts_credentials(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await async_get_config_entry_diagnostics(hass, loaded_entry)
    dumped = json.dumps(result, default=str)
    assert loaded_entry.data["token"] not in dumped
    assert loaded_entry.data["refresh_token"] not in dumped
    assert result["entry"]["data"]["token"] == "**REDACTED**"
    assert result["tracker"]["active_turns"] == []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_announcer.py tests/test_diagnostics.py -q`
Expected: FAIL. No announcements are made, and there is no diagnostics module.

- [ ] **Step 3: Write `announcer.py`**

```python
"""Speak or notify results that finished after the asker stopped waiting."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN, OPT_NOTIFY
from .session_tracker import SessionTracker, TurnState
from .text import failure_reply, summarize_for_speech

_LOGGER = logging.getLogger(__name__)
_ANNOUNCED_ORIGINS = frozenset({"voice", "tool"})


class Announcer:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, tracker: SessionTracker) -> None:
        self._hass = hass
        self._entry = entry
        self._tracker = tracker

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        unsubscribers = [
            self._tracker.async_add_turn_listener(self._on_turn),
            self._tracker.async_add_approval_listener(self._on_approval),
        ]

        @callback
        def stop() -> None:
            for unsubscribe in unsubscribers:
                unsubscribe()

        return stop

    @callback
    def _on_turn(self, state: TurnState) -> None:
        if not state.background or state.origin not in _ANNOUNCED_ORIGINS:
            return
        if state.status == "completed":
            message = f"{state.agent_name}: {summarize_for_speech(state.text) or 'Done.'}"
        else:
            message = failure_reply(state.agent_name, state.status, state.error)
        url = self._tracker.session_url(state.session_id)
        self._entry.async_create_background_task(
            self._hass, self._deliver(message, state.satellite_id, url), f"{DOMAIN} announce"
        )

    @callback
    def _on_approval(self, approval: dict[str, str]) -> None:
        message = f"{approval['title']} needs your approval: {approval['message']}"
        self._entry.async_create_background_task(
            self._hass, self._notify(message, approval["url"]), f"{DOMAIN} approval notice"
        )

    async def _deliver(self, message: str, satellite_id: str | None, url: str) -> None:
        if satellite_id and self._hass.states.get(satellite_id) is not None:
            try:
                await self._hass.services.async_call(
                    "assist_satellite",
                    "announce",
                    {"message": message},
                    target={"entity_id": satellite_id},
                    blocking=True,
                )
                return
            except HomeAssistantError as err:
                _LOGGER.warning("Could not announce on %s: %s", satellite_id, err)
        await self._notify(message, url)

    async def _notify(self, message: str, url: str) -> None:
        service = self._entry.options.get(OPT_NOTIFY)
        if not service:
            return
        try:
            await self._hass.services.async_call(
                "notify",
                service,
                {"title": "Omnigent", "message": f"{message}\n{url}", "data": {"url": url, "clickAction": url}},
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not send the Omnigent notification: %s", err)
```

- [ ] **Step 4: Write `diagnostics.py`**

```python
"""Diagnostics with credentials removed."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_REFRESH_TOKEN, CONF_TOKEN

if TYPE_CHECKING:
    from . import OmnigentConfigEntry

TO_REDACT = {CONF_TOKEN, CONF_REFRESH_TOKEN, "user_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: OmnigentConfigEntry
) -> dict[str, Any]:
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "tracker": entry.runtime_data.tracker.snapshot(),
    }
```

Add `"diagnostics"` to `after_dependencies` in `manifest.json`, so it reads `["assist_satellite", "diagnostics", "notify"]`.

- [ ] **Step 5: Start the announcer in `__init__.py`**

Add `from .announcer import Announcer` to the imports. In `async_setup_entry`, directly after `await tracker.async_load()`, add:

```python
    entry.async_on_unload(Announcer(hass, entry, tracker).async_start())
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests -q`
Expected: all pass.

- [ ] **Step 7: Lint and commit**

Run: `.venv/bin/ruff check --fix . && .venv/bin/ruff format .`

```bash
git add custom_components/omnigent tests/test_announcer.py tests/test_diagnostics.py
```

```bash
git commit -m "feat: announce background results and add diagnostics

Co-authored-by: Isaac <no-reply@databricks.com>"
```

---

### Task 15: Contract tests, fixture recorder and README

**Files:**
- Create: `tests/contract/__init__.py` (empty), `tests/contract/openapi.json`
- Create: `tests/contract/fixtures/stream_reply.sse`, `events_post.json`, `items_desc.json`, `cli_poll_ok.json` and `oauth_token_ok.json`
- Create: `tests/contract/test_openapi_contract.py`, `tests/contract/test_recorded_fixtures.py`
- Create: `scripts/refresh_fixtures.py`
- Create: `README.md`

**Interfaces:**
- Consumes: `iter_sse_events` and `message_text` (Task 3), and `start_login`, `poll_login` and `revoke` (Task 2).
- Produces: contract checks that fail CI when Omnigent renames a field the integration reads.

- [ ] **Step 1: Pin Omnigent's OpenAPI document**

From an Omnigent checkout that is up to date with upstream `main`:

```bash
git -C ~/Projects/btli/omnigent fetch origin main
git -C ~/Projects/btli/omnigent show origin/main:openapi.json > tests/contract/openapi.json
touch tests/contract/__init__.py
```

- [ ] **Step 2: Write the OpenAPI contract test**

`tests/contract/test_openapi_contract.py`:

```python
"""Fields and routes the integration reads must exist in Omnigent's OpenAPI document."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SPEC = json.loads((Path(__file__).parent / "openapi.json").read_text())
SCHEMAS = SPEC["components"]["schemas"]

FIELDS_READ = {
    "ServerInfoResponse": {"server_version", "session_message_max_chars"},
    "SessionCreateRequest": {
        "agent_id", "host_id", "host_type", "workspace", "project_id", "permission_mode", "title", "labels",
    },
    "SessionResponse": {
        "id", "status", "title", "agent_id", "agent_name", "project_id", "runner_online", "pending_elicitations",
    },
    "SessionList": {"data", "has_more"},
    "SessionListItem": {"id", "status", "title", "project_id", "agent_name", "runner_online", "pending_elicitations_count"},
    "SessionItemList": {"data"},
    "AgentList": {"data", "has_more", "last_id"},
    "AgentObject": {"id", "name", "description"},
    "ProjectList": {"data"},
    "ProjectObject": {"id", "name"},
    "CreateProjectRequest": {"name"},
}

ROUTES = [
    ("/v1/info", "get"),
    ("/v1/me", "get"),
    ("/v1/agents", "get"),
    ("/v1/hosts", "get"),
    ("/v1/projects", "get"),
    ("/v1/projects", "post"),
    ("/v1/sessions", "get"),
    ("/v1/sessions", "post"),
    ("/v1/sessions/{session_id}", "get"),
    ("/v1/sessions/{session_id}/items", "get"),
    ("/v1/sessions/{session_id}/stream", "get"),
]


@pytest.mark.parametrize(("schema", "fields"), sorted(FIELDS_READ.items()))
def test_schema_has_fields(schema: str, fields: set[str]) -> None:
    assert fields <= set(SCHEMAS[schema]["properties"]), schema


@pytest.mark.parametrize(("path", "method"), ROUTES)
def test_route_exists(path: str, method: str) -> None:
    assert method in SPEC["paths"][path]


def test_session_list_filters_by_project() -> None:
    params = {p["name"] for p in SPEC["paths"]["/v1/sessions"]["get"]["parameters"]}
    assert {"project", "limit", "order", "sort_by"} <= params
```

- [ ] **Step 3: Write the hand-made fixtures**

Omnigent's OpenAPI document doesn't describe the events route, the sign-in routes or the SSE payloads. These fixtures pin those shapes. They match Omnigent's schemas today (`SessionStatusEvent`, `OutputTextDeltaEvent`, `CompletedEvent`, `SessionEventInput`). Step 6's script re-records them from a real server.

`tests/contract/fixtures/stream_reply.sse` (the blank lines are part of the format):

```
event: session.status
data: {"type": "session.status", "conversation_id": "sess-1", "status": "running", "sequence_number": null}

event: response.created
data: {"type": "response.created", "response": {"id": "resp-1", "object": "response", "status": "in_progress", "model": "agent", "created_at": 1, "output": []}}

event: response.output_text.delta
data: {"type": "response.output_text.delta", "delta": "po", "sequence_number": 3}

event: response.output_text.delta
data: {"type": "response.output_text.delta", "delta": "ng", "sequence_number": 4}

event: response.completed
data: {"type": "response.completed", "response": {"id": "resp-1", "object": "response", "status": "completed", "model": "agent", "created_at": 1, "output": [{"id": "item-2", "type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "pong"}]}]}}

event: session.status
data: {"type": "session.status", "conversation_id": "sess-1", "status": "idle", "sequence_number": null}

data: [DONE]

```

`tests/contract/fixtures/events_post.json`:

```json
{"queued": true, "item_id": "item-1"}
```

`tests/contract/fixtures/items_desc.json`:

```json
{
  "object": "list",
  "data": [
    {"id": "item-2", "type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "pong"}]},
    {"id": "item-1", "type": "message", "role": "user", "status": "completed", "content": [{"type": "input_text", "text": "Reply with exactly: pong"}]}
  ],
  "has_more": false
}
```

`tests/contract/fixtures/cli_poll_ok.json`:

```json
{"token": "token-redacted", "user_id": "user-1", "expires_in": 28800, "refresh_token": "refresh-redacted", "refresh_expires_at": 1900000000}
```

`tests/contract/fixtures/oauth_token_ok.json`:

```json
{"access_token": "token-redacted", "token_type": "Bearer", "expires_in": 3600}
```

- [ ] **Step 4: Write the fixture test**

`tests/contract/test_recorded_fixtures.py`:

```python
"""Recorded server payloads must parse into what the integration expects."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

from custom_components.omnigent.omnigent_api import (
    StatusChanged,
    TextDelta,
    TurnFinished,
    iter_sse_events,
    message_text,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), 37):
        yield data[start : start + 37]


async def test_recorded_stream() -> None:
    raw = (FIXTURES / "stream_reply.sse").read_bytes()
    events = [event async for event in iter_sse_events(_chunks(raw))]
    deltas = "".join(e.text for e in events if isinstance(e, TextDelta))
    finished = [e for e in events if isinstance(e, TurnFinished)]
    statuses = [e.status for e in events if isinstance(e, StatusChanged)]
    assert deltas == "pong"
    assert finished == [TurnFinished(status="completed", text="pong")]
    assert statuses[-1] == "idle"


def test_recorded_items_and_auth_payloads() -> None:
    items = _json("items_desc.json")["data"]
    assistant = next(i for i in items if i["type"] == "message" and i["role"] == "assistant")
    assert message_text(assistant) == "pong"
    assert isinstance(_json("events_post.json")["item_id"], str)
    assert {"token", "user_id", "expires_in"} <= set(_json("cli_poll_ok.json"))
    assert {"access_token", "expires_in"} <= set(_json("oauth_token_ok.json"))
```

Run: `.venv/bin/pytest tests/contract -q`
Expected: all pass.

- [ ] **Step 5: Write the fixture recorder**

`scripts/refresh_fixtures.py`:

```python
"""Re-record tests/contract/fixtures from a real Omnigent server.

Usage:  .venv/bin/python -I scripts/refresh_fixtures.py SERVER_URL AGENT_ID HOST_ID
You approve a sign-in in your browser. The script creates one throwaway session in a
"ha-omnigent fixtures" project, asks it to reply "pong", records the payloads with
identifiers and the server address replaced by generic placeholders, then deletes the
session and revokes the sign-in.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.omnigent.omnigent_api import (  # noqa: E402
    OmnigentClient,
    TokenSource,
    normalize_server_url,
    poll_login,
    revoke,
    start_login,
)

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "contract" / "fixtures"
PROMPT = "Reply with exactly: pong"


class Scrubber:
    """Replace every real identifier with a stable generic placeholder."""

    def __init__(self, server_url: str) -> None:
        self._server_url = server_url
        self._seen: dict[str, str] = {}

    def add(self, value: str | None, prefix: str) -> None:
        if value and value not in self._seen:
            count = sum(1 for v in self._seen.values() if v.startswith(prefix)) + 1
            self._seen[value] = f"{prefix}-{count}"

    def __call__(self, text: str) -> str:
        text = text.replace(self._server_url, "https://omnigent.example.com")
        for real, fake in sorted(self._seen.items(), key=lambda kv: -len(kv[0])):
            text = text.replace(real, fake)
        return re.sub(r'"(token|access_token|refresh_token)":\s*"[^"]+"', r'"\1": "token-redacted"', text)


async def main(server_url: str, agent_id: str, host_id: str) -> None:
    server_url = normalize_server_url(server_url)
    scrub = Scrubber(server_url)
    async with aiohttp.ClientSession() as http:
        ticket = await start_login(http, server_url)
        print(f"Open {ticket.login_url} and confirm the code {ticket.user_code}")
        credentials = None
        while credentials is None:
            await asyncio.sleep(2)
            credentials = await poll_login(http, server_url, ticket)
        scrub.add(credentials.user_id, "user")
        poll_shape = {
            "token": "token-redacted",
            "user_id": credentials.user_id,
            "expires_in": 28800,
            "refresh_token": "refresh-redacted",
            "refresh_expires_at": credentials.refresh_expires_at,
        }
        (FIXTURES / "cli_poll_ok.json").write_text(scrub(json.dumps(poll_shape)) + "\n")

        tokens = TokenSource(http, server_url, credentials)
        client = OmnigentClient(http, server_url, tokens)
        refreshed = await tokens.force_refresh(credentials.token)
        token_shape = {"access_token": refreshed, "token_type": "Bearer", "expires_in": 3600}
        (FIXTURES / "oauth_token_ok.json").write_text(scrub(json.dumps(token_shape)) + "\n")

        project = await client.ensure_project("ha-omnigent fixtures")
        session_id = await client.create_session(
            agent_id=agent_id, host_id=host_id, workspace=None, project_id=project.id,
            permission_mode=None, title="ha-omnigent fixtures", labels={},
        )
        scrub.add(session_id, "sess")
        try:
            raw = await _record_reply(http, server_url, await tokens.get_token(), client, session_id, scrub)
            (FIXTURES / "stream_reply.sse").write_text(scrub(raw))
            items = await client._request_object(
                "GET", f"/v1/sessions/{session_id}/items", params={"order": "desc", "limit": "2"}
            )
            for item in items.get("data", []):
                scrub.add(item.get("id"), "item")
            (FIXTURES / "items_desc.json").write_text(scrub(json.dumps(items, indent=2)) + "\n")
        finally:
            await client._request("DELETE", f"/v1/sessions/{session_id}")
            if credentials.refresh_token:
                await revoke(http, server_url, credentials.refresh_token)
    print(f"Fixtures written to {FIXTURES}. Review the diff before committing.")


async def _record_reply(
    http: aiohttp.ClientSession,
    server_url: str,
    token: str,
    client: OmnigentClient,
    session_id: str,
    scrub: Scrubber,
) -> str:
    frames: list[str] = []
    async with http.get(
        f"{server_url}/v1/sessions/{session_id}/stream",
        headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
        timeout=aiohttp.ClientTimeout(total=180),
    ) as resp:
        item_id = await client.send_message(session_id, PROMPT)
        scrub.add(item_id, "item")
        (FIXTURES / "events_post.json").write_text(scrub(json.dumps({"queued": True, "item_id": item_id})) + "\n")
        buffer = ""
        async for chunk in resp.content.iter_any():
            buffer += chunk.decode()
            while "\n\n" in buffer:
                frame, buffer = buffer.split("\n\n", 1)
                frames.append(frame)
                for match in re.finditer(r'"id":\s*"((?:resp|item|msg|fc)[^"]*)"', frame):
                    scrub.add(match.group(1), "resp" if match.group(1).startswith("resp") else "item")
                if re.search(r'"status":\s*"idle"', frame) and any("response.completed" in f for f in frames):
                    return "\n\n".join(frames) + "\n\ndata: [DONE]\n\n"
    return "\n\n".join(frames) + "\n\n"


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    asyncio.run(main(*sys.argv[1:]))
```

- [ ] **Step 6: Write the README**

`README.md`:

````markdown
# Omnigent for Home Assistant

Use [Omnigent](https://github.com/omnigent-ai/omnigent) agents from Home Assistant: talk to
them through Assist, call them from automations, and see on a dashboard what's running and
what needs your approval.

## Install

1. In HACS, open **Integrations → ⋮ → Custom repositories**, add
   `https://github.com/btli/ha-omnigent` as an **Integration**, and install **Omnigent**.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → Omnigent.** Enter your server
   address, open the link shown, sign in, and confirm the code.

Home Assistant signs in **as you**, through the same browser sign-in `omnigent login` uses.
Only servers that use single sign-on (OIDC) are supported. The sign-in lasts as long as
your server allows (30 days by default); Home Assistant warns you two weeks before it ends
and then asks you to sign in again.

## Choose what Home Assistant may use

Open the integration's **Configure** dialog:

- **Agents Home Assistant may start**: for each agent, pick the host, an optional workspace
  folder and a permission mode. Modes that skip approvals are never offered.
- **Projects whose sessions Home Assistant may message**: existing sessions outside these
  projects are off limits.
- **Project for sessions Home Assistant starts**: created if it doesn't exist.
- **Seconds to wait before a holding reply**, **Minutes to follow a background request** and
  an optional **notify service** for results and approvals.

## Talk to an agent

Add a **conversation agent** (the **+** button on the integration) and choose it as the
conversation agent of an Assist pipeline. Short requests are answered in the same turn.
Longer ones get "Started on that…", and the result is announced on the satellite that
asked, or sent to your notify service.

To let another Assist agent (for example your OpenAI or Anthropic agent) hand work to
Omnigent, select the **Omnigent** API in that agent's options.

## Automations

```yaml
action: omnigent.send_message
data:
  agent: Claude
  message: Summarize last night's failed backups
  wait: 120
response_variable: result
```

Actions: `omnigent.start_session`, `omnigent.send_message` and `omnigent.get_status`.
Events: `omnigent_turn_finished`, `omnigent_turn_failed` and `omnigent_approval_needed`,
also available as the **Activity** event entity.

## Entities

**Active requests** and **Pending approvals** sensors, a **Connected** binary sensor, and
the **Activity** event entity.

## Limits

- Approvals happen only in Omnigent. Notifications link to the session.
- The integration never lets Omnigent control your home; agents receive only the text you send.
- Messages sent to a session that is already mid-reply wait for that reply to finish.
- Sign-in requests are held in server memory, so a server running several replicas
  behind a load balancer may lose them. Single-replica servers are fine.
````

- [ ] **Step 7: Run everything and commit**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy`
Expected: all tests pass and every check is clean.

```bash
git add tests/contract scripts README.md
```

```bash
git commit -m "test: add Omnigent API contract tests, fixture recorder and README

Co-authored-by: Isaac <no-reply@databricks.com>"
```

- [ ] **Step 8: Manual acceptance on a real Home Assistant (human)**

These checks need a person, a real HA 2026.8+ instance and a real Omnigent server.

1. **Re-record fixtures.** Run `.venv/bin/python -I scripts/refresh_fixtures.py <server URL> <agent id> <host id>` and approve the sign-in. Review `git diff tests/contract/fixtures`: it must contain no real hostnames, IDs or tokens. Then run `.venv/bin/pytest tests/contract -q`.
2. **Install.** Push the repo to GitHub as `btli/ha-omnigent`, add it to HACS as a custom repository, install it and restart HA.
3. **Sign in.** Add the integration, open the link shown, sign in and confirm the code. The entry appears with the Connected sensor on.
4. **Allow an agent.** In **Configure**, allow one agent with a host and a non-skipping permission mode. Confirm a "Home Assistant" project now exists in Omnigent.
5. **Quick voice request.** Add a conversation agent, select it in an Assist pipeline and say a short request ("ask it what day it is"). The answer is spoken in the same turn.
6. **Long voice request.** Say a request that takes more than 8 s. You hear "Started on that with …". When it finishes, the satellite announces the result. If you used a chat window, the notify service gets the result with a link.
7. **Approval.** Trigger an approval in that session (ask the agent to run a command its permission mode asks about). The Pending approvals sensor goes to 1, a notification links to the session, and approving in Omnigent brings the sensor back to 0 within a minute.
8. **Refusal.** In **Configure**, remove the agent from the allowlist and say a request to the same conversation agent. You hear that it isn't allowed.
9. **Other Assist agents.** Open the options of the conversation agent your house already uses (for example the core `litellm`, OpenAI or Anthropic integration). Confirm **Omnigent** appears as a selectable API. Select it and ask that agent to "have Claude check the backups". It should call `ask_omnigent`.
