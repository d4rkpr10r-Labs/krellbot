"""Bounded read-only speculative trials. A single parent owns evidence and selection."""

import multiprocessing
import sys
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor


def open_pool(stack, workers: int):
    # A frozen launcher may re-open the workstation when spawned as Python.
    # In-process launchers without an importable main use threads too.
    main = getattr(sys.modules.get("__main__"), "__file__", "")
    if getattr(sys, "frozen", False) or not main or main.startswith("<"):
        return stack.enter_context(ThreadPoolExecutor(max_workers=workers))
    return stack.enter_context(
        ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"))
    )


def score(trial, **context):
    """Walk-forward already checks the entire in-sample window of each fold."""
    return score_with_windows(trial, **context)[0]


def score_with_windows(trial, *, home, request, identity, payload, digest):
    """No manager or holdout writer. Preserve unknown windows even on a failed trial."""
    from krellbot.api.jobs import JobManager
    from krellbot.application.research import ResearchService

    windows = {}
    outcome = JobManager._score_trial(
        trial, request, identity, payload, digest, ResearchService(home=home), None, {}, windows, None
    )
    return outcome, windows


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
            try:
                pending[next_index] = pool.submit(evaluate, trials[next_index])
            except Exception as error:  # noqa: BLE001 — deliver a failed submission at its own index
                # An unavailable slot must not erase a previous score or retry this trial.
                failed = Future()
                failed.set_exception(error)
                pending[next_index] = failed
            next_index += 1
        if trial.index not in pending or cancelled():
            return discard(trial)
        try:
            outcome = pending.pop(trial.index).result()
        except Exception:
            # A cancellation during the final wait also stops a failed future.
            # Otherwise the parent could complete selection after the cancel.
            if cancelled():
                return discard(trial)
            raise
        return discard(trial) if cancelled() else outcome

    return consume
