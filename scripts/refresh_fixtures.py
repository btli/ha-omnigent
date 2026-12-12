"""Re-record tests/contract/fixtures from a real Omnigent server.

Usage:  .venv/bin/python -I scripts/refresh_fixtures.py SERVER_URL AGENT_ID HOST_ID
You approve a sign-in in your browser. The script creates one throwaway session in a
"ha-omnigent fixtures" project, asks it to reply "pong", records the payloads with
identifiers and the server address replaced by generic placeholders, then deletes the
session and revokes the sign-in.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.omnigent.omnigent_api import (  # noqa: E402
    OmnigentClient,
    TokenSource,
    normalize_server_url,
    poll_login,
    revoke,
    start_login,
)

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "contract" / "fixtures"
PROMPT = "Reply with exactly: pong"


class Scrubber:
    """Replace every real identifier with a stable generic placeholder."""

    def __init__(self, server_url: str) -> None:
        self._server_url = server_url
        self._seen: dict[str, str] = {}

    def add(self, value: str | None, prefix: str) -> None:
        if value and value not in self._seen:
            count = sum(1 for v in self._seen.values() if v.startswith(prefix)) + 1
            self._seen[value] = f"{prefix}-{count}"

    def __call__(self, text: str) -> str:
        text = text.replace(self._server_url, "https://omnigent.example.com")
        for real, fake in sorted(self._seen.items(), key=lambda kv: -len(kv[0])):
            text = text.replace(real, fake)
        return re.sub(
            r'"(token|access_token|refresh_token)":\s*"[^"]+"', r'"\1": "token-redacted"', text
        )


async def main(server_url: str, agent_id: str, host_id: str) -> None:
    server_url = normalize_server_url(server_url)
    scrub = Scrubber(server_url)
    async with aiohttp.ClientSession() as http:
        ticket = await start_login(http, server_url)
        print(f"Open {ticket.login_url} and confirm the code {ticket.user_code}")
        credentials = None
        while credentials is None:
            await asyncio.sleep(2)
            credentials = await poll_login(http, server_url, ticket)
        scrub.add(credentials.user_id, "user")
        poll_shape = {
            "token": "token-redacted",
            "user_id": credentials.user_id,
            "expires_in": 28800,
            "refresh_token": "refresh-redacted",
            "refresh_expires_at": credentials.refresh_expires_at,
        }
        (FIXTURES / "cli_poll_ok.json").write_text(scrub(json.dumps(poll_shape)) + "\n")

        tokens = TokenSource(http, server_url, credentials)
        client = OmnigentClient(http, server_url, tokens)
        refreshed = await tokens.force_refresh(credentials.token)
        token_shape = {"access_token": refreshed, "token_type": "Bearer", "expires_in": 3600}
        (FIXTURES / "oauth_token_ok.json").write_text(scrub(json.dumps(token_shape)) + "\n")

        project = await client.ensure_project("ha-omnigent fixtures")
        session_id = await client.create_session(
            agent_id=agent_id,
            host_id=host_id,
            workspace=None,
            project_id=project.id,
            permission_mode=None,
            title="ha-omnigent fixtures",
            labels={},
        )
        scrub.add(session_id, "sess")
        try:
            raw = await _record_reply(
                http, server_url, await tokens.get_token(), client, session_id, scrub
            )
            (FIXTURES / "stream_reply.sse").write_text(scrub(raw))
            items = await client._request_object(
                "GET", f"/v1/sessions/{session_id}/items", params={"order": "desc", "limit": "2"}
            )
            for item in items.get("data", []):
                scrub.add(item.get("id"), "item")
            (FIXTURES / "items_desc.json").write_text(scrub(json.dumps(items, indent=2)) + "\n")
        finally:
            await client._request("DELETE", f"/v1/sessions/{session_id}")
            if credentials.refresh_token:
                await revoke(http, server_url, credentials.refresh_token)
    print(f"Fixtures written to {FIXTURES}. Review the diff before committing.")


async def _record_reply(
    http: aiohttp.ClientSession,
    server_url: str,
    token: str,
    client: OmnigentClient,
    session_id: str,
    scrub: Scrubber,
) -> str:
    frames: list[str] = []
    async with http.get(
        f"{server_url}/v1/sessions/{session_id}/stream",
        headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
        timeout=aiohttp.ClientTimeout(total=180),
    ) as resp:
        item_id = await client.send_message(session_id, PROMPT)
        scrub.add(item_id, "item")
        (FIXTURES / "events_post.json").write_text(
            scrub(json.dumps({"queued": True, "item_id": item_id})) + "\n"
        )
        buffer = ""
        async for chunk in resp.content.iter_any():
            buffer += chunk.decode()
            while "\n\n" in buffer:
                frame, buffer = buffer.split("\n\n", 1)
                frames.append(frame)
                for match in re.finditer(r'"id":\s*"((?:resp|item|msg|fc)[^"]*)"', frame):
                    scrub.add(
                        match.group(1), "resp" if match.group(1).startswith("resp") else "item"
                    )
                if re.search(r'"status":\s*"idle"', frame) and any(
                    "response.completed" in f for f in frames
                ):
                    return "\n\n".join(frames) + "\n\ndata: [DONE]\n\n"
    return "\n\n".join(frames) + "\n\n"


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    asyncio.run(main(*sys.argv[1:]))
