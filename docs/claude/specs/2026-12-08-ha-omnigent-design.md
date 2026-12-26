# ha-omnigent — Home Assistant integration for Omnigent

Status: approved design, 2026-12-08. Next step: implementation plan.

## Goal

Let Home Assistant use Omnigent agents. Saying "ask my Omnigent agent to …" to
Assist starts real work in an Omnigent session, and the result comes back by
voice or notification. The integration is a HACS custom integration (domain
`omnigent`) in its own repository, `btli/ha-omnigent`. It talks to the Omnigent
server's programmatic HTTP + SSE API. It uses no MCP and needs no Omnigent
server changes.

### Success criteria

- Setup is a normal HA config flow: enter the server URL, sign in in a browser,
  confirm a code.
- A short request answers inline in the same Assist turn. A long request gets a
  holding reply, then a spoken announcement or notification when it finishes.
- Automations can start agent work and receive the reply as an action response
  or an event.
- Dashboards show active turns and pending approvals. Approvals are only ever
  given in Omnigent.
- Nothing outside the configured allowlist is reachable from HA.

## Decisions

| Topic | Decision |
|---|---|
| Capabilities | Conversation agent, LLM API tools for other Assist agents, actions, and status entities. All four ship, in phases. |
| Identity | The integration signs in **as the user** through the server's OIDC CLI-ticket login. It uses no machine identity. |
| Reach | Allowlisted agents (start sessions), plus existing sessions inside selected projects (send messages). |
| Approvals | HA notifies and deep-links to the session. Approval happens only in Omnigent; HA never resolves approvals. |
| Client | A thin client inside this repo (`omnigent_api/`). The official SDK is not a dependency (see below). |
| Repo | `btli/ha-omnigent`, HACS custom repository, layout like the author's other HA integrations. |

### Why not depend on `omnigent-client`

The plan was to use the official Python SDK. We checked it on 2026-12-08 by
resolving `homeassistant==2026.8.3` and `omnigent-client==0.24.0` (the latest
published) under HA's `package_constraints.txt`. The check used Python 3.14.2
on x86_64 and aarch64 musl, the environment HA OS installs custom-integration
requirements into.

- **Unsatisfiable.** `omnigent-client` pins `omnigent==<same version>`. That
  version requires `websockets<15` and `openai<2.45`, but HA requires
  `websockets>=15.0.1` and `openai==2.45.0`. Omnigent's `main` has the same
  pins.
- **Heavy even with those two overridden.** It adds 71 packages to HA's
  environment, among them FastAPI, uvicorn, SQLAlchemy/alembic,
  `claude-agent-sdk`, `openai-agents`, `mcp`, `tiktoken`, `keyring` and
  `pexpect`.
- **No musl wheels** for `google-re2` (pulled in by `cel-python`, so it would
  need a C++ build) or `claude-agent-sdk` (source distribution only).
- **Lockstep `==` pin.** Every Omnigent release would force a new release of
  this integration.

A slimmed SDK needing only `httpx` and `pydantic` would fit HA's pins
(`httpx==0.28.1`, `pydantic==2.13.4`), but that requires an upstream change.
We chose our own thin client instead. `omnigent_api/` has no HA imports, so it
can be swapped for a slim SDK later without touching the HA-facing code.

## Architecture

```
custom_components/omnigent/
  omnigent_api/           # pure-Python client; never imports homeassistant
    auth.py               # CLI-ticket login (PKCE), token refresh, revoke
    client.py             # REST calls listed under "Server API used"
    sse.py                # session SSE reader and event parsing
    models.py             # dataclasses for the fields we read
    errors.py             # AuthExpired, NotFound, RateLimited, ServerError
  __init__.py             # setup/unload; client on HA's shared aiohttp session
  config_flow.py          # sign-in, reauth, options, conversation subentries
  policy.py               # the single "may HA touch this?" gate
  session_tracker.py      # tracked sessions: streams, turn state, persistence
  coordinator.py          # 60 s poll: approvals and tracked-session status
  conversation.py         # Omnigent as an Assist conversation agent
  llm_api.py              # HA LLM API "Omnigent" for other conversation agents
  services.py, services.yaml   # actions
  sensor.py, binary_sensor.py, event.py
  diagnostics.py          # redacted config and tracker snapshot
tests/
```

Boundaries:

- `omnigent_api` is the only code that does HTTP. It takes an
  `aiohttp.ClientSession` and a `TokenSource`, and is tested without HA.
- `policy.py` is the only place that decides whether HA may reach an agent or a
  session. The conversation agent, LLM tools and actions all call it.
- `session_tracker.py` owns live state and is the only opener of SSE streams.
  Entities, the conversation agent and tools read from it.

## Server API used

These shapes mirror what `omnigent_client` sends on the wire.

