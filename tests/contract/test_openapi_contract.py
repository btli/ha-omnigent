"""Fields and routes the integration reads must exist in Omnigent's OpenAPI document."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SPEC = json.loads((Path(__file__).parent / "openapi.json").read_text())
SCHEMAS = SPEC["components"]["schemas"]

FIELDS_READ = {
    "ServerInfoResponse": {"server_version", "session_message_max_chars"},
    "SessionCreateRequest": {
        "agent_id",
        "host_id",
        "host_type",
        "workspace",
        "project_id",
        "permission_mode",
        "title",
        "labels",
    },
    "SessionResponse": {
        "id",
        "status",
        "title",
        "agent_id",
        "agent_name",
        "project_id",
        "runner_online",
        "pending_elicitations",
    },
    "SessionList": {"data", "has_more"},
    "SessionListItem": {
        "id",
        "status",
        "title",
        "project_id",
        "agent_name",
        "runner_online",
        "pending_elicitations_count",
    },
    "SessionItemList": {"data"},
    "AgentList": {"data", "has_more", "last_id"},
    "AgentObject": {"id", "name", "description"},
    "ProjectList": {"data"},
    "ProjectObject": {"id", "name"},
    "CreateProjectRequest": {"name"},
}

ROUTES = [
    ("/v1/info", "get"),
    ("/v1/me", "get"),
    ("/v1/agents", "get"),
    ("/v1/hosts", "get"),
    ("/v1/projects", "get"),
    ("/v1/projects", "post"),
    ("/v1/sessions", "get"),
    ("/v1/sessions", "post"),
    ("/v1/sessions/{session_id}", "get"),
    ("/v1/sessions/{session_id}/items", "get"),
    ("/v1/sessions/{session_id}/stream", "get"),
]


@pytest.mark.parametrize(("schema", "fields"), sorted(FIELDS_READ.items()))
def test_schema_has_fields(schema: str, fields: set[str]) -> None:
    assert fields <= set(SCHEMAS[schema]["properties"]), schema


@pytest.mark.parametrize(("path", "method"), ROUTES)
def test_route_exists(path: str, method: str) -> None:
    assert method in SPEC["paths"][path]


def test_session_list_filters_by_project() -> None:
    params = {p["name"] for p in SPEC["paths"]["/v1/sessions"]["get"]["parameters"]}
    assert {"project", "limit", "order", "sort_by"} <= params
