"""Use controlled provider timestamps. These gates never establish a real-market latency."""

import json
import math

import pytest

from krellbot import paths
from krellbot.application import observation_scheduler
from krellbot.application.capture import observation_age
from krellbot.application.observation_scheduler import ObservationScheduler, RequestWindow
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.public_http import PredictionReadError
from tests.test_observation_capture import NOW, sample, watch

pytest_plugins = ["tests.test_prediction_run_recovery"]


@pytest.mark.parametrize("rate_limited", [True, False])
def test_repeated_outage_backs_off_across_restart_and_recovers(tmp_path, rate_limited):
    clock = NOW
    attempts = []

    class Source:
        def get_json(self, url):
            attempts.append(clock)
            if len(attempts) == 1 and rate_limited:
                raise PredictionReadError(429, "rate", "private", retry_after=7)
            if len(attempts) < 3:
                raise ConnectionError("private")
            return "restored"

    def client():
        return RequestWindow(tmp_path, "kalshi", Source(), limit=10, clock_ms=lambda: clock)

    with pytest.raises((PredictionReadError, ConnectionError)):
        client().get_json("request")
    clock -= 1000
    assert client().paused()
    delay = 7000 if rate_limited else 1000
    clock = NOW + delay - 1
    with pytest.raises(PredictionReadError):
        client().get_json("early")
    assert attempts == [NOW]
    clock += 1
    with pytest.raises(ConnectionError):
        client().get_json("second")
    clock += 1999
    assert client().paused()
    clock += 1
    assert client().get_json("third") == "restored"
    assert len(attempts) == 3


@pytest.mark.parametrize("count", [10, 40])
def test_ten_market_age_gate_and_visible_overload(tmp_path, count):
    watch(tmp_path, count)
    clock = NOW

    class Worker(ObservationScheduler):
        def _capture(self, home, provider, market):
            return sample(market, clock - 250)

    ages = []
    reports = []
    for n in range(90):
        clock = NOW + 1000 * n
        worker = Worker(tmp_path, clock_ms=lambda clock=clock: clock)
        summary = worker.step()
        coverage = summary["age"]
        assert coverage["watched"] == count
        if n < 9:
            assert coverage["unknown"] == count - n - 1 and coverage["p95_ms"] is None
        elif count == 10:
            assert coverage["unknown"] == 0 and coverage["shortfall"] == 0
            ages.extend(coverage["ages_ms"])
        reports.append(coverage)
    if count == 10:
        assert len(ages) == 810
        assert sorted(ages)[math.ceil(0.95 * len(ages)) - 1] < 30_000
        assert max(row["p95_ms"] for row in reports[9:]) < 30_000
    else:
        assert reports[-1]["p95_ms"] >= 30_000 and reports[-1]["shortfall"] == 10


@pytest.mark.parametrize("stamp", [NOW + 1000, NOW - 60_001])
def test_future_or_expired_book_cannot_confirm_a_fill_or_a_fresh_capture(tmp_path, fixture, stamp, monkeypatch):
    svc, clock, client, config = fixture
    svc.command("arm", config)
    original = client.get_book

    def skew(key):
        return {**original(key), "observed_at_ms": clock.ms + stamp - NOW}

    monkeypatch.setattr(client, "get_book", skew)
    result = svc.command("tick", {"run_id": "forecast", "request_id": "skew"})
    assert result["last_decision"]["reason"] == "stale_book" and not result["account"]["orders"]
    watch(tmp_path)

    class Worker(ObservationScheduler):
        def _capture(self, home, provider, market):
            row = sample(market, NOW)
            row["observations"][0]["book"]["observed_at_ms"] = stamp
            return row

    report = Worker(tmp_path, clock_ms=lambda: NOW).step(check_budgets={})
    assert report["age"]["unknown"] == 1 and report["age"]["shortfall"] == 1
    # A future book is refused. An old one is kept but counts as unknown above.
    assert report["capture"]["gaps"] == (1 if stamp > NOW else 0)


