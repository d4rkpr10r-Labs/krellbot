"""Local observers for the paired NS20 workload. Only the isolated workstation installs them."""

from __future__ import annotations

import json
import math
from time import perf_counter_ns


def partition(server, browser):
    """Combine intervals, never absolute timestamps from different processes."""

    def elapsed(marks, start, end):
        try:
            value = marks[end] - marks[start]
        except (KeyError, TypeError) as exc:
            raise ValueError(f"missing timing {start} to {end}") from exc
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"invalid timing {start} to {end}")
        return value

    stages = {
        "queue": elapsed(server, "submit", "running"),
        "load": elapsed(server, "running", "loaded"),
        "compute": elapsed(server, "loaded", "computed"),
        "store": elapsed(server, "computed", "stored"),
        "poll": elapsed(server, "stored", "render"),
        "serialization": elapsed(server, "render", "serialized"),
        "dispatch_and_transfer": elapsed(browser, "click", "received") - elapsed(server, "submit", "serialized"),
        "parse": elapsed(browser, "received", "parsed"),
        "summary_render": elapsed(browser, "parsed", "visible"),
    }
    if stages["dispatch_and_transfer"] < 0:
        raise ValueError("server interval exceeds browser interval")
    total = elapsed(browser, "click", "visible")
    rounded = {key: round(value, 3) for key, value in stages.items()}
    if abs(sum(rounded.values()) - total) > 0.01:
        raise ValueError("stage durations do not reconcile")
    return {"first_summary_ms": round(total, 3), "stages_ms": rounded}


def install(home):
    """Observe one submitted job at a time in the benchmark subprocess."""
    from fastapi.responses import JSONResponse

    from krellbot.api.jobs import JobManager
    from krellbot.application import research

    marks = {}
    job = None

    def mark(label):
        marks[label] = perf_counter_ns() / 1_000_000

    original_persist = JobManager._persist_job
    original_runner = JobManager._default_runner
    original_reach = research._reach
    original_render = JSONResponse.render

    def persist(manager, internal):
        nonlocal job
        if internal.id != job:
            if job is not None and "serialized" not in marks:
                raise RuntimeError("overlapping benchmark jobs")
            job = internal.id
            marks.clear()
            mark("submit")
        result = original_persist(manager, internal)
        if internal.result is not None:
            mark("stored")
        return result

    def runner(*args, **kwargs):
        mark("running")
        result = original_runner(*args, **kwargs)
        mark("computed")
        return result

    def reach(checkpoint, phase, resolved):
        if checkpoint and phase == research.PHASE_DATA:
            mark("loaded")
        return original_reach(checkpoint, phase, resolved)

    def render(response, content):
        if not isinstance(content, dict) or "trace" not in content or "legacy_receipt" not in content:
            return original_render(response, content)
        mark("render")
        result = original_render(response, content)
        mark("serialized")
        (home / f"{job}.stages.json").write_text(json.dumps(marks))
        return result

    JobManager._persist_job = persist
    JobManager._default_runner = runner
    research._reach = reach
    JSONResponse.render = render
