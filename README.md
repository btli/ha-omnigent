# Omnigent for Home Assistant

Use Omnigent agents from Home Assistant through Assist, automations and dashboards.

[![GitHub Release][releases-shield]][releases]
[![License][license-shield]](LICENSE)
[![HACS][hacs-shield]][hacs]
[![CI][ci-shield]][ci]
[![Project Maintenance][maintenance-shield]][maintenance]
[![GitHub Sponsors][sponsors-shield]][sponsors]
[![Ko-fi][kofi-shield]][kofi]
[![Built with Omnigent][omnigent-shield]][omnigent]

> **Status: pre-release (0.x).** The integration works end to end but is still
> being hardened. Expect breaking changes to options and stored state before 1.0.

## What It Does

This integration connects Home Assistant to an
[Omnigent](https://github.com/omnigent-ai/omnigent) server. You can talk to Omnigent
agents through Assist, hand them work from automations, and see on a dashboard what
is running and what needs your approval. Home Assistant signs in **as you**, using the
same browser sign-in as `omnigent login`. It can use only the agents and projects you
allow.

## Features

- **Conversation agents.** Add one per Omnigent agent and pick it in an Assist
  pipeline. Short requests are answered in the same turn. Longer ones get a holding
  reply, and the result is announced on the satellite that asked or sent as a
  notification.
- **LLM API.** Other Assist agents (for example OpenAI, Anthropic or LiteLLM) can hand
  work to Omnigent when you select the **Omnigent** API in their options.
- **Actions.** `omnigent.start_session`, `omnigent.send_message` and
  `omnigent.get_status`, with response data for automations.
- **Events.** `omnigent_turn_finished`, `omnigent_turn_failed` and
  `omnigent_approval_needed`, also exposed as the **Activity** event entity.
- **Status entities.** **Active requests** and **Pending approvals** sensors and a
  **Connected** binary sensor.
- **Policy gate.** Only allowlisted agents, launch targets, permission modes and
  projects are reachable. Approvals always happen in Omnigent.

## Prerequisites

- Home Assistant 2026.8.0 or newer.
- An Omnigent server that uses single sign-on (OIDC), reachable from Home Assistant.
- An Omnigent account allowed to run the agents you want to use.

## Installation

See **[INSTALL.md](INSTALL.md)** for the complete guide.

**Quick version (HACS):** add this repository as a custom repository in HACS,
install **Omnigent**, restart Home Assistant, then add the integration from
**Settings → Devices & Services**.

[![Open in HACS][hacs-repo-shield]][hacs-repo]

## Configuration

1. **Sign in.** Add the integration, enter your server address, open the link shown,
   sign in and confirm the code. The sign-in lasts as long as your server allows
   (30 days by default). Home Assistant warns you two weeks before it ends, then asks
   you to sign in again.
2. **Choose what Home Assistant may use.** Open the integration's **Configure** dialog:
   - **Agents Home Assistant may start.** For each agent, set the host, an optional
     workspace folder and a permission mode. Modes that skip approvals are never
     offered.
   - **Projects whose sessions Home Assistant may message.** Existing sessions in
     other projects are off limits.
   - **Project for sessions Home Assistant starts.** Created if it doesn't exist.
   - **Voice wait**, **background tracking limit**, and an optional **notify service**
     for results and approvals.
3. **Add a conversation agent.** Use the **+** button on the integration, then choose
   it as the conversation agent of an Assist pipeline.

See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for every option.

## Supported Equipment

- **Servers:** Omnigent servers using OIDC sign-in. Accounts mode and header
  (proxy) mode are not supported.
- **Entities** (named after the integration entry, for example
  `sensor.omnigent_<host>_active_requests`):

  | Entity | Type | Description |
  |---|---|---|
  | Active requests | Sensor | Requests Home Assistant is following |
  | Pending approvals | Sensor | Reachable sessions waiting on your approval |
  | Connected | Binary sensor | Whether the server is reachable |
  | Activity | Event | Turn finished, turn failed and approval needed |

## Automation Examples

Ask an agent and use its reply:

```yaml
action: omnigent.send_message
data:
  agent: Claude
  message: Summarize last night's failed backups
  wait: 120
response_variable: result
```

Get a phone notification when an agent needs approval:

```yaml
triggers:
  - trigger: event
    event_type: omnigent_approval_needed
actions:
  - action: notify.mobile_app_phone
    data:
      title: "{{ trigger.event.data.title }}"
      message: "{{ trigger.event.data.message }}"
      data:
        url: "{{ trigger.event.data.url }}"
```

## Troubleshooting

- **"This server doesn't use single sign-on (OIDC)."** Only OIDC servers are
  supported.
- **Sign-in link expires or the code never confirms.** Sign-in tickets are held in
  server memory, so a server running several replicas behind a load balancer may lose
  them. Single-replica servers are fine.
- **"The agent … isn't allowed for Home Assistant."** Add the agent under
  **Configure**, then save its launch settings.

Enable debug logging and see [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) for
more:

```yaml
logger:
  logs:
    custom_components.omnigent: debug
```

## Development

The integration talks to the Omnigent server's HTTP and SSE API through a small
built-in client in
[`custom_components/omnigent/omnigent_api`](custom_components/omnigent/omnigent_api).
It does not depend on Home Assistant. See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
to set up a development environment and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
for how the pieces fit.

## Support

- **Issues:** <https://github.com/btli/ha-omnigent/issues>
- **Discussions / questions:** open an issue with the `question` label.

## Support Development

If this project is useful to you, please consider supporting its development:

- [GitHub Sponsors][sponsors]
- [Ko-fi][kofi]

## License

This project is licensed under the **MIT** License. See [LICENSE](LICENSE) for
details.

## Credits

Built and maintained by [JoyfulHouse](https://github.com/joyfulhouse) for
[Omnigent](https://github.com/omnigent-ai/omnigent).

---

<p align="center">
  <a href="https://github.com/omnigent-ai/omnigent"><img src="https://raw.githubusercontent.com/joyfulhouse/.github/main/assets/badges/built-with-omnigent.svg" alt="Built with Omnigent"></a>
  <br>
  <sub>Built with <a href="https://github.com/omnigent-ai/omnigent">Omnigent</a> — the open-source AI agent framework and meta-harness.</sub>
</p>

<!-- Badge links -->
[releases-shield]: https://img.shields.io/github/release/btli/ha-omnigent.svg?style=for-the-badge
[releases]: https://github.com/btli/ha-omnigent/releases
[license-shield]: https://img.shields.io/github/license/btli/ha-omnigent.svg?style=for-the-badge
[hacs-shield]: https://img.shields.io/badge/HACS-Custom-41BDF5.svg?style=for-the-badge
[hacs]: https://github.com/hacs/integration
[hacs-repo-shield]: https://my.home-assistant.io/badges/hacs_repository.svg
[hacs-repo]: https://my.home-assistant.io/redirect/hacs_repository/?owner=btli&repository=ha-omnigent&category=integration
[ci-shield]: https://img.shields.io/github/actions/workflow/status/btli/ha-omnigent/ci.yml?style=for-the-badge&label=CI
[ci]: https://github.com/btli/ha-omnigent/actions
[maintenance-shield]: https://img.shields.io/badge/maintainer-%40btli-blue.svg?style=for-the-badge
[maintenance]: https://github.com/btli
[sponsors-shield]: https://img.shields.io/badge/sponsor-GitHub-EA4AAA.svg?style=for-the-badge&logo=githubsponsors&logoColor=white
[sponsors]: https://github.com/sponsors/btli
[kofi-shield]: https://img.shields.io/badge/Ko--fi-donate-FF5E5B.svg?style=for-the-badge&logo=ko-fi&logoColor=white
[kofi]: https://ko-fi.com/bryanli
[omnigent-shield]: https://raw.githubusercontent.com/joyfulhouse/.github/main/assets/badges/built-with-omnigent.svg
[omnigent]: https://github.com/omnigent-ai/omnigent