@pytest.mark.parametrize("status", [429, 503])
def test_loss_of_later_book_records_refusal_without_cash_or_order(tmp_path, fixture, status, monkeypatch):
    svc, _, client, config = fixture
    svc.command("arm", config)
    read = client.get_book
    calls = []

    def drop_second_book(market):
        calls.append(market)
        if len(calls) == 2:
            raise PredictionReadError(status, "later_depth_missing", "unavailable")
        return read(market)

    monkeypatch.setattr(client, "get_book", drop_second_book)
    run = svc.command("tick", {"run_id": "forecast", "request_id": "outage"})
    assert len(calls) == 2
    assert run["last_decision"]["status"] == "refused"
    assert run["last_decision"]["reason"] == "later_depth_missing"
    assert not run["account"]["orders"] and not run["account"]["positions"]
    assert run["account"]["cash"] == "10"


@pytest.mark.parametrize("payload", [{}, {"observations": [{}]}, sample("KX-WRONG", NOW)])
def test_corrupt_latest_sample_is_visible_as_unknown(tmp_path, payload):
    from krellbot.application.observation_store import ObservationStore

    watch(tmp_path)
    store = ObservationStore(tmp_path)
    assert store.append(
        "kalshi", "KX-0", sample=payload, observed_ms=NOW, next_due_ms=NOW + 10_000, expires_ms=None, rules_digest=None
    )
    result = ObservationScheduler(tmp_path, clock_ms=lambda: NOW).step()
    assert result["age"]["unknown"] == result["age"]["shortfall"] == 1
    assert result["age"]["p95_ms"] is None


class Replies:
    """Each request takes the next reply. An exception is raised."""

    def __init__(self, *replies):
        self.replies, self.urls = list(replies), []

    def get_json(self, url):
        self.urls.append(url)
        reply = self.replies.pop(0) if self.replies else "ok"
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def get_json_with_metadata(self, url):
        return self.get_json(url), None


def pause_record(home, provider="kalshi"):
    return home / "run" / f"observation-backoff-{provider}.json"


@pytest.mark.parametrize(
    ("error", "pauses"),
    [
        (PredictionReadError(429, "prediction_rate_limited", "busy"), True),
        (PredictionReadError(502, "prediction_upstream_error", "failed"), True),
        (PredictionReadError(503, "prediction_unavailable", "down"), True),
        (TimeoutError(), True),
        (PredictionReadError(404, "prediction_not_found", "gone"), False),
        (PredictionReadError(502, "prediction_bad_response", "garbled"), False),
        (ValueError("Invalid prediction provider endpoint"), False),
    ],
    ids=["rate-limit", "provider-error", "unavailable", "timeout", "missing-market", "malformed", "own-refusal"],
)
def test_only_rate_limits_provider_errors_and_transport_failures_pause_a_provider(tmp_path, error, pauses):
    window = RequestWindow(tmp_path, "kalshi", Replies(error), limit=10, clock_ms=lambda: NOW)
    with pytest.raises(type(error)):
        window.get_json("first")
    assert window.paused() is pauses
    if not pauses:
        assert window.get_json("next") == "ok" and not pause_record(tmp_path).exists()


def test_our_own_request_waits_never_pause_a_provider(tmp_path):
    waits = []
    window = RequestWindow(tmp_path, "kalshi", Replies(), limit=1, clock_ms=lambda: NOW, sleep=waits.append)
    assert window.get_json("first") == "ok"
    with pytest.raises(PredictionReadError) as refused:
        window.get_json("second")
    assert refused.value.code == "local_read_budget" and waits == [1.0, 1.0]
    assert not window.paused() and not pause_record(tmp_path).exists()


