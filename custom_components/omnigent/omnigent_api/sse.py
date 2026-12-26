"""Parse the session SSE stream into the few events the integration acts on."""

from __future__ import annotations

import codecs
import json
import logging
from collections.abc import AsyncIterable, AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

_LOGGER = logging.getLogger(__name__)

_TERMINAL = {
    "response.completed": "completed",
    "response.failed": "failed",
    "response.cancelled": "cancelled",
    "response.incomplete": "incomplete",
}


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str
    message_id: str | None = None
    index: int | None = None


@dataclass(frozen=True, slots=True)
class TurnFinished:
    status: str
    text: str | None
    error: str | None = None
    response_id: str | None = None


@dataclass(frozen=True, slots=True)
class ResponseStarted:
    response_id: str


@dataclass(frozen=True, slots=True)
class InputConsumed:
    item_id: str
    pending_id: str | None
    role: str | None
    origin: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalResolved:
    elicitation_id: str


@dataclass(frozen=True, slots=True)
class StatusChanged:
    status: str


@dataclass(frozen=True, slots=True)
class ApprovalRequested:
    elicitation_id: str
    message: str


StreamEvent = TextDelta | TurnFinished | StatusChanged | ApprovalRequested | ApprovalResolved | ResponseStarted | InputConsumed


def message_text(item: Mapping[str, Any]) -> str:
    """Join the text blocks of a message item."""
    content = item.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(
        str(block.get("text", ""))
        for block in content
        if isinstance(block, dict) and block.get("type") in ("output_text", "text")
    )


def response_text(response: Mapping[str, Any]) -> str | None:
    """Assistant text from a finished response object's ``output`` items."""
    output = response.get("output")
    if not isinstance(output, list):
        return None
    texts = [
        message_text(item)
        for item in output
        if isinstance(item, dict)
        and item.get("type") == "message"
        and item.get("role", "assistant") == "assistant"
    ]
    joined = "\n\n".join(text for text in texts if text)
    return joined or None


def _normalize_event_type(event_type: str) -> str:
    # Some servers render terminal events as "response.TaskStatus.COMPLETED".
    if ".TaskStatus." in event_type:
        return f"response.{event_type.rsplit('.', 1)[-1].lower()}"
    return event_type


def parse_event(event_type: str, data: Mapping[str, Any]) -> StreamEvent | None:
    """Map one SSE frame to an event, or ``None`` for frames the integration ignores."""
    event_type = _normalize_event_type(event_type)
    if event_type == "response.output_text.delta":
        delta = data.get("delta")
        return TextDelta(delta, data.get("message_id"), data.get("index")) if isinstance(delta, str) and delta else None
    if event_type in ("response.created", "response.in_progress"):
        response = data.get("response")
        if isinstance(response, dict) and isinstance(response.get("id"), str):
            return ResponseStarted(response["id"])
    if event_type == "session.input.consumed":
        payload = data.get("data")
        if isinstance(payload, dict) and isinstance(payload.get("item_id"), str):
            item = payload.get("data")
            item = item if isinstance(item, dict) else {}
            return InputConsumed(payload["item_id"], payload.get("cleared_pending_id"), item.get("role"), payload.get("origin") or item.get("origin"))
    if event_type == "response.elicitation_resolved":
        return ApprovalResolved(str(data.get("elicitation_id") or ""))
    if event_type in _TERMINAL:
        response = data.get("response")
        response = response if isinstance(response, dict) else {}
        error = response.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        return TurnFinished(
            status=_TERMINAL[event_type],
            text=response_text(response),
            error=message if isinstance(message, str) else None,
            response_id=response.get("id") if isinstance(response.get("id"), str) else None,
        )
    if event_type == "session.status":
        status = data.get("status")
        return StatusChanged(status) if isinstance(status, str) else None
    if event_type == "response.elicitation_request":
        params = data.get("params")
        params = params if isinstance(params, dict) else {}
        message = params.get("message")
        return ApprovalRequested(
            elicitation_id=str(data.get("elicitation_id") or ""),
            message=message
            if isinstance(message, str) and message
            else "An agent needs your approval",
        )
    return None


async def iter_sse_events(chunks: AsyncIterable[bytes]) -> AsyncIterator[StreamEvent]:
    """Decode ``event:`` / ``data:`` frames; stop at ``data: [DONE]``."""
    buffer = ""
    event_type: str | None = None
    # Incremental decoder: a multi-byte character split across chunks is kept whole.
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    async for chunk in chunks:
        buffer += decoder.decode(chunk)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.rstrip("\r")
            if line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:"):
                payload = line[5:].strip()
                if payload == "[DONE]":
                    return
                if event_type is None:
                    continue
                try:
                    data = json.loads(payload)
                except ValueError:
                    _LOGGER.debug("Skipping undecodable SSE data for %s", event_type)
                    event_type = None
                    continue
                if isinstance(data, dict) and (event := parse_event(event_type, data)) is not None:
                    yield event
                event_type = None
            elif line == "":
                event_type = None
