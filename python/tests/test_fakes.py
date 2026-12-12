"""The wait helper the recorder tests rely on."""

from __future__ import annotations

import asyncio
import time

import pytest
from fakes import wait_for


def test_wait_for_survives_a_frozen_machine():
    """The loop is blocked for longer than the timeout, and the result is there afterwards."""
    done: list[int] = []

    async def blocked() -> None:
        time.sleep(0.5)
        done.append(1)

    async def go() -> None:
        task = asyncio.create_task(blocked())
        await wait_for(lambda: bool(done), timeout=0.2)
        await task

    asyncio.run(go())


def test_wait_for_gives_up():
    with pytest.raises(TimeoutError, match="not reached"):
        asyncio.run(wait_for(lambda: False, timeout=0.05))
