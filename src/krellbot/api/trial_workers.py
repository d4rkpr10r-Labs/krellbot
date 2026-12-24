"""Score an expanded walk-forward's in-sample trials in a few processes (ADR 0711).

The parent job owns everything that becomes evidence. A process only scores
the trial it is sent and hands back its outcome. It gets no job, no cancel
flag and no holdout writer, and it writes nothing. ``ordered`` keeps at most
one trial per process in flight and gives ``run_sweep`` each outcome in the
planned order, so the parent records, selects and saves as one worker does.
A trial a process cannot hand back is scored by the parent, and so is every
later trial of the job.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from typing import Any


def width(workers: int) -> int:
    """How many processes to use: the research workers, never more than the processors."""

    return max(1, min(int(workers), os.cpu_count() or 1))


def _ignore_interrupt() -> None:
    # Ctrl-C reaches every process in the terminal. The parent stops the job; a worker just ends with the pool.
    import signal

    signal.signal(signal.SIGINT, signal.SIG_IGN)


def open_pool(stack: ExitStack, workers: int) -> Any | None:
    """A pool of ``workers`` spawned processes that ``stack`` shuts down; ``None`` when trials run in the parent.

    Spawn, never fork: a fork of a threaded server can copy a lock another
    thread holds. A frozen build never starts one: its executable is the
    app, not Python. Closing ``stack`` waits for the trials in flight, at
    most one per process, so no process outlives the job.
    """

    if workers < 2 or getattr(sys, "frozen", False) or not sys.executable:
        return None
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    pool = ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context("spawn"), initializer=_ignore_interrupt
    )
    stack.callback(pool.shutdown, wait=True, cancel_futures=True)
    return pool


def score(trial: Any, *, home: Any, request: Any, identity: dict, payload: dict, digest: str) -> Any:
    """The ordinary trial scorer, with no job, no cancel flag and no holdout writer."""

    from krellbot.api.jobs import JobManager
    from krellbot.application.research import ResearchService

    return JobManager._score_trial(
        trial, request, identity, payload, digest, ResearchService(home=home), None, {}, {}, None
    )


def ordered(
    pool: Any,
    workers: int,
    trials: Sequence[Any],
    evaluate: Callable[[Any], Any],
    score_here: Callable[[Any], Any],
    cancelled: Callable[[], bool],
    expired: Callable[[], bool],
    discard: Callable[[Any], Any],
) -> Callable[[Any], Any]:
    """``run_sweep``'s ``run_trial``: each trial's outcome in the planned order, at most ``workers`` in flight.

    ``run_sweep`` asks for the trials in order. Each call first sends the next
    trials to ``pool`` until ``workers`` are in flight, then waits for the
    one asked for. Nothing is sent once the job is cancelled, and nothing
    past the trial asked for once the time limit has passed. A cancel by the
    time a trial's outcome is back keeps nothing (``discard``), as one worker
    keeps nothing of a trial a cancel reaches. When the pool fails to hand
    back a trial, for any reason, that trial and every later one are scored
    here (``score_here``), exactly as one worker scores them.
    """

    pending: dict[int, Any] = {}
    state = {"sent": 0, "broken": False}

    def consume(trial: Any) -> Any:
        while not state["broken"] and state["sent"] < len(trials) and len(pending) < workers:
            if cancelled() or (state["sent"] > trial.index and expired()):
                break
            try:
                pending[state["sent"]] = pool.submit(evaluate, trials[state["sent"]])
            except Exception:  # noqa: BLE001 — a pool that takes no more work; the parent scores the rest
                state["broken"] = True
                break
            state["sent"] += 1
        future = pending.pop(trial.index, None)
        if cancelled():
            return discard(trial)
        if future is not None and not state["broken"]:
            try:
                outcome = future.result()
            except Exception:  # noqa: BLE001 — a lost worker or one that raised; the parent scores it instead
                state["broken"] = True
                # Shut, so the later folds of the job send it nothing either. The trials in flight still finish.
                pool.shutdown(wait=False, cancel_futures=True)
            else:
                return discard(trial) if cancelled() else outcome
        # Outcomes still in flight are never used once the pool failed.
        pending.clear()
        return score_here(trial)

    return consume
