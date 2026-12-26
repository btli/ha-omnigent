"""Speech text helpers."""

from custom_components.omnigent.text import (
    failure_reply,
    holding_reply,
    strip_markdown,
    summarize_for_speech,
)

FENCE = "`" * 3


def test_strip_markdown() -> None:
    raw = f"# Done\n\n- **Fixed** the [build](https://example.com/x)\n{FENCE}py\nprint(1)\n{FENCE}\n> ok `now`"
    assert strip_markdown(raw) == "Done Fixed the build ok now"


def test_long_markdown_reply_is_trimmed_at_a_word() -> None:
    reply = "## Summary\n" + " ".join(["**word**"] * 200)
    spoken = summarize_for_speech(reply)
    assert len(spoken) <= 300
    assert spoken.endswith("…")
    assert "*" not in spoken and "#" not in spoken
    assert spoken[:-1].endswith("word")


def test_short_text_and_none() -> None:
    assert summarize_for_speech("All set.") == "All set."
    assert summarize_for_speech(None) == ""


def test_replies() -> None:
    assert (
        holding_reply("Claude") == "Started on that with Claude. I'll let you know when it's done."
    )
    assert failure_reply("Claude", "failed", "disk full") == "Claude ran into a problem: disk full."
    assert failure_reply("Claude", "cancelled") == "Claude's request was cancelled."
    assert (
        failure_reply("Claude", "untracked")
        == "Claude is still working; check Omnigent for the result."
    )


def test_failure_reply_is_capped_for_speech() -> None:
    reply = failure_reply("Claude", "failed", "x" * 10 + " word" * 200)
    assert len(reply) <= 300
    assert reply.startswith("Claude ran into a problem: xxxxxxxxxx word")
    assert len(failure_reply("Claude", "failed", "y" * 1000)) <= 300