def test_a_provider_pause_doubles_to_64_seconds_honours_retry_after_and_resets_after_success(tmp_path):
    clock = NOW
    source = Replies()
    window = RequestWindow(tmp_path, "kalshi", source, limit=10, clock_ms=lambda: clock)

    def fail(error):
        """Return the pause one failure starts, then wait it out."""
        nonlocal clock
        source.replies.append(error)
        with pytest.raises(type(error)):
            window.get_json("request")
        until = json.loads(pause_record(tmp_path).read_bytes())[1]
        pause, clock = until - clock, until
        return pause

    down = PredictionReadError(503, "prediction_unavailable", "down")
    assert [fail(down) for _ in range(8)] == [1000, 2000, 4000, 8000, 16000, 32000, 64000, 64000]
    assert fail(PredictionReadError(429, "prediction_rate_limited", "busy", retry_after=3600)) == 64000
    # A missing market neither extends nor resets the count of failures in a row.
    source.replies.append(PredictionReadError(404, "prediction_not_found", "gone"))
    with pytest.raises(PredictionReadError):
        window.get_json("request")
    assert json.loads(pause_record(tmp_path).read_bytes()) == [9, clock]
    assert window.get_json("request") == "ok" and not pause_record(tmp_path).exists()
    assert fail(PredictionReadError(429, "prediction_rate_limited", "busy", retry_after=7)) == 7000
    assert fail(down) == 2000


def test_a_short_provider_pause_is_waited_out_and_a_long_one_refused_at_once(tmp_path):
    clock = NOW
    waits = []

    def wait(seconds):
        nonlocal clock
        waits.append(seconds)
        clock += round(seconds * 1000)

    source = Replies(TimeoutError())
    window = RequestWindow(tmp_path, "kalshi", source, limit=10, clock_ms=lambda: clock, sleep=wait)
    with pytest.raises(TimeoutError):
        window.get_json("fails")
    assert window.get_json("waits") == "ok" and waits == [1.0]
    held = [5, clock + 32_000]
    pause_record(tmp_path).write_text(json.dumps(held))
    with pytest.raises(PredictionReadError) as refused:
        window.get_json("refused")
    assert refused.value.code == "provider_backoff" and waits == [1.0]
    # Our own refusal never extends the pause.
    assert json.loads(pause_record(tmp_path).read_bytes()) == held
    assert source.urls == ["fails", "waits"]


@pytest.mark.parametrize(
    ("content", "pause"),
    [
        (b"", 1000),
        (b"[1", 1000),
        (b"{}", 1000),
        (b'"ab"', 1000),
        (b"[1, -5]", 1000),
        (b"[true, 5]", 1000),
        (b"[1, 2, 3]", 1000),
        (b"[" * 100_000, 1000),
        (json.dumps([2, NOW + 3_600_000]).encode(), 64_000),
    ],
    ids=["empty", "cut", "object", "text", "negative", "boolean", "three", "long", "clock-stepped-back"],
)
def test_an_unreadable_or_far_future_pause_is_bounded_and_rewritten(tmp_path, content, pause):
    clock = NOW
    pause_record(tmp_path).parent.mkdir()
    pause_record(tmp_path).write_bytes(content)
    window = RequestWindow(tmp_path, "kalshi", Replies(), limit=10, clock_ms=lambda: clock)
    other = RequestWindow(tmp_path, "polymarket", Replies(), limit=10, clock_ms=lambda: clock)
    assert window.paused() and not other.paused() and other.get_json("other") == "ok"
    assert json.loads(pause_record(tmp_path).read_bytes())[1] == NOW + pause
    clock += pause - 1
    assert window.paused()
    clock += 1
    assert not window.paused() and window.get_json("after") == "ok"


