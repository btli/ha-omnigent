"""Config flow: server URL, browser sign-in, reauth."""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_SERVER_URL,
    DEFAULT_OPTIONS,
    DOMAIN,
    LOGIN_POLL_INTERVAL,
    SUBENTRY_CONVERSATION,
)
from .conversation import ConversationSubentryFlow
from .omnigent_api import (
    AuthMode,
    CannotConnect,
    Credentials,
    LoginExpired,
    LoginTicket,
    OmnigentApiError,
    TokenSource,
    UnsupportedServer,
    fetch_server_info,
    normalize_server_url,
    poll_login,
    probe_auth_mode,
    start_login,
)
from .options_flow import OmnigentOptionsFlow


class OmnigentConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sign in to an Omnigent server as the user."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return OmnigentOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Conversation agents are subentries."""
        return {SUBENTRY_CONVERSATION: ConversationSubentryFlow}

    def __init__(self) -> None:
        self._server_url: str | None = None
        self._ticket: LoginTicket | None = None
        self._login_task: asyncio.Task[Credentials] | None = None
        self._credentials: Credentials | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_server_url(user_input[CONF_SERVER_URL])
            except UnsupportedServer:
                errors[CONF_SERVER_URL] = "invalid_url"
            else:
                session = async_get_clientsession(self.hass)
                try:
                    await fetch_server_info(session, url)
                    mode = await probe_auth_mode(session, url)
                except CannotConnect:
                    errors["base"] = "cannot_connect"
                except UnsupportedServer:
                    errors["base"] = "not_omnigent"
                else:
                    if mode is AuthMode.OIDC:
                        self._server_url = url
                        return await self.async_step_login()
                    errors["base"] = "unsupported_auth_mode"
        default = (user_input or {}).get(CONF_SERVER_URL, "")
        schema = vol.Schema({vol.Required(CONF_SERVER_URL, default=default): str})
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders={"example_url": "https://omnigent.example.com"},
        )

    async def async_step_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._server_url is not None
        if self._login_task is None:
            session = async_get_clientsession(self.hass)
            try:
                self._ticket = await start_login(session, self._server_url)
            except CannotConnect:
                return self.async_abort(reason="cannot_connect")
            except OmnigentApiError:
                return self.async_abort(reason="login_failed")
            self._login_task = self.hass.async_create_task(self._async_wait_for_login(session))
        if not self._login_task.done():
            assert self._ticket is not None
            return self.async_show_progress(
                step_id="login",
                progress_action="wait_for_login",
                description_placeholders={
                    "login_url": self._ticket.login_url,
                    "user_code": self._ticket.user_code,
                },
                progress_task=self._login_task,
            )
        task, self._login_task = self._login_task, None
        error = task.exception()
        if error is not None:
            next_step = "login_expired" if isinstance(error, LoginExpired) else "login_failed"
            return self.async_show_progress_done(next_step_id=next_step)
        self._credentials = task.result()
        return self.async_show_progress_done(next_step_id="finish")

    async def _async_wait_for_login(self, session: aiohttp.ClientSession) -> Credentials:
        assert self._ticket is not None and self._server_url is not None
        deadline = time.monotonic() + self._ticket.expires_in
        while time.monotonic() < deadline:
            credentials = await poll_login(session, self._server_url, self._ticket)
            if credentials is not None:
                if not credentials.refresh_token:
                    raise UnsupportedServer("Home Assistant requires a refresh-capable sign-in")
                tokens = TokenSource(session, self._server_url, credentials)
                await tokens.force_refresh(credentials.token)
                return tokens.credentials
            await asyncio.sleep(LOGIN_POLL_INTERVAL)
        raise LoginExpired("Sign-in timed out")

    async def async_step_login_expired(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_login()
        return self.async_show_form(step_id="login_expired")

    async def async_step_login_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_login()
        return self.async_show_form(step_id="login_failed")

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._credentials is not None and self._server_url is not None
        credentials = self._credentials
        await self.async_set_unique_id(f"{self._server_url}|{credentials.user_id}")
        data = {CONF_SERVER_URL: self._server_url, **credentials.as_dict()}
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        self._abort_if_unique_id_configured()
        host = urlsplit(self._server_url).hostname or self._server_url
        return self.async_create_entry(
            title=f"Omnigent ({host})", data=data, options=copy.deepcopy(DEFAULT_OPTIONS)
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._server_url = entry_data[CONF_SERVER_URL]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_login()

    @callback
    def async_remove(self) -> None:
        """Stop polling when the user closes the flow."""
        if self._login_task is not None:
            self._login_task.cancel()
