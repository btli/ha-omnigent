"""Plain data models for the fields the integration reads."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

MANAGED_HOST = "managed"


class AuthMode(StrEnum):
    """How the server authenticates users."""

    OIDC = "oidc"
    ACCOUNTS = "accounts"
    HEADER = "header"


def _optional_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


@dataclass(frozen=True, slots=True)
class ServerInfo:
    """Facts from ``GET /v1/info``."""

    server_version: str
    message_max_chars: int | None


@dataclass(frozen=True, slots=True)
class Credentials:
    """A signed-in user's session token and refresh material."""

    user_id: str
    token: str
    expires_at: float
    refresh_token: str | None = None
    refresh_expires_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Credentials:
        return cls(
            user_id=str(data["user_id"]),
            token=str(data["token"]),
            expires_at=float(data["expires_at"]),
            refresh_token=_optional_str(data.get("refresh_token")),
            refresh_expires_at=_optional_float(data.get("refresh_expires_at")),
        )


@dataclass(frozen=True, slots=True)
class LoginTicket:
    """A pending CLI-ticket sign-in."""

    ticket: str
    login_url: str
    user_code: str
    expires_in: int
    code_verifier: str


@dataclass(frozen=True, slots=True)
class Agent:
    id: str
    name: str
    description: str | None

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Agent:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=_optional_str(data.get("description")),
        )


@dataclass(frozen=True, slots=True)
class Host:
    host_id: str
    name: str
    online: bool

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Host:
        host_id = str(data["host_id"])
        return cls(
            host_id=host_id,
            name=_optional_str(data.get("name")) or host_id,
            online=data.get("status") == "online",
        )


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    name: str

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Project:
        return cls(id=str(data["id"]), name=str(data["name"]))


@dataclass(frozen=True, slots=True)
class SessionInfo:
    """A session snapshot or list row."""

    id: str
    status: str
    title: str | None
    agent_id: str | None
    agent_name: str | None
    project_id: str | None
    runner_online: bool | None
    pending_approvals: int

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> SessionInfo:
        count = data.get("pending_elicitations_count")
        if not isinstance(count, int):
            pending = data.get("pending_elicitations")
            count = len(pending) if isinstance(pending, list) else 0
        online = data.get("runner_online")
        return cls(
            id=str(data["id"]),
            status=str(data.get("status") or "idle"),
            title=_optional_str(data.get("title")),
            agent_id=_optional_str(data.get("agent_id")),
            agent_name=_optional_str(data.get("agent_name")),
            project_id=_optional_str(data.get("project_id")),
            runner_online=online if isinstance(online, bool) else None,
            pending_approvals=count,
        )
