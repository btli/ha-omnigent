"""Shared fixtures."""

from __future__ import annotations

from collections.abc import AsyncIterator

import aiohttp
import pytest

from .fake_omnigent import FakeOmnigent


@pytest.fixture
async def omnigent(socket_enabled: None) -> AsyncIterator[FakeOmnigent]:
    fake = FakeOmnigent()
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
async def http_session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session
