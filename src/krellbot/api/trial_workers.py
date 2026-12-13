"""Bounded read-only speculative trials. A single parent owns evidence and selection."""

import multiprocessing
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor


def open_pool(stack, workers: int):
    # A frozen launcher may re-open the workstation when spawned as Python.
    # In-process launchers without an importable main use threads too.
    main = getattr(sys.modules.get("__main__"), "__file__", "")
    if getattr(sys, "frozen", False) or not main or main.startswith("<"):
        return stack.enter_context(ThreadPoolExecutor(max_workers=workers))
    return stack.enter_context(
        ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"))
    )


def score(trial, *, home, request, identity, payload, digest):
    """The ordinary trial scorer without the parent manager or a holdout writer."""
    from krellbot.api.jobs import JobManager
    from krellbot.application.research import ResearchService

    return JobManager._score_trial(
        trial, request, identity, payload, digest, ResearchService(home=home), None, {}, {}, None
    )


def ordered(pool, width, trials, evaluate, cancelled, expired, discard):
    """Feed run_sweep one result at a time. At most width uncommitted scores can exist."""
    pending = {}
    next_index = 0

    def consume(trial):
        nonlocal next_index
        while next_index < len(trials) and len(pending) < width:
            # run_sweep already admitted the current trial before its deadline.
            if cancelled() or (next_index > trial.index and expired()):
                break
            pending[next_index] = pool.submit(evaluate, trials[next_index])
            next_index += 1
        if trial.index not in pending or cancelled():
            return discard(trial)
        outcome = pending.pop(trial.index).result()
        return discard(trial) if cancelled() else outcome

    return consume
