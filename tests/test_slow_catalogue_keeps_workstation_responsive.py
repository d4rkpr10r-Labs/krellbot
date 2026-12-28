"""Slow catalogue reads leave unrelated requests free to finish."""

import asyncio
import threading

import pytest

from tests.test_catalogue_serves_verified_cache_when_store_down import CATALOGUE_PATH, _app_with
from tests.test_running_revision_compare import _asgi_get


class SlowStore:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.overlap = False
        self.calls = 0

    def get(self, url, headers):
        self.calls += 1
        if self.calls == 1:
            self.started.set()
            self.release.wait(5)
        else:
            self.overlap = not self.release.is_set()
        raise OSError("offline")


def test_capabilities_finish_while_the_catalogue_store_is_waiting(home):
    store = SlowStore()
    app, headers = _app_with(home, store)

    async def exercise():
        catalogue = asyncio.create_task(_asgi_get(app, CATALOGUE_PATH, headers))
        try:
            assert await asyncio.to_thread(store.started.wait, 3)
            status, _ = await _asgi_get(app, "/api/v1/capabilities", headers)
            assert status == 200
            assert not catalogue.done()
        finally:
            store.release.set()
        status, body = await catalogue
        assert status == 502
        assert b"catalogue unreachable" in body

    asyncio.run(exercise())


def test_cancelled_catalogue_request_keeps_its_cache_turn_until_the_worker_finishes(home):
    store = SlowStore()
    app, headers = _app_with(home, store)

    async def exercise():
        first = asyncio.create_task(_asgi_get(app, CATALOGUE_PATH, headers))
        try:
            assert await asyncio.to_thread(store.started.wait, 3)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            second = asyncio.create_task(_asgi_get(app, CATALOGUE_PATH, headers))
            await asyncio.sleep(0)
            assert not second.done()
        finally:
            store.release.set()
        status, _ = await second
        assert status == 502
        assert store.calls == 2
        assert not store.overlap

    asyncio.run(exercise())
