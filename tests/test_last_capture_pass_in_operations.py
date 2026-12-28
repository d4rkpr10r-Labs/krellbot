"""Operations shows the last capture pass a collector recorded, apart from the paper schedule (ADR 0627).

Only a pass of the terminal worker or of the Markets page writes the record. Reading it takes no lock, writes
nothing and never makes it look newer. A record that is missing, damaged or dated ahead of the clock reads as
unknown, and the rest of Operations is unchanged either way. A summary that cannot be written never fails, holds up
or repeats a pass.
"""

import asyncio
import json
import logging
import os
import threading

import pytest

from krellbot.application import observation_scheduler, observation_summary, watch_recording
from krellbot.run import lock
from krellbot.storage.database import StoreError
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_markets_read_api import _build_app, call
from tests.test_observation_pass_shares_one_collector import KEYS, PASS, page, venues, watch  # noqa: F401
from tests.test_operations_status_stream import BASE, _scheduled, _Stream

LIMITS = {"kalshi": 10, "polymarket": 10}
BUDGET = {"kalshi": 1, "polymarket": 1}
AT = 1_800_000_000_000
# A terminal pass that checked one Kalshi watch and worked out an observation age.
TERMINAL = {
    "version": 1,
    "at_ms": AT,
    "source": "terminal",
    "once": False,
    "result": "captured",
    "limits": LIMITS,
    "budget": BUDGET,
    "spot_budget": 0,
    "checked": 1,
    "captured": 1,
    "gaps": 0,
    "due": 0,
    "paused": [],
}


def record(home):
    return home / "run" / "observation-summary-v1.json"


def status(workstation):
    code, headers, data = call(workstation.app, BASE, workstation.headers)
    assert code == 200 and headers["cache-control"] == "no-store"
    return data


def terminal(home, transport, monkeypatch, *argv):
    """The terminal worker as the command line starts it, on the fixture transport, in this home."""
    monkeypatch.setattr(observation_scheduler, "PublicPredictionTransport", lambda provider: transport)
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    return observation_scheduler.main(list(argv))


def test_a_page_pass_records_itself_and_reading_the_record_changes_nothing(tmp_path, venues, monkeypatch):  # noqa: F811
    _scheduled(monkeypatch)
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    before = status(workstation)
    assert before["capture"] is None and not record(tmp_path).exists()

    code, _, body = workstation.run()
    assert code == 200
    stored = record(tmp_path).read_bytes(), record(tmp_path).stat().st_mtime_ns
    ended = json.loads(stored[0])["at_ms"]
    assert ended == transport.ms
    taken = []
    opened = lock.TickLock.__init__

    def noted(self, home, venue):
        if venue.startswith("observation"):
            taken.append(venue)
        opened(self, home, venue)

    monkeypatch.setattr(lock.TickLock, "__init__", noted)
    data = status(workstation)
    assert data["capture"] == {
        "state": "recent",
        "source": "page",
        "once": False,
        "at_ms": ended,
        "result": "captured",
        "limits": LIMITS,
        "budget": BUDGET,
        "spot_budget": 0,
        "checked": 2,
        "captured": body["captured"],
        "gaps": body["gaps"],
        "due": 0,
        "paused": [],
    }
    # A fresh capture record changes nothing the schedule says.
    assert data["schedule"] == before["schedule"] and data["schedule"]["enabled"] is True
    for _ in range(3):
        transport.ms += 9_000
        assert status(workstation)["capture"]["state"] == "recent"
    transport.ms = ended + 30_000
    assert status(workstation)["capture"] == {"state": "quiet", "source": "page", "once": False, "at_ms": ended}
    assert (record(tmp_path).read_bytes(), record(tmp_path).stat().st_mtime_ns) == stored
    assert taken == []
    assert KALSHI_ID not in stored[0].decode() and str(tmp_path) not in stored[0].decode()


def test_each_push_carries_the_capture_record(tmp_path, venues, monkeypatch):  # noqa: F811
    _scheduled(monkeypatch)
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    assert workstation.run()[0] == 200

    async def scenario():
        stream = _Stream(workstation.app, workstation.headers)
        assert await stream.status() == 200
        frame = await stream.frame()
        await stream.hang_up()
        return json.loads(frame.split(b"data: ", 1)[1])

    pushed = asyncio.run(asyncio.wait_for(scenario(), 30))
    assert pushed["capture"]["state"] == "recent" and pushed["capture"]["source"] == "page"


