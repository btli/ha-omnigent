# Troubleshooting

Common problems with Omnigent for Home Assistant and how to resolve them.

## Common Issues

### "This server doesn't use single sign-on (OIDC)."

The integration signs in only to servers using OIDC. Accounts mode and header
(proxy) mode are not supported.

### The sign-in code never confirms

Sign-in tickets are held in server memory. A server running several replicas behind
a load balancer can route the confirmation to a different replica. Single-replica
servers are not affected.

### "The agent … isn't allowed for Home Assistant."

Add the agent under **Configure** and save its launch settings. Removing an agent
from the list also stops Home Assistant from using it in existing conversations.

### "That agent's computer is offline right now."

The session's host isn't connected to the server. Start the host, or choose another
host in the agent's launch settings.

### Results of long requests never arrive

Results are announced on the satellite that asked. Without a satellite, they go to
the notify service in **Configure**. Set one so results always have somewhere to go.

### "Omnigent needs you to sign in again in Home Assistant."

The sign-in has expired or was revoked. Reconfigure the integration when Home
Assistant prompts you, and sign in with the same account.

## Enabling Debug Logging

```yaml
logger:
  logs:
    custom_components.omnigent: debug
```

Then download diagnostics from the integration's **⋮** menu. Diagnostics never include
tokens.

## Getting Help

If you are still stuck, open an issue at
<https://github.com/btli/ha-omnigent/issues> with logs and reproduction steps.
