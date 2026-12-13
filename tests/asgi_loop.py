"""One lazy loop per test context, with request-local task cleanup."""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar

_current: ContextVar[list | None] = ContextVar("asgi_test_loops", default=None)


@contextmanager
def request_scope():
    loops = []
    token = _current.set(loops)
    try:
        yield
    finally:
        _current.reset(token)
        for loop in loops:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
                loop.run_until_complete(loop.shutdown_default_executor())
            finally:
                loop.close()


def run_request(app, scope, receive, send):
    loops = _current.get()
    if loops is None:
        return asyncio.run(app(scope, receive, send))
    if not loops:
        # Construct the loop first. A setup error must not strand an app coroutine.
        loops.append(asyncio.new_event_loop())
    loop = loops[0]
    try:
        return loop.run_until_complete(app(scope, receive, send))
    finally:
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            for task in pending:
                if not task.cancelled() and task.exception() is not None:
                    loop.call_exception_handler(
                        {"message": "ASGI cleanup failed", "exception": task.exception(), "task": task}
                    )