| Purpose | Call |
|---|---|
| Server check | `GET /v1/info` (unauthenticated): confirms Omnigent and OIDC mode |
| Login | `POST /auth/cli-login` with `{code_challenge, code_challenge_method: "S256"}`, which returns `{ticket, login_url, user_code, expires_in: 300}` |
| Login poll | `GET /auth/cli-poll?ticket=…` with header `X-Omnigent-Code-Verifier`: 202 pending; 200 `{token, user_id, expires_in, refresh_token?, refresh_expires_at?}`; 410 expired or denied; 403 verifier mismatch |
| Refresh | `POST /oauth/token` with `grant_type=refresh_token`. Login grants do not rotate; the same refresh token comes back. |
| Revoke | `POST /oauth/revoke` |
| Discovery | `GET /v1/agents`, `GET /v1/hosts`, `GET /v1/projects` |
| Start session | `POST /v1/sessions` (agent, host, workspace, project, permission mode) |
| Send turn | `POST /v1/sessions/{id}/events` with `{"type":"message","data":{"role":"user","content":[{"type":"input_text","text":…}]}}`, which returns 202 `{queued, item_id}` |
| Cancel turn | `POST /v1/sessions/{id}/events` with an `interrupt` event |
| Live output | `GET /v1/sessions/{id}/stream` (SSE, no history replay) |
| Catch-up | `GET /v1/sessions/{id}/items` |
| Status | `GET /v1/sessions/{id}`; `GET /v1/sessions?project=…` rows with `pending_elicitations_count` |
| Needs-you feed | `GET /v1/inbox/items` |

Holding a stream open registers HA as a viewer of that session. The tracker
therefore keeps a stream open only while a turn is running.

## Sign-in and token lifecycle

1. **User step.** Enter the server URL, then call `GET /v1/info`. Abort with a
   clear error when the server is not Omnigent or does not use OIDC.
2. **Start login.** Generate a PKCE verifier and challenge, then call
   `POST /auth/cli-login`.
3. **Progress step.** Show "Open {login_url} and confirm the code {user_code}".
   A background task polls `cli-poll` every 2 s for up to `expires_in`. A 410
   or a timeout offers a retry.
4. **Create the entry.** Config entry data holds
   `{server_url, user_id, token, expires_at, refresh_token, refresh_expires_at}`.
   The unique ID is `server_url` plus `user_id`.

`TokenSource` refreshes when the token has less than 5 minutes left, or after a
401. A lock keeps only one refresh in flight. When the refresh is rejected or
the grant has ended (30 days by default), the integration raises
`ConfigEntryAuthFailed`. The reauth flow reruns steps 2–4 for the same entry.
Fourteen days before `refresh_expires_at`, a repair issue warns that sign-in
will expire. Removing the entry calls `/oauth/revoke`.

The token carries the user's full authority. Everything the integration does
is therefore limited by `policy.py`.

## Configuration

**Options flow** (read by `policy.py`):

- **Allowed agents.** A multi-select from `/v1/agents`. Each allowed agent has
  a launch target (a host and workspace from `/v1/hosts`) and a permission
  mode. Modes that skip approval are never offered.
- **Allowed projects.** A multi-select from `/v1/projects`. HA may message existing sessions in
  these projects. It may not start sessions there unless the agent is also
  allowed.
- **Home project.** Name defaults to "Home Assistant"; created with
  `POST /v1/projects` if missing. HA files every session it starts here and may always message them.
- **Voice wait.** How long before a holding reply. Default 8 s, range 3–20 s.
- **Background tracking limit.** Default 30 min, range 5–240 min.
- **Notify target.** Optional `notify.*` service.

**Conversation subentries.** One subentry per Assist-facing agent. Each binds
one allowed agent and a "start a fresh session after N idle minutes" setting
(default 60). It is optionally limited to listed HA users, which applies to
chat only; voice has no user. Each subentry appears as a conversation agent in
Assist pipelines.

## Policy

`policy.py` exposes `check_start(agent_id)` and `check_message(session)`. Both
raise `PolicyDenied`, which callers turn into `ServiceValidationError` or a
spoken refusal.

- `check_start(agent_id)` passes only for allowed agents.
- `check_message(session)` passes when the session is in the home project and
  was created by this config entry, or when it is in an allowed project.
- Nothing else is reachable.

## Long-turn flow

1. `session_tracker.start_turn(session, text)` checks policy, posts the
   message, opens or reuses the session stream and returns a `TurnHandle`.
2. The caller awaits `handle.wait(timeout)`.
   - **Completed:** return the final assistant text.
   - **Timed out:** return a holding reply such as "Started on that with
     {agent}; I'll let you know". The turn keeps running in the tracker.
3. **When a turn ends**, the tracker fires `omnigent_turn_finished` or
   `omnigent_turn_failed` with `{session_id, agent, status, summary, url}`. It
   then calls `assist_satellite.announce` on the satellite that asked, if
   known; otherwise it uses the notify target. Spoken text is trimmed to a
   summary of at most 300 characters. Notifications carry the session link.
4. **When a tracked session asks for approval** (seen in the stream or by the
   coordinator poll), the tracker fires `omnigent_approval_needed` and sends a
   notification with the link.
5. **Persistence and outages:**
   - Tracked turns persist in an HA `Store`.
   - On startup, the tracker catches up from `/items` and reopens streams for
     turns still running.
   - Stream reconnects back off with jitter, capped at 60 s.
   - A turn is dropped from tracking at the background limit, with a
     `turn_failed` event of status `untracked`.

