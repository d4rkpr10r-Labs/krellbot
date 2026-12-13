"""Exercise the in-process HTTP test client without opening provider connections."""

import asyncio

from tests.asgi_loop import request_scope
from tests.test_ns06_api import asgi_call


def test_repeated_requests_reuse_one_loop_and_cancel_request_tasks():
    loops = []
    finished = []

    async def background():
        try:
            await asyncio.Event().wait()
        finally:
            finished.append(True)

    async def app(scope, receive, send):
        loops.append(asyncio.get_running_loop())
        task = asyncio.create_task(background())
        await asyncio.sleep(0)
        assert not task.done()
        await send({"type": "http.response.start", "status": 204, "headers": []})

    with request_scope():
        for count in range(1, 5):
            assert asgi_call(app, method="GET", path="/")[0] == 204
            assert len(finished) == count
        assert len(set(loops)) == 1
    assert loops[0].is_closed()
    assert asgi_call(app, method="GET", path="/")[0] == 204
    assert loops[-1] is not loops[0] and loops[-1].is_closed()
    assert len(finished) == 5
