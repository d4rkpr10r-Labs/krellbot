"""Score an expanded walk-forward's in-sample trials (ADR 0711), or a sweep's grid (ADR 1159), in a few processes.

The parent job owns everything that becomes evidence. A process only scores
the trial it is sent and hands back its outcome, and for a sweep the bars it
scored. It gets no job, no cancel flag and no holdout writer, and it writes
nothing. ``ordered`` keeps at most one trial per process in flight and gives
``run_sweep`` each outcome in the planned order, so the parent records,
selects and saves as one worker does.
A trial a process cannot hand back is scored by the parent, and so is every
later trial of the job. A process ends by itself when its parent dies.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from typing import Any


def width(workers: int) -> int:
    """How many processes to use: the research workers, never more than the processors."""

    return max(1, min(int(workers), os.cpu_count() or 1))


def _end_with_parent() -> None:
    # A parent killed outright (SIGKILL, the out-of-memory killer, End task) never shuts its pool down, and an idle
    # worker would wait for work forever. The parent's sentinel is ready once the parent is gone, on every system.
    import multiprocessing
    from multiprocessing.connection import wait

    parent = multiprocessing.parent_process()
    if parent is not None:
        wait([parent.sentinel])
        os._exit(1)


def _start_worker() -> None:
    """A worker's first step: it ignores Ctrl-C and ends when its parent does."""

    import signal
    import threading

    # Ctrl-C reaches every process in the terminal. The parent stops the job; a worker just ends with the pool.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    threading.Thread(target=_end_with_parent, name="trial-worker-parent", daemon=True).start()


# How long, once one process has ended or when no trial is in flight, the processes may take to end before they are
# stopped.
_GRACE_SECONDS = 2.0


class _Trials:
    """A process pool whose close waits on the processes themselves, never on Python's own cleanup.

    Python's own waiting close joins the executor's manager thread, which can
    wait forever on Python 3.10 (gh-94777): a process dies while a trial larger
    than the pipe's buffer is on its way to the pool. And shut early, the
    executor forgets its processes. So this pool keeps the processes it starts
    and the trials it has in flight, and never asks Python to wait: its close
    returns once every process has ended (``_end``). A trial in flight that
    never finishes holds it, as it would hold one worker.
    """

    def __init__(self, pool: Any) -> None:
        self._pool, self._processes, self._in_flight = pool, {}, set()

    def submit(self, fn: Callable[..., Any], *args: Any) -> Any:
        try:
            future = self._pool.submit(fn, *args)
        finally:
            # The executor starts its processes within submit, even one for a trial it then refuses because it
            # cannot start its own thread, and keeps them only in its private ``_processes``, which it drops once
            # shut. ``open_pool`` gives no pool at all where that is missing.
            self._processes.update(self._pool._processes or {})
        # Until it is done, the close waits for it, however long it takes (``_end``).
        self._in_flight.add(future)
        future.add_done_callback(self._in_flight.discard)
        return future

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        # Shut, the pool takes no new trials, and its processes end once their trials in flight finish.
        self._pool.shutdown(wait=False, cancel_futures=cancel_futures)
        if wait:
            _end(list(self._processes.values()), in_flight=bool(self._in_flight))


def _end(processes: list, *, in_flight: bool) -> None:
    """Return once every process has ended, even when Python's own cleanup is stuck.

    A shut pool ends its processes together once its trials in flight finish,
    at most one per process. So while a trial is in flight this first waits
    for a process to start ending, however long that takes: a trial that
    never finishes holds it here. A process that does so sooner died, and the
    pool broke. Then, or at once when no trial is in flight, the processes
    get ``_GRACE_SECONDS`` to end, then are terminated, then killed. That
    also ends a process the executor started for a trial it then refused,
    which nothing else would. A process still there after that fails the
    job, which then selects nothing.

    A process has ended once it has an exit code. On Linux and macOS its
    sentinel is ready a moment sooner, when it closes its files, and a
    process can close them itself and go on running, so a ready sentinel
    only says to look again.
    The executor's own thread may reap a process at the same moment: until
    that thread notes the exit code, the process reads as running.
    """

    from multiprocessing.connection import wait

    left = {process.sentinel: process for process in processes}

    def wait_for_the_rest() -> None:
        deadline = time.monotonic() + _GRACE_SECONDS
        while left:
            remaining = deadline - time.monotonic()
            closed = wait(list(left), max(0.0, remaining))
            ended = [sentinel for sentinel, process in left.items() if process.exitcode is not None]
            for sentinel in ended:
                del left[sentinel]
            if not ended:
                if not closed or remaining <= 0:
                    return
                # A process closed its files but has not ended yet: look again in a moment.
                time.sleep(min(remaining, 0.01))

    if left and in_flight:
        # The trials in flight finish, however long they take, or a process dies.
        wait(list(left))
    wait_for_the_rest()
    for process in left.values():
        process.terminate()
    wait_for_the_rest()
    for process in left.values():
        process.kill()
    wait_for_the_rest()
    if left:
        raise RuntimeError("a trial worker process did not end")


