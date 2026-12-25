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


class _Trials:
    """A process pool that a failure shuts to new trials without letting go of the trials in flight.

    ``ProcessPoolExecutor.shutdown(wait=False)`` forgets its processes, so the
    job's later ``shutdown(wait=True)`` would wait for none of them. Shut
    early, this pool only refuses new trials and cancels those not started,
    as ``cancel_futures`` does. Only the job's own close shuts the processes,
    and it waits until every one has ended.
    """

    def __init__(self, pool: Any) -> None:
        self._pool, self._sent, self._shut = pool, [], False

    def submit(self, fn: Callable[..., Any], *args: Any) -> Any:
        if self._shut:
            raise RuntimeError("cannot schedule new futures after shutdown")
        # Only a trial still out can be cancelled, so the list never holds more than the trials in flight.
        self._sent = [future for future in self._sent if not future.done()]
        self._sent.append(self._pool.submit(fn, *args))
        return self._sent[-1]

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        if wait:
            self._pool.shutdown(wait=True, cancel_futures=cancel_futures)
            return
        self._shut = True
        if cancel_futures:
            for future in self._sent:
                future.cancel()


def open_pool(stack: ExitStack, workers: int) -> Any | None:
    """A pool of ``workers`` spawned processes that ``stack`` shuts down; ``None`` when trials run in the parent.

    Spawn, never fork: a fork of a threaded server can copy a lock another
    thread holds. A frozen build never starts one: its executable is the
    app, not Python. Nor does a system that cannot build the pool, such as
    one with no named semaphores or no /dev/shm. Closing ``stack`` waits for
    the trials in flight, at most one per process, even after a failure has
    shut the pool to new trials (``_Trials``), and a worker whose parent is
    killed outright ends by itself. So no worker outlives the job.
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
                # the job's close still waits for them (``_Trials``).
                pool.shutdown(wait=False, cancel_futures=True)
            else:
                return overtaken(outcome) if cancelled() else outcome
        # A trial the pool failed to hand back, or one a cancel kept from being sent. Once the pool failed, the
        # outcomes still in flight are never used.
        pending.clear()
        return score_here(trial)

    return consume