def test_each_push_reads_the_last_pass_while_run_data_is_shared(tmp_path, monkeypatch):
    from krellbot.api.operations_status import SharedStatus

    _scheduled(monkeypatch)
    state = _build_app(tmp_path).state.krellbot
    shared = SharedStatus()
    state.clock = lambda: 3610
    assert shared(state)["capture"] is None
    observation_summary.publish(tmp_path, {**TERMINAL, "at_ms": 3_610_500})
    state.clock = lambda: 3611
    again = shared(state)
    assert again["as_of_ms"] == 3_610_000  # the run data is shared
    recent = {key: value for key, value in TERMINAL.items() if key != "version"}
    assert again["capture"] == {**recent, "state": "recent", "at_ms": 3_610_500}
    state.clock = lambda: 3641
    later = shared(state)
    assert later["as_of_ms"] == 3_610_000
    assert later["capture"] == {"state": "quiet", "source": "terminal", "once": False, "at_ms": 3_610_500}


def test_a_terminal_pass_records_its_limits_counts_and_observation_age(tmp_path, venues, monkeypatch, capsys):  # noqa: F811
    transport = venues()
    watch(tmp_path)
    assert terminal(tmp_path, transport, monkeypatch, "--once", "--kalshi-reads", "4", "--polymarket-reads", "6") == 0
    printed = json.loads(capsys.readouterr().out)
    row = json.loads(record(tmp_path).read_bytes())
    age = printed["age"]
    assert row == {
        **TERMINAL,
        "at_ms": row["at_ms"],
        "once": True,
        "limits": {"kalshi": 4, "polymarket": 6},
        "checked": 2,
        "captured": printed["capture"]["captured"],
        "gaps": printed["capture"]["gaps"],
        "age": {key: age[key] for key in ("watched", "closed", "unknown", "shortfall", "p95_ms")},
    }


def test_an_offline_terminal_pass_records_only_that_it_captured_nothing(tmp_path, venues, monkeypatch, capsys):  # noqa: F811
    transport = venues()
    watch(tmp_path)
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert terminal(tmp_path, transport, monkeypatch, "--once", "--spot-budget", "3") == 0
    assert json.loads(capsys.readouterr().out) == {"runs": [], "offline": True}
    row = json.loads(record(tmp_path).read_bytes())
    assert (row["result"], row["once"], row["spot_budget"]) == ("offline", True, 3)
    assert not {"checked", "captured", "gaps", "due", "paused", "age"} & row.keys()
    assert transport.calls == []


@pytest.mark.parametrize(("error", "result"), [("BlockingIOError", "busy"), ("StoreError", "failed")])
def test_a_terminal_pass_whose_capture_failed_records_no_counts(error, result):
    report = {"runs": [], "failed": {}, "paused": ["kalshi"], "capture_error": error}
    row = observation_summary.record(report, source="terminal", at_ms=AT, limits=LIMITS, budget=BUDGET)
    assert row["result"] == result
    assert not {"checked", "captured", "gaps", "due", "paused", "age"} & row.keys()


def test_a_terminal_worker_that_cannot_start_a_pass_records_nothing(tmp_path, venues, monkeypatch, capsys):  # noqa: F811
    transport = venues()
    watch(tmp_path)
    with lock.TickLock(tmp_path, "observation-worker") as held:
        assert held
        assert terminal(tmp_path, transport, monkeypatch, "--once") == 1
    assert json.loads(capsys.readouterr().out)["error"] == "observation_worker_active"
    assert not record(tmp_path).exists()


def test_a_terminal_pass_that_fails_keeps_its_exit_code_and_output_and_records_nothing(
    tmp_path,
    venues,  # noqa: F811
    monkeypatch,
    capsys,
):
    def unreadable(self, **options):
        raise StoreError("The archive could not be read.")

    transport = venues()
    watch(tmp_path)
    monkeypatch.setattr(observation_scheduler.ObservationScheduler, "step", unreadable)
    assert terminal(tmp_path, transport, monkeypatch, "--once") == 1
    out = capsys.readouterr()
    assert json.loads(out.out) == {"error": "observation_pass_unavailable", "error_class": "StoreError"}
    assert out.err == ""
    assert not record(tmp_path).exists()


