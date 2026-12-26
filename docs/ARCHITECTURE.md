# Architecture

How Omnigent for Home Assistant is structured and why.

## Overview

The integration signs in to an Omnigent server as the user and uses the server's
HTTP and server-sent events (SSE) API. Everything Home Assistant does with that
authority passes through one policy gate. Requests that outlast a voice turn keep
running in the background, and their results are announced or sent as notifications
when they finish.

## Components

| Module | Responsibility |
|---|---|
| `omnigent_api/` | HTTP and SSE client: sign-in (CLI ticket with PKCE), token refresh, REST calls, stream parsing. No Home Assistant imports. |
| `config_flow.py`, `options_flow.py` | Sign-in with a progress step, reauthentication, and options for agents, projects and timings. |
| `policy.py` | The only place that decides which agents, launch settings, permission modes and sessions are reachable. |
| `session_tracker.py` | Starts sessions, sends messages, follows session streams, persists tracked requests, and reconciles after reconnects and restarts. The only code that opens streams. |
| `conversation.py` | One conversation entity per subentry; maps Home Assistant conversations to Omnigent sessions. |
| `llm_api.py` | The **Omnigent** LLM API that other Assist agents can select. |
| `services.py` | The `start_session`, `send_message` and `get_status` actions. |
| `coordinator.py` | Polls reachable projects for sessions waiting on an approval. |
| `announcer.py` | Announces or notifies background results and approvals. |
| `sensor.py`, `binary_sensor.py`, `event.py` | Status entities. |

## Data Flow

1. A request arrives from Assist, an LLM tool, or an action.
2. `policy.py` checks the agent or session against the configured allowlist.
3. `session_tracker.py` opens the session stream, then posts the message.
4. The caller waits up to the voice wait. If the reply finishes in time, it is
   returned. Otherwise the caller gets a holding reply and the tracker keeps
   following the request.
5. When the request ends, the tracker fires `omnigent_turn_finished` or
   `omnigent_turn_failed`, and `announcer.py` delivers the result.

## Key Design Decisions

- **A thin built-in client instead of the Omnigent SDK.** The integration needs a
  small slice of the API, and a vendored client avoids dependency conflicts with
  Home Assistant's pinned packages.
- **Sign in as the user.** The integration has the user's full authority, which is
  why every action passes through `policy.py` and approvals stay in Omnigent.
- **Text only.** Agents receive only the text Home Assistant sends; the integration
  never gives Omnigent control of the home.

See the [design spec](claude/specs/2026-12-08-ha-omnigent-design.md) for the full
rationale.
