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


async def test_invalid_and_unreachable_urls(hass: HomeAssistant, socket_enabled: None) -> None:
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
