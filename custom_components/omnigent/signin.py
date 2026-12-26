"""Warn before the Omnigent sign-in grant ends."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import CONF_REFRESH_EXPIRES_AT, DOMAIN, SIGNIN_WARNING_DAYS


def issue_id(entry: ConfigEntry) -> str:
    return f"signin_expiring_{entry.entry_id}"


@callback
def async_check_signin_expiry(
    hass: HomeAssistant, entry: ConfigEntry, now: float | None = None
) -> None:
    """Create the repair issue inside the warning window; delete it otherwise."""
    expires = entry.data.get(CONF_REFRESH_EXPIRES_AT)
    current = time.time() if now is None else now
    if not isinstance(expires, (int, float)) or expires - current > SIGNIN_WARNING_DAYS * 86400:
        ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
        return
    ends = dt_util.as_local(dt_util.utc_from_timestamp(expires)).date().isoformat()
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="signin_expiring",
        translation_placeholders={"title": entry.title, "date": ends},
    )


@callback
def async_track_signin_expiry(hass: HomeAssistant, entry: ConfigEntry) -> CALLBACK_TYPE:
    """Check now and every 12 hours; returns the unsubscribe callback."""

    @callback
    def _check(_now: datetime) -> None:
        async_check_signin_expiry(hass, entry)

    async_check_signin_expiry(hass, entry)
    return async_track_time_interval(hass, _check, timedelta(hours=12))