@pytest.mark.parametrize(
    ("held", "code"),
    [("observation-capture", "capture_busy"), (observation_scheduler.TERMINAL_ON_LOCK, "terminal_worker_active")],
)
def test_a_refused_page_pass_leaves_the_last_record_as_it_was(tmp_path, venues, monkeypatch, held, code):  # noqa: F811
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    assert workstation.run()[0] == 200
    stored = record(tmp_path).read_bytes()
    transport.ms += 15_000  # Every watch is due again.
    with lock.TickLock(tmp_path, held) as taken:
        assert taken
        refused, _, body = workstation.run()
    assert (refused, body["error"]["code"]) == (409, code)
    assert record(tmp_path).read_bytes() == stored


def test_a_record_dated_ahead_of_the_clock_reads_as_unknown_until_the_next_pass(tmp_path, venues, monkeypatch):  # noqa: F811
    _scheduled(monkeypatch)
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    assert workstation.run()[0] == 200
    ended = json.loads(record(tmp_path).read_bytes())["at_ms"]
    transport.ms = ended - 60_000  # The clock is set back a minute.
    assert status(workstation)["capture"] == {"state": "clock_error"}
    transport.ms = ended + 15_000  # Every watch is due again.
    assert workstation.run()[0] == 200
    again = status(workstation)["capture"]
    assert again["state"] == "recent" and again["at_ms"] > ended


DAMAGE = {
    "unknown field": {"market_id": KALSHI_ID},
    "count that is true": {"gaps": True},
    "version as a float": {"version": 1.0},
    "more captured than checked": {"captured": 3},
    "more checked than the budget": {"checked": 3},
    "venue paused twice": {"paused": ["kalshi", "kalshi"]},
    "unknown venue paused": {"paused": ["kraken"]},
    "single pass from the page": {"once": True},
    "spot books from the page": {"spot_budget": 1},
    "age from the page": {"age": {"watched": 2, "closed": 0, "unknown": 0, "shortfall": 0, "p95_ms": 900}},
    "unknown result": {"result": "running"},
    "unknown collector": {"source": "tick"},
    "no request limit": {"limits": {"kalshi": 0, "polymarket": 10}},
    # A whole number no page can show exactly, and more watches than any watchlist holds.
    "count past any watchlist": {"due": 10**30},
}


@pytest.mark.parametrize("case", ["oversize", "not JSON", "duplicate field", "missing count", *DAMAGE])
def test_a_damaged_record_reads_as_unknown_and_leaves_the_rest_of_operations(tmp_path, venues, monkeypatch, case):  # noqa: F811
    _scheduled(monkeypatch)
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    assert workstation.run()[0] == 200
    good = status(workstation)
    row = json.loads(record(tmp_path).read_bytes())
    if case == "oversize":
        raw = json.dumps(row).encode().ljust(observation_summary.MAX_BYTES + 1)
    elif case == "not JSON":
        raw = b"{" + KALSHI_ID.encode()
    elif case == "duplicate field":
        raw = json.dumps(row)[:-1].encode() + b', "due": 0}'
    elif case == "missing count":
        raw = json.dumps({key: value for key, value in row.items() if key != "due"}).encode()
    else:
        raw = json.dumps({**row, **DAMAGE[case]}).encode()
    record(tmp_path).write_bytes(raw)
    data = status(workstation)
    assert data["capture"] is None
    assert {key: value for key, value in data.items() if key != "capture"} == {
        key: value for key, value in good.items() if key != "capture"
    }
    assert KALSHI_ID not in json.dumps(data)


