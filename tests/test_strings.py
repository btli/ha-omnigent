"""The shipped English translation must match strings.json."""

import json
from pathlib import Path

ROOT = Path(__file__).parent.parent / "custom_components" / "omnigent"


def test_translation_matches_strings() -> None:
    strings = json.loads((ROOT / "strings.json").read_text())
    english = json.loads((ROOT / "translations" / "en.json").read_text())
    assert strings == english


def test_every_action_has_strings() -> None:
    import yaml

    services = yaml.safe_load((ROOT / "services.yaml").read_text())
    strings = json.loads((ROOT / "strings.json").read_text())["services"]
    assert set(services) == set(strings)
    for name, spec in services.items():
        assert set(spec.get("fields", {})) == set(strings[name]["fields"])
