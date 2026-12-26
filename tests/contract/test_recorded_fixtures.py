"""Recorded server payloads must parse into what the integration expects."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

from custom_components.omnigent.omnigent_api import (
    StatusChanged,
    TextDelta,
    TurnFinished,
    iter_sse_events,
    message_text,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), 37):
        yield data[start : start + 37]


async def test_recorded_stream() -> None:
    raw = (FIXTURES / "stream_reply.sse").read_bytes()
    events = [event async for event in iter_sse_events(_chunks(raw))]
    deltas = "".join(e.text for e in events if isinstance(e, TextDelta))
    finished = [e for e in events if isinstance(e, TurnFinished)]
    statuses = [e.status for e in events if isinstance(e, StatusChanged)]
    assert deltas == "pong"
    assert finished == [TurnFinished(status="completed", text="pong")]
    assert statuses[-1] == "idle"


def test_recorded_items_and_auth_payloads() -> None:
    items = _json("items_desc.json")["data"]
    assistant = next(i for i in items if i["type"] == "message" and i["role"] == "assistant")
    assert message_text(assistant) == "pong"
    assert isinstance(_json("events_post.json")["item_id"], str)
    assert {"token", "user_id", "expires_in"} <= set(_json("cli_poll_ok.json"))
    assert {"access_token", "expires_in"} <= set(_json("oauth_token_ok.json"))
