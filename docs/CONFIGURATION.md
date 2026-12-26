# Configuration

Full configuration reference for Omnigent for Home Assistant.

## Adding the Integration

1. Go to **Settings → Devices & Services → + Add Integration → Omnigent**.
2. Enter the server address, for example `https://omnigent.example.com`.
3. Open the sign-in link shown, sign in, and confirm the code.

Home Assistant signs in as you. One entry is created per server and account.

## Configuration Options

Open **Configure** on the integration.

| Option | Description | Default | Range |
|---|---|---|---|
| Agents Home Assistant may start | Agents Home Assistant may start sessions with. Each gets launch settings (below). | none | |
| Projects whose sessions Home Assistant may message | Existing sessions in these projects are reachable. Sessions elsewhere are not. | none | |
| Project for sessions Home Assistant starts | Sessions Home Assistant starts are filed here. Created if missing. | `Home Assistant` | |
| Seconds to wait before a holding reply | How long a voice or chat turn waits before replying "Started on that…". | 8 | 3–20 |
| Minutes to follow a background request | How long Home Assistant keeps following a request after the holding reply. | 30 | 5–240 |
| Notify service for results and approvals | A `notify` service, for example `mobile_app_my_phone`. | none | |

**Launch settings** are set for each allowed agent:

| Setting | Description |
|---|---|
| Host | The Omnigent host, or **Managed sandbox**. |
| Workspace folder | Optional working directory on the host. |
| Permission mode | Modes that skip approvals are never offered. |

## Conversation Agents

Add one with the **+** button on the integration.

| Setting | Description | Default |
|---|---|---|
| Name | Name shown in Assist. | `Omnigent` |
| Omnigent agent | One of the allowed agents. | |
| Start a new session after this many idle minutes | A conversation idle for longer starts a fresh session. | 60 |
| Only these users | Restricts chat use to these users. Voice requests carry no user. | everyone |

Then choose the agent as the conversation agent of an Assist pipeline.

## Reconfiguration

- Change options any time from **Configure**. The integration reloads on save.
- Change a conversation agent from its **⋮** menu → **Reconfigure**.
- Two weeks before the sign-in ends, a repair issue warns you. When it ends, Home
  Assistant asks you to sign in again with the same account.

## Advanced Options

- **Using Omnigent from another Assist agent:** in that agent's options, select the
  **Omnigent** LLM API. It adds tools to list targets, ask an agent and check status.
- **Approvals** always happen in Omnigent. Notifications and the
  `omnigent_approval_needed` event include a link to the session.
