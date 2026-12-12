"""SSE framing and event parsing tests."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from custom_components.omnigent.omnigent_api.sse import (
    ApprovalRequested,
    StatusChanged,
    TextDelta,
    TurnFinished,
    iter_sse_events,
    parse_event,
)


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


def _frame(event_type: str, data: dict[str, object]) -> bytes:
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode()


async def _collect(*parts: bytes) -> list[object]:
    return [event async for event in iter_sse_events(_chunks(*parts))]


async def test_frames_split_across_chunks_and_done() -> None:
    raw = (
        _frame("response.output_text.delta", {"type": "response.output_text.delta", "delta": "Hel"})
        + _frame(
            "response.output_text.delta", {"type": "response.output_text.delta", "delta": "lo"}
        )
        + b"data: [DONE]\n\n"
        + _frame("response.output_text.delta", {"delta": "never"})
    )
    events = await _collect(raw[:17], raw[17:60], raw[60:])
    assert events == [TextDelta("Hel"), TextDelta("lo")]


async def test_multibyte_characters_split_across_chunks_stay_intact() -> None:
    raw = 'event: response.output_text.delta\ndata: {"delta": "café ✓"}\n\n'.encode()
    inside_two_byte = raw.index("é".encode()) + 1
    inside_three_byte = raw.index("✓".encode()) + 2
    events = await _collect(
        raw[:inside_two_byte], raw[inside_two_byte:inside_three_byte], raw[inside_three_byte:]
    )
    assert events == [TextDelta("café ✓")]


async def test_ignores_bad_json_data_without_event_and_unknown_types() -> None:
    raw = (
        b'data: {"orphan": true}\n\n'
        + b"event: response.output_text.delta\ndata: {not json\n\n"
        + _frame("session.presence", {"viewers": []})
        + _frame("session.status", {"status": "idle"})
    )
    assert await _collect(raw) == [StatusChanged("idle")]


def test_completed_carries_assistant_text() -> None:
    response = {
        "status": "completed",
        "output": [
            {"type": "function_call", "name": "x"},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "Hi"}],
            },
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "there"}],
            },
        ],
    }
    assert parse_event("response.completed", {"response": response}) == TurnFinished(
        status="completed", text="Hi\n\nthere"
    )


def test_task_status_enum_rendering_is_normalized() -> None:
    event = parse_event("response.TaskStatus.FAILED", {"response": {"error": {"message": "boom"}}})
    assert event == TurnFinished(status="failed", text=None, error="boom")


def test_incomplete_and_cancelled() -> None:
    assert parse_event("response.incomplete", {"response": {}}) == TurnFinished("incomplete", None)
    assert parse_event("response.cancelled", {}) == TurnFinished("cancelled", None)


def test_elicitation_request() -> None:
    event = parse_event(
        "response.elicitation_request",
        {"elicitation_id": "el-1", "params": {"message": "Run tests?"}},
    )
    assert event == ApprovalRequested(elicitation_id="el-1", message="Run tests?")
    fallback = parse_event("response.elicitation_request", {"elicitation_id": "el-2"})
    assert isinstance(fallback, ApprovalRequested)
    assert fallback.message == "An agent needs your approval"
