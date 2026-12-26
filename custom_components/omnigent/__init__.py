"""The Omnigent integration."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import llm
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .announcer import Announcer
from .const import (
    CONF_REFRESH_TOKEN,
    CONF_SERVER_URL,
    DEFAULT_TRACK_LIMIT,
    DOMAIN,
    OPT_TRACK_LIMIT,
    STORE_VERSION,
)
from .coordinator import OmnigentCoordinator
from .llm_api import OmnigentLLMApi
from .omnigent_api import (
    AuthExpired,
    Credentials,
    OmnigentApiError,
    OmnigentClient,
    TokenSource,
    normalize_server_url,
    revoke,
)
from .policy import Policy
from .services import async_setup_services
from .session_tracker import SessionTracker
from .signin import async_track_signin_expiry, issue_id

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CONVERSATION,
    Platform.EVENT,
    Platform.SENSOR,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions once, for all entries."""
    async_setup_services(hass)
    return True


@dataclass
class OmnigentRuntime:
    """Objects shared by the integration's platforms."""

    client: OmnigentClient
    tokens: TokenSource
    reload_key: str
    tracker: SessionTracker
    coordinator: OmnigentCoordinator


type OmnigentConfigEntry = ConfigEntry[OmnigentRuntime]


def _reload_key(entry: ConfigEntry) -> str:
    """Options and subentries. A change to either needs a reload; a token refresh does not."""
    subentries = {sid: dict(sub.data) for sid, sub in entry.subentries.items()}
    return json.dumps([dict(entry.options), subentries], sort_keys=True, default=str)


async def async_setup_entry(hass: HomeAssistant, entry: OmnigentConfigEntry) -> bool:
    """Set up Omnigent from a config entry."""
    session = async_get_clientsession(hass)
    server_url = normalize_server_url(entry.data[CONF_SERVER_URL])

    def _store_credentials(credentials: Credentials) -> None:
        hass.config_entries.async_update_entry(entry, data={**entry.data, **credentials.as_dict()})

    tokens = TokenSource(
        session, server_url, Credentials.from_dict(entry.data), on_update=_store_credentials
    )
    client = OmnigentClient(session, server_url, tokens)
    try:
        if not tokens.credentials.refresh_token:
            raise AuthExpired("A refresh-capable sign-in is required")
        if not tokens.credentials.grant_bound:
            await tokens.force_refresh(tokens.credentials.token)
        await client.get_me()
        await client.list_agents()
    except AuthExpired as err:
        raise ConfigEntryAuthFailed("Omnigent sign-in has ended") from err
    except OmnigentApiError as err:
        raise ConfigEntryNotReady(f"Can't reach Omnigent: {err}") from err

    tracker = SessionTracker(
        hass,
        entry.entry_id,
        client,
        Policy(entry.options),
        track_limit_seconds=60 * float(entry.options.get(OPT_TRACK_LIMIT, DEFAULT_TRACK_LIMIT)),
        on_auth_failed=lambda: entry.async_start_reauth(hass),
    )
    await tracker.async_load()
    entry.async_on_unload(Announcer(hass, entry, tracker).async_start())
    entry.async_on_unload(tracker.async_shutdown)
    coordinator = OmnigentCoordinator(hass, entry, client, tracker)
    entry.runtime_data = OmnigentRuntime(
        client=client,
        tokens=tokens,
        reload_key=_reload_key(entry),
        tracker=tracker,
        coordinator=coordinator,
    )
    await coordinator.async_config_entry_first_refresh()
    # Keep polling even when no entity listens (the "Connected" entity is optional).
    entry.async_on_unload(coordinator.async_add_listener(lambda: None))
    entry.async_on_unload(
        llm.async_register_api(
            hass,
            OmnigentLLMApi(
                hass=hass, id=f"{DOMAIN}-{entry.entry_id}", name="Omnigent", entry=entry
            ),
        )
    )
    entry.async_on_unload(async_track_signin_expiry(hass, entry))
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


async def async_remove_entry(hass: HomeAssistant, entry: OmnigentConfigEntry) -> None:
    """Revoke the sign-in grant and clear the expiry warning when the entry is deleted."""
    ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
    await Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}.tracker").async_remove()
    refresh = entry.data.get(CONF_REFRESH_TOKEN)
    if not isinstance(refresh, str) or not refresh:
        return
    try:
        await revoke(async_get_clientsession(hass), entry.data[CONF_SERVER_URL], refresh)
    except OmnigentApiError:
        _LOGGER.warning("Could not revoke Omnigent sign-in; revoke it in Omnigent or wait for expiry")