def test_a_scanner_holding_the_pause_record_never_costs_a_reply_or_the_pass(tmp_path, monkeypatch):
    clock = NOW
    write = paths.atomic_write

    def held_write(path, data, *args):
        if path.name.startswith("observation-backoff"):
            raise PermissionError("A scanner holds the file.")
        return write(path, data, *args)

    class HeldRecord(type(tmp_path)):
        def unlink(self, missing_ok=False):
            raise PermissionError("A scanner holds the file.")

    source = Replies(TimeoutError(), "kept")
    window = RequestWindow(tmp_path, "kalshi", source, limit=10, clock_ms=lambda: clock)
    monkeypatch.setattr(paths, "atomic_write", held_write)
    # The provider's error is reported, not the file error. The pause it could not save is skipped.
    with pytest.raises(TimeoutError):
        window.get_json("fails")
    assert not window.paused()
    monkeypatch.setattr(paths, "atomic_write", write)
    pause_record(tmp_path).write_text(json.dumps([3, clock]))
    window.backoff = HeldRecord(window.backoff)
    assert window.get_json("succeeds") == "kept" and pause_record(tmp_path).exists()
    # A record the scanner holds open for reading pauses one second, not the whole pass.
    real_open = open

    def held_open(path, *args):
        if str(path).endswith("observation-backoff-kalshi.json"):
            raise PermissionError("A scanner holds the file.")
        return real_open(path, *args)

    monkeypatch.setattr(observation_scheduler, "open", held_open, raising=False)
    assert window.paused()
    clock += 1000
    monkeypatch.setattr(observation_scheduler, "open", real_open, raising=False)
    assert not window.paused() and window.get_json("after") == "ok"


def hold_pause_records(monkeypatch):
    """A pause record can still be read, but not replaced."""
    write = paths.atomic_write

    def held_write(path, data, *args):
        if path.name.startswith("observation-backoff"):
            raise PermissionError("The file cannot be replaced.")
        return write(path, data, *args)

    monkeypatch.setattr(paths, "atomic_write", held_write)


@pytest.mark.parametrize("record", ["directory", "held far future"])
def test_a_pause_record_that_cannot_be_replaced_never_holds_the_provider(tmp_path, monkeypatch, record):
    if record == "directory":
        pause_record(tmp_path).mkdir(parents=True)  # It can be neither read nor replaced.
    else:
        pause_record(tmp_path).parent.mkdir()
        pause_record(tmp_path).write_text(json.dumps([2, NOW + 3_600_000]))  # Left by a clock step back.
        hold_pause_records(monkeypatch)
    source = Replies(TimeoutError())
    window = RequestWindow(tmp_path, "kalshi", source, limit=10, clock_ms=lambda: NOW)
    assert not window.paused()
    with pytest.raises(TimeoutError):
        window.get_json("fails")
    # The failure's pause cannot be saved either, so the provider keeps working.
    assert not window.paused() and window.get_json("works") == "ok"
    assert source.urls == ["fails", "works"]
    # The success removes a record it can remove. A directory stays and holds nothing.
    assert pause_record(tmp_path).exists() is (record == "directory")


def test_a_full_pause_holds_while_a_scanner_holds_its_record(tmp_path, monkeypatch):
    clock = NOW
    pause_record(tmp_path).parent.mkdir()
    pause_record(tmp_path).write_text(json.dumps([6, NOW + 64_000]))  # Six failures in a row, just now.
    hold_pause_records(monkeypatch)
    window = RequestWindow(tmp_path, "kalshi", Replies(), limit=10, clock_ms=lambda: clock)
    # A pause within 64 seconds is never rewritten, so a held record cannot end it early.
    assert window.paused()
    clock += 64_000
    assert not window.paused()


