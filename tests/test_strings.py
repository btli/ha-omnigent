"""The shipped English translation must match strings.json."""

import json
from pathlib import Path

ROOT = Path(__file__).parent.parent / "custom_components" / "omnigent"


def test_translation_matches_strings() -> None:
    strings = json.loads((ROOT / "strings.json").read_text())
    english = json.loads((ROOT / "translations" / "en.json").read_text())
    assert strings == english
