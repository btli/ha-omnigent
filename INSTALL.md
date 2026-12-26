# Installing Omnigent for Home Assistant

## Prerequisites

- Home Assistant 2026.8.0 or newer.
- An Omnigent server that uses single sign-on (OIDC), reachable from Home Assistant.
- [HACS](https://hacs.xyz) installed (recommended), or filesystem access to your
  Home Assistant `config` directory (for manual installation).

## Method 1 — HACS (recommended)

1. Open **HACS** in Home Assistant.
2. Click the **⋮** menu → **Custom repositories**.
3. Add `https://github.com/btli/ha-omnigent` with category **Integration**.
4. Search for **Omnigent** and click **Download**.
5. **Restart Home Assistant.**

Or use this one-click link:

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=btli&repository=ha-omnigent&category=integration)

## Method 2 — Manual installation

1. Download the latest release from the
   [releases page](https://github.com/btli/ha-omnigent/releases).
2. Copy the `custom_components/omnigent` folder into your Home Assistant
   `config/custom_components/` directory. The result should be
   `config/custom_components/omnigent/`.
3. **Restart Home Assistant.**

## Adding the Integration

1. Go to **Settings → Devices & Services**.
2. Click **+ Add Integration**.
3. Search for **Omnigent** and select it.
4. Enter your Omnigent server address.
5. Open the sign-in link shown, sign in, and confirm that the code matches. Home
   Assistant finishes setup on its own once you approve.
6. Open **Configure** on the integration to choose the agents and projects Home
   Assistant may use, then add a conversation agent with the **+** button.

## Verifying

After setup, the **Connected** binary sensor is on, and the integration's entities
appear under **Settings → Devices & Services → Omnigent**.

## Updating

- **HACS:** update from the HACS dashboard when a new version is available, then
  restart Home Assistant.
- **Manual:** replace the `custom_components/omnigent` folder with the new release and
  restart.

## Troubleshooting

If the integration does not appear or fails to set up, see the **Troubleshooting**
section of the [README](README.md#troubleshooting) and enable debug logging:

```yaml
logger:
  default: info
  logs:
    custom_components.omnigent: debug
```
