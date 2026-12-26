# Development

How to set up a development environment for Omnigent for Home Assistant.

## Prerequisites

- Python 3.14.2+ (Home Assistant 2026.8 requires it) and
  [`uv`](https://docs.astral.sh/uv/).

## Setup

```bash
git clone https://github.com/btli/ha-omnigent.git
cd ha-omnigent
uv sync
```

## Quality Checks

```bash
uv run pytest            # tests
uv run ruff check .      # lint
uv run ruff format .     # format
uv run mypy              # type check (strict, omnigent_api)
```

Run all of these before opening a pull request. CI also runs `hassfest` and HACS
validation. See
[CONTRIBUTING](https://github.com/joyfulhouse/.github/blob/main/CONTRIBUTING.md) for
the contribution workflow.

## Tests

- `tests/fake_omnigent.py` is an in-process fake of the Omnigent API used by most
  tests.
- `tests/contract/` checks the integration against the server's OpenAPI schema
  (`openapi.json`) and against payloads recorded from a real server.
- `scripts/refresh_fixtures.py` re-records those payloads from a real server, with
  identifiers and the server address replaced by placeholders:

  ```bash
  uv run python -I scripts/refresh_fixtures.py SERVER_URL AGENT_ID HOST_ID
  ```

## Releasing

1. Update `version` in `custom_components/omnigent/manifest.json` and
   `pyproject.toml`, and move the `[Unreleased]` entries in `CHANGELOG.md` under the
   new version.
2. Merge to `main`, then tag `vX.Y.Z`. CI checks that the tag matches the manifest
   version.
3. Publish a GitHub release from the tag.
