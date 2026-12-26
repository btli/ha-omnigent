"""Poll reachable projects for sessions waiting on an approval."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import COORDINATOR_INTERVAL_SECONDS, DOMAIN
from .omnigent_api import AuthExpired, OmnigentApiError, OmnigentClient
from .session_tracker import SessionTracker
from .policy import PolicyDenied

_LOGGER = logging.getLogger(__name__)


class OmnigentCoordinator(DataUpdateCoordinator[dict[str, dict[str, str]]]):
    """Data is ``{session_id: {"title", "message"}}`` for sessions waiting on the user."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: OmnigentClient,
        tracker: SessionTracker,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} approvals",
            update_interval=timedelta(seconds=COORDINATOR_INTERVAL_SECONDS),
        )
        self._client = client
        self._tracker = tracker

    async def _async_update_data(self) -> dict[str, dict[str, str]]:
        policy = self._tracker.policy
        pending: dict[str, dict[str, str]] = {}
        generation = self._tracker.approval_generation
        try:
            if not policy.reachable_project_ids():
                await self._client.get_me()
            for project_id in sorted(policy.reachable_project_ids()):
                for session in await self._client.list_sessions(project_id):
                    try:
                        self._tracker.check_session(session)
                    except PolicyDenied:
                        continue
                    if session.pending_approvals <= 0:
                        continue
                    if project_id == policy.home_project_id and not self._tracker.is_created_here(
                        session.id
                    ):
                        continue
                    pending[session.id] = {
                        "title": session.title or session.agent_name or session.id,
                        "message": "Waiting for your approval",
                        "revision": str(session.pending_revision),
                        "count": str(session.pending_approvals),
                    }
        except AuthExpired as err:
            raise ConfigEntryAuthFailed("Omnigent sign-in has ended") from err
        except OmnigentApiError as err:
            raise UpdateFailed(str(err)) from err
        self._tracker.sync_approvals(pending, generation=generation)
        return pending