@pytest.mark.parametrize(
    "kind",
    [
        "directory",
        pytest.param("named pipe", marks=pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX only")),
        pytest.param("link to a named pipe", marks=pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX only")),
    ],
)
def test_a_record_that_is_not_a_plain_file_reads_as_unknown_without_holding_up_operations(
    tmp_path,
    venues,  # noqa: F811
    monkeypatch,
    kind,
):
    """Nothing writes to a pipe there, so a read that waited for one would hold up every push of every tab."""
    _scheduled(monkeypatch)
    workstation = page(tmp_path, venues())
    assert status(workstation)["capture"] is None  # A first read, so the one timed below is warm.
    record(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    pipe = tmp_path / "pipe" if kind == "link to a named pipe" else record(tmp_path)
    if kind == "directory":
        record(tmp_path).mkdir()
    else:
        os.mkfifo(pipe)
    if pipe != record(tmp_path):
        os.symlink(pipe, record(tmp_path))
    read = []
    reader = threading.Thread(target=lambda: read.append(status(workstation)), daemon=True)
    reader.start()
    reader.join(10)
    held = reader.is_alive()
    for _ in range(100):  # Let a read that waits for a writer go, so this test always ends.
        if not reader.is_alive():
            break
        try:
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass
        reader.join(0.1)
    assert not held
    assert read[0]["capture"] is None and read[0]["schedule"]["enabled"] is True


def _age(**change):
    return {"watched": 20, "closed": 0, "unknown": 0, "shortfall": 0, "p95_ms": 1_000, **change}


@pytest.mark.parametrize(
    ("age", "shown"),
    [
        (_age(), True),
        # One of 20 at or over 30 seconds still leaves the 95th percentile, the 19th age, under it.
        (_age(shortfall=1, p95_ms=29_999), True),
        (_age(shortfall=2, p95_ms=30_000), True),
        (_age(shortfall=1, p95_ms=30_000), False),
        (_age(shortfall=2, p95_ms=29_999), False),
        # A market with no usable observation leaves no percentile, never a zero.
        (_age(unknown=1, shortfall=1, p95_ms=None), True),
        (_age(unknown=1, shortfall=1, p95_ms=0), False),
        (_age(unknown=1, shortfall=0, p95_ms=None), False),
        # Closed markets leave the count: with two of 20 closed, one of the 18 open at 30 seconds is the p95.
        (_age(closed=2, shortfall=1, p95_ms=30_000), True),
        (_age(closed=2, shortfall=1, p95_ms=29_999), False),
        (_age(closed=20, p95_ms=None), True),
        (_age(closed=20, p95_ms=0), False),
        (_age(closed=15, unknown=6, shortfall=6, p95_ms=None), False),
    ],
)
def test_only_a_consistent_observation_age_is_recorded_or_read(tmp_path, age, shown):
    capture = {
        "attempts": {"kalshi": 1, "polymarket": 0},
        "captured": 1,
        "gaps": 0,
        "backlog": {"kalshi": 0, "polymarket": 0},
    }
    report = {"runs": [], "paused": [], "capture": capture}
    row = observation_summary.record(
        {**report, "age": {**age, "ages_ms": []}}, source="terminal", at_ms=AT, limits=LIMITS, budget=BUDGET
    )
    assert (row is not None) is shown
    record(tmp_path).parent.mkdir(parents=True)
    record(tmp_path).write_text(json.dumps({**TERMINAL, "age": age}), encoding="utf-8")
    read = observation_summary.read(tmp_path, clock_ms=lambda: AT + 1)
    assert (read is not None) is shown
    assert read is None or read["age"] == age


@pytest.mark.parametrize("error", [OSError(28, "No space left on device"), PermissionError(13, "in use")])
def test_a_summary_that_cannot_be_written_never_fails_or_repeats_a_pass(
    tmp_path,
    venues,  # noqa: F811
    monkeypatch,
    capsys,
    caplog,
    error,
):
    caplog.set_level(logging.DEBUG)
    transport = venues()
    watch(tmp_path / "written")
    _, _, written = page(tmp_path / "written", transport).run()
    asked = len(transport.calls)

    def refused(path, data, mode=0o600):
        raise error

    monkeypatch.setattr(observation_summary, "atomic_write", refused)
    transport = venues()
    watch(tmp_path / "page")
    code, _, body = page(tmp_path / "page", transport).run()
    assert (code, body) == (200, written)
    assert len(transport.calls) == asked and not record(tmp_path / "page").exists()

    passes = []
    step = observation_scheduler.ObservationScheduler.step
    monkeypatch.setattr(
        observation_scheduler.ObservationScheduler, "step", lambda *a, **k: passes.append(1) or step(*a, **k)
    )
    transport = venues()
    watch(tmp_path / "terminal")
    assert terminal(tmp_path / "terminal", transport, monkeypatch, "--once") == 0
    out = capsys.readouterr()
    assert (len(out.out.splitlines()), out.err) == (1, "")
    assert json.loads(out.out)["capture"]["captured"] == written["captured"]
    assert passes == [1] and not record(tmp_path / "terminal").exists()
    assert [r for r in caplog.records if r.name.startswith("krellbot")] == []


def test_a_page_pass_answers_before_its_summary_is_written(tmp_path, venues, monkeypatch):  # noqa: F811
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    order = []
    write = observation_summary.atomic_write

    def noted(path, data, mode=0o600):
        order.append("summary written")
        write(path, data, mode)

    monkeypatch.setattr(observation_summary, "atomic_write", noted)
    headers = [*workstation.headers, ("Content-Length", "2"), ("Content-Type", "application/json")]
    asked = []

    async def receive():
        if asked:
            return {"type": "http.disconnect"}
        asked.append(1)
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            order.append(message["status"])
        elif message["type"] == "http.response.body" and not message.get("more_body"):
            order.append("answered")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": PASS,
        "raw_path": PASS.encode(),
        "query_string": b"",
        "server": ("127.0.0.1", 0),
        "client": ("127.0.0.1", 12345),
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers],
        "root_path": "",
    }
    asyncio.run(workstation.app(scope, receive, send))
    assert order == [200, "answered", "summary written"]
    assert record(tmp_path).exists()


def test_the_terminal_worker_writes_each_record_itself_once_the_pass_is_printed(tmp_path, venues, monkeypatch, capsys):  # noqa: F811
    """One small write per pass, on the worker's own thread, after its report and before the next pass."""
    transport = venues()
    watch(tmp_path)
    events = []
    scheduler = observation_scheduler.ObservationScheduler
    step, serve, write = scheduler.step, scheduler.serve, observation_summary.atomic_write

    def passing(self, **options):
        events.append("pass")
        return step(self, **options)

    def waiting(seconds):
        events.append("wait")
        return events.count("wait") == 2

    def written(path, data, mode=0o600):
        printed = capsys.readouterr().out.splitlines()
        events.append(("write", threading.current_thread() is threading.main_thread(), len(printed)))
        write(path, data, mode)

    monkeypatch.setattr(scheduler, "step", passing)
    monkeypatch.setattr(scheduler, "serve", lambda self, *, wait, **options: serve(self, wait=waiting, **options))
    monkeypatch.setattr(observation_summary, "atomic_write", written)
    assert terminal(tmp_path, transport, monkeypatch) == 0
    # Each write follows the one report line its pass printed, and nothing is printed after the last.
    assert events == ["pass", ("write", True, 1), "wait", "pass", ("write", True, 1), "wait"]
    assert capsys.readouterr().out == ""
    assert json.loads(record(tmp_path).read_bytes())["once"] is False


def test_a_terminal_pass_drops_its_record_while_another_write_holds_the_lock(tmp_path, venues, monkeypatch, capsys):  # noqa: F811
    transport = venues()
    watch(tmp_path)
    with lock.TickLock(tmp_path, "observation-summary") as held:
        assert held
        assert terminal(tmp_path, transport, monkeypatch, "--once") == 0
    out = capsys.readouterr()
    assert (len(out.out.splitlines()), out.err) == (1, "")
    assert json.loads(out.out)["capture"]["captured"] == 2
    assert not record(tmp_path).exists()


def test_the_capture_record_never_reads_the_sealed_forecast_split(tmp_path, venues, monkeypatch, capsys):  # noqa: F811
    """Capture may read the split to record a move. Recording, writing or reading the summary never does."""
    _scheduled(monkeypatch)
    inside, reads = [], []
    holdout = watch_recording._holdout

    def spy(home):
        if inside:
            reads.append(home)
        return holdout(home)

    def watched(step):
        def run(*args, **kwargs):
            inside.append(step)
            try:
                return original[step](*args, **kwargs)
            finally:
                inside.pop()

        return run

    original = {step: getattr(observation_summary, step) for step in ("record", "publish", "read")}
    monkeypatch.setattr(watch_recording, "_holdout", spy)
    for step in original:
        monkeypatch.setattr(observation_summary, step, watched(step))
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    code, _, body = workstation.run()
    assert code == 200
    data = status(workstation)["capture"]
    # Every watch counts alike, and no market is named.
    assert (data["checked"], data["captured"]) == (len(KEYS), body["captured"])
    transport.ms += 15_000
    assert terminal(tmp_path, transport, monkeypatch, "--once") == 0
    capsys.readouterr()
    assert status(workstation)["capture"]["source"] == "terminal"
    assert reads == []