def test_a_paused_provider_starts_no_check_or_capture_while_the_other_goes_on(tmp_path, fixture):
    svc, clock, _, config = fixture
    svc.command("arm", config)
    watch(tmp_path)
    change_watchlist(tmp_path, {"action": "save", "provider": "polymarket", "market_id": "12345", "title": "Q"})
    pause_record(tmp_path).parent.mkdir(exist_ok=True)
    pause_record(tmp_path).write_text(json.dumps([4, clock() + 16_000]))
    read = []

    class Worker(ObservationScheduler):
        def _capture(self, home, provider, market):
            read.append(provider)
            return sample(market, clock())

    worker = Worker(tmp_path, providers=svc.providers, clock_ms=clock)
    report = worker.step()
    assert report["paused"] == ["kalshi"] and report["runs"] == [] and report["failed"] == {}
    assert read == ["polymarket"] and report["capture"]["attempts"] == {"kalshi": 0, "polymarket": 1}
    # The due check waits for the pause to end instead of recording a refusal.
    assert svc.status()["runs"][0]["last_decision"] is None
    clock.ms += 16_000
    report = worker.step()
    assert report["paused"] == [] and report["runs"] == ["forecast"]
    assert report["capture"]["attempts"] == {"kalshi": 1, "polymarket": 1}


def record(store, key, payload, observed):
    times = {"observed_ms": observed, "next_due_ms": observed + 15_000, "expires_ms": None}
    assert store.append("kalshi", key, sample=payload, rules_digest=None, **times)


def test_age_uses_the_older_timestamp_and_counts_unproven_coverage_as_unknown(tmp_path):
    names = ["KX-A", "KX-B", "KX-C", "KX-D", "KX-E", "KX-F", "KX-G", "KX-H", "KX-I"]
    watch(tmp_path, names=names)
    store = ObservationStore(tmp_path)
    at = NOW - 2000
    old_book = sample("KX-A", at)
    old_book["observations"][0]["book"]["observed_at_ms"] = NOW - 9000
    record(store, "KX-A", old_book, at)
    record(store, "KX-B", sample("KX-B", at, observed_at_ms=NOW - 5000), at)
    no_book = sample("KX-C", at)
    no_book["observations"][0]["book"] = None
    record(store, "KX-C", no_book, at)
    stale = sample("KX-D", at)
    stale["observations"][0]["book"]["observed_at_ms"] = at - 60_001
    record(store, "KX-D", stale, at)
    limit = sample("KX-I", at)
    limit["observations"][0]["book"]["observed_at_ms"] = at - 60_000
    record(store, "KX-I", limit, at)
    record(store, "KX-E", sample("KX-E", at), at + 1)
    future = sample("KX-F", NOW + 1000, observed_at_ms=NOW - 1000)
    future["observations"][0]["book"]["observed_at_ms"] = NOW - 1000
    record(store, "KX-F", future, NOW + 1000)
    record(store, "KX-G", sample("KX-G", at, finalized=True), at)
    record(store, "KX-H", sample("KX-H", at, lifecycle="closed", provider_status="closed"), at)
    age = observation_age(tmp_path, store, NOW)
    assert age == {
        "watched": 9,
        "closed": 2,
        "ages_ms": [5000, 9000, 62_000],
        "unknown": 4,
        "p95_ms": None,
        "shortfall": 5,
    }


def test_age_p95_is_the_nearest_rank_and_thirty_seconds_misses_the_target(tmp_path):
    names = [f"KX-{n}" for n in range(21)]
    watch(tmp_path, names=names)
    store = ObservationStore(tmp_path)
    for n, key in enumerate(names[:20]):
        record(store, key, sample(key, NOW, observed_at_ms=NOW - 1000 * (n + 1)), NOW)
    record(store, names[20], sample(names[20], NOW, finalized=True), NOW)
    # A settled market leaves the denominator, so the p95 of the other twenty can show.
    age = observation_age(tmp_path, store, NOW)
    assert (age["closed"], age["unknown"], age["p95_ms"], age["shortfall"]) == (1, 0, 19_000, 0)
    later = observation_age(tmp_path, store, NOW + 10_000)
    assert max(later["ages_ms"]) == 30_000
    assert (later["p95_ms"], later["shortfall"]) == (29_000, 1)
