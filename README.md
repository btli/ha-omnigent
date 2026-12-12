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
also available as the **Activity** event entity. Entity ids are derived from the integration entry's name, for example
`sensor.omnigent_<host>_active_requests`.

## Entities

**Active requests** and **Pending approvals** sensors, a **Connected** binary sensor, and
the **Activity** event entity.

## Limits

- Approvals happen only in Omnigent. Notifications link to the session.
- The integration never lets Omnigent control your home; agents receive only the text you send.
- Messages sent to a session that is already mid-reply wait for that reply to finish.
- Sign-in requests are held in server memory, so a server running several replicas
  behind a load balancer may lose them. Single-replica servers are fine.
