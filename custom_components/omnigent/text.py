"""Shape agent replies for speech and notifications."""

from __future__ import annotations

import re

from .const import SPOKEN_SUMMARY_LIMIT

_CODE_BLOCK = re.compile(r"`{3}.*?`{3}", re.DOTALL)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_LINE_PREFIX = re.compile(r"^\s{0,3}(?:#{1,6}|>|[-*+]|\d+\.)\s+", re.MULTILINE)
_EMPHASIS = re.compile(r"[*_`~]+")
_SPACE = re.compile(r"\s+")

_FAILURES = {
    "failed": "{agent} ran into a problem",
    "cancelled": "{agent}'s request was cancelled",
    "incomplete": "{agent} stopped before finishing",
    "untracked": "{agent} is still working; check Omnigent for the result",
    "unknown": "I couldn't confirm {agent}'s result; check Omnigent before trying again",
    "busy": "{agent} is still busy; wait for the current request to finish",
    "denied": "Omnigent refused that request",
}


def strip_markdown(text: str) -> str:
    text = _CODE_BLOCK.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _LINE_PREFIX.sub("", text)
    text = _EMPHASIS.sub("", text)
    return _SPACE.sub(" ", text).strip()


def summarize_for_speech(text: str | None, limit: int = SPOKEN_SUMMARY_LIMIT) -> str:
    """Plain text of at most ``limit`` characters, cut at a word boundary."""
    plain = strip_markdown(text or "")
    if len(plain) <= limit:
        return plain
    cut = plain[: limit - 1]
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip(" ,;:.") + "…"


def holding_reply(agent_name: str) -> str:
    return f"Started on that with {agent_name}. I'll let you know when it's done."


def failure_reply(agent_name: str, status: str, error: str | None = None) -> str:
    base = _FAILURES.get(status, "{agent} didn't finish").format(agent=agent_name)
    if error and status == "failed":
        room = max(SPOKEN_SUMMARY_LIMIT - len(base) - 3, 20)  # ": " and the final "."
        return f"{base}: {summarize_for_speech(error, room)}."
    return f"{base}."