def open_pool(stack: ExitStack, workers: int) -> Any | None:
    """A pool of ``workers`` spawned processes that ``stack`` shuts down; ``None`` when trials run in the parent.

    Spawn, never fork: a fork of a threaded server can copy a lock another
    thread holds. A frozen build never starts one: its executable is the
    app, not Python. Nor does a system that cannot build the pool, such as
    one with no named semaphores or no /dev/shm. Closing ``stack`` returns
    once every process has ended: after the trials in flight, at most one per
    process, and a moment for the rest, which it stops if they are still
    there (``_Trials``). A worker whose parent is killed outright ends by
    itself. So no worker outlives the job.
    """

    if workers < 2 or getattr(sys, "frozen", False) or not sys.executable:
        return None
    try:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor

        pool = ProcessPoolExecutor(
            max_workers=workers, mp_context=multiprocessing.get_context("spawn"), initializer=_start_worker
        )
    except Exception:  # noqa: BLE001 — a system that cannot build the pool; the parent scores every trial
        return None
    if not isinstance(getattr(pool, "_processes", None), dict):
        # A Python whose executor keeps its processes elsewhere: the close could not wait on them.
        pool.shutdown(wait=False)
        return None
    trials = _Trials(pool)
    stack.callback(trials.shutdown, wait=True, cancel_futures=True)
    return trials


def score(trial: Any, *, home: Any, request: Any, identity: dict, payload: dict, digest: str) -> Any:
    """The ordinary trial scorer, with no job, no cancel flag and no holdout writer."""

    return score_with_windows(trial, home=home, request=request, identity=identity, payload=payload, digest=digest)[0]


def score_with_windows(
    trial: Any, *, home: Any, request: Any, identity: dict, payload: dict, digest: str
) -> tuple[Any, dict]:
    """``score``, and the bars the trial scored, which a sweep's one holdout check reads (ADR 1159).

    The second item is what ``JobManager._score_trial`` notes for the trial:
    its id with its first and last bar, or with ``None`` when they cannot be
    known, and nothing for a trial refused before its window resolved.
    """

    from krellbot.api.jobs import JobManager
    from krellbot.application.research import ResearchService

    scored: dict = {}
    outcome = JobManager._score_trial(
        trial, request, identity, payload, digest, ResearchService(home=home), None, {}, scored, None
    )
    return outcome, scored


def ordered(
    pool: Any,
    workers: int,
    trials: Sequence[Any],
    evaluate: Callable[[Any], Any],
    score_here: Callable[[Any], Any],
    cancelled: Callable[[], bool],
    expired: Callable[[], bool],
    overtaken: Callable[[Any], Any],
) -> Callable[[Any], Any]:
    """``run_sweep``'s ``run_trial``: each trial's outcome in the planned order, at most ``workers`` in flight.

    ``run_sweep`` asks for the trials in order. Each call first sends the next
    trials to ``pool`` until ``workers`` are in flight, then waits for the
    one asked for. Nothing is sent once the job is cancelled, and nothing
    past the trial asked for once the time limit has passed. A process
    cannot stop mid-trial, so an outcome back after a cancel goes through
    ``overtaken``: it keeps what one worker keeps of a trial the cancel
    reaches once it has scored. A trial not sent before a cancel is scored
    here (``score_here``) and meets the cancel at its first step, as one
    worker's does. When the pool fails to hand back a trial, for any reason,
    that trial and every later one are scored here, exactly as one worker
    scores them.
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
        if future is not None and not state["broken"]:
            try:
                outcome = future.result()
            except Exception:  # noqa: BLE001 — a lost worker or one that raised; the parent scores it instead
                state["broken"] = True
                # Shut, so the later folds of the job send it nothing either. The trials in flight still finish, and
                # the job's close returns only once every process has ended (``_Trials``).
                pool.shutdown(wait=False, cancel_futures=True)
            else:
                return overtaken(outcome) if cancelled() else outcome
        # A trial the pool failed to hand back, or one a cancel kept from being sent. Once the pool failed, the
        # outcomes still in flight are never used.
        pending.clear()
        return score_here(trial)

    return consume
