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