## Features

**Conversation agent** (`conversation.py`):

- Each HA `conversation_id` maps to one Omnigent session. The session is
  created in the home project on first use, and again after the idle limit or
  when the old session is gone.
- Assistant text streams into the chat log as SSE deltas arrive.
- On timeout, the agent gives the holding reply and the turn continues in the
  background.

**LLM API "Omnigent"** (`llm_api.py`), registered with `llm.async_register_api`:

- `list_agents_and_sessions()` returns only what policy allows.
- `ask_omnigent(target, request, wait_seconds ≤ 8)` returns either the answer
  or a handle.
- `get_omnigent_status(handle)` returns status and the latest reply.
- The tool descriptions state that these tools do not control the home.

**Actions** (all `SupportsResponse`, all checked by policy):

- `omnigent.start_session(agent, message?)` returns `{session_id}`.
- `omnigent.send_message(session | agent, message, wait = 0–300 s)` returns
  `{status, reply?, handle}`.
- `omnigent.get_status(handle | session)` returns `{status, reply?, pending_approvals}`.

**Entities** (per config entry):

- `sensor.omnigent_active_turns`
- `sensor.omnigent_pending_approvals`, with an attribute listing
  `{session_id, title, url}`
- `binary_sensor.omnigent_connected`
- `event.omnigent`, with event types `turn_finished`, `turn_failed` and
  `approval_needed`

**Text only.** The integration never calls HA services on Omnigent's behalf,
never sends HA state in prompts, and uploads no files. Omnigent agents gain no
access to HA through it.

## Error handling

| Failure | Behavior |
|---|---|
| 401 after refresh, or refresh rejected | Raise `ConfigEntryAuthFailed`. Spoken: "Omnigent needs you to sign in again in Home Assistant." |
| Unreachable or 5xx | Raise `ConfigEntryNotReady` at setup. Set the binary sensor off. Spoken: "I can't reach Omnigent right now." No retries inside a voice turn. |
| 429 | Honor `Retry-After`. Actions raise `HomeAssistantError` naming the wait. |
| Session 404, or its host offline | The conversation agent starts a fresh session once. Tools and actions report the failure. |
| Turn failed or cancelled | `turn_failed` event and notification. A brief spoken message when inline. |
| Policy denied | `ServiceValidationError` naming the agent or session. Spoken refusal. |

Tokens never appear in logs or diagnostics. Request logging records only the
method, path and status.

## Testing and CI

- **Client unit tests** (`omnigent_api`) against an aiohttp test server:
  - login poll states 202, 200, 410 and 403;
  - refresh with a single in-flight call, and refresh rejection;
  - SSE parsing, reconnect and backoff;
  - error mapping.
- **Contract tests:**
  - The REST fields read by `models.py` are checked against a pinned Omnigent
    `openapi.json`.
  - The `/events` body and SSE payloads are not in `openapi.json`. They are
    checked against recorded fixtures from a real server, re-recorded with
    `scripts/refresh-fixtures`.
- **HA tests** with `pytest-homeassistant-custom-component`:
  - config, progress, reauth, options and subentry flows;
  - the policy allow/deny matrix;
  - the conversation agent's inline and holding-reply paths;
  - the LLM tools and actions;
  - entity state after tracker events;
  - restart and catch-up.
- **CI** (GitHub Actions): pytest, `ruff`, `mypy --strict` on `omnigent_api`,
  `hassfest` and HACS validation. Python 3.14; minimum HA 2026.8.
- **Manual acceptance** on a real HA instance:
  1. Sign in.
  2. Add a subentry.
  3. Ask one quick voice request (answered inline) and one long request
     (holding reply, then an announcement).
  4. Trigger an approval and confirm the notification links to the session.

## Build phases

1. `omnigent_api` (auth, client, SSE), config flow, reauth and options flow.
2. `policy.py`, `session_tracker.py` and the actions.
3. Conversation agent and subentries.
4. LLM API.
5. Entities, coordinator, notifications and announcements.

Each phase ships with its tests and is usable on its own.

## Out of scope

- MCP in either direction, and Omnigent server changes.
- Machine (client-credentials) identity.
- Approving or answering Omnigent approvals from HA.
- Omnigent agents controlling HA.
- File and image attachments.
- Upstream SDK slimming. It is tracked separately, and adopting it later means
  replacing `omnigent_api/`.

## Verify during implementation

- **`/v1/sessions` create body.** Confirm the field names (agent, host,
  workspace, project, permission mode) against the SDK's `create` and
  `create_from_agent_id`.
- **Event types.** Confirm the SSE terminal-event and elicitation event types
  against `omnigent.server.schemas` and record fixtures.
- **LLM API selection.** Confirm that the conversation agent integration in use
  (core `litellm`) lets users select an additional LLM API, as the OpenAI and
  Anthropic integrations do.
- **Satellite.** Confirm that `assist_satellite.announce` is available for the
  satellite entity behind the originating device.
- **Login tickets.** They are held in server memory, so a multi-replica server
  could send a poll to the wrong replica. Single-replica deployments are fine;
  note this in the README.
