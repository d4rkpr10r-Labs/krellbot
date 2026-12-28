"""The watched-market age report counts a recording only when it is verifiably that market's own (ADR 1172).

Every recording here is synthetic or comes from a fake transport. Nothing reaches a provider.
"""

import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from krellbot.application import capture as capture_module
from krellbot.application import observation_store
from krellbot.application.capture import CaptureService, capture_coverage, observation_age
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.fees import WAIVER_MODEL
from krellbot.predictions.recording_stream import MAX_TOKEN
from krellbot.predictions.replay import capture
from tests.test_observation_capture import NOW, api, sample
from tests.test_polymarket_public_binary_markets import Transport


def _watch(home, provider, market):
    change_watchlist(home, {"action": "save", "provider": provider, "market_id": market, "title": "Watched contract"})


def _polymarket(home, monkeypatch, version="v1"):
    """A public Polymarket capture read through the fake transport, as a capture pass reads one."""
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    fake = Transport()
    if version == "v2":
        fake.row.update(version="v2", positionIds=fake.row.pop("clobTokenIds"))
    return capture(home, "polymarket", "123", transport=fake)


def _store(home, data, *, timeout=5.0):
    """Archive a capture unchecked, as an earlier version, a restored archive or another writer could have."""
    observed = data["observations"][0]["captured_at_ms"]
    return ObservationStore(home, timeout=timeout).append(
        data["provider"],
        data["market_id"],
        sample=data,
        observed_ms=observed,
        next_due_ms=observed + 15_000,
        expires_ms=None,
        rules_digest=None,
    )


def _verified(home):
    return {(row["provider"], row["market_id"]): row["latest"]["verified"] for row in capture_coverage(home)["items"]}


@pytest.fixture(
    params=[
        "missing_format",
        "missing_source",
        "unsupported_version",
        "other_provider_source",
        "extra_field",
        "two_observations",
        "missing_identity",
        "duplicate_tokens",
        "wrong_market",
        "invalid_condition",
        "overflow",
        "book_mismatch",
    ]
)
def malformed(tmp_path, monkeypatch, request):
    fault = request.param
    record = sample("KX-0", NOW)
    if fault in ("missing_format", "missing_source"):
        del record[fault.removeprefix("missing_")]
    elif fault == "unsupported_version":
        record["format"] = "krellbot.prediction-recording.v999"
    elif fault == "other_provider_source":
        record["source"] = "Polymarket public data"
    elif fault == "extra_field":
        record["unknown"] = True
    elif fault == "two_observations":
        record["observations"].append(json.loads(json.dumps(record["observations"][0])))
    else:
        record = _polymarket(tmp_path, monkeypatch)
        frame = record["observations"][0]
        if fault == "book_mismatch":
            frame["book"]["instrument"]["yes_asset_id"] = "77"
        else:
            # An invalid mapping can agree byte for byte on market and book.
            for row in (frame, frame["book"]):
                identity = row["instrument"]
                if fault == "missing_identity":
                    row["instrument"] = None
                elif fault == "duplicate_tokens":
                    identity["yes_asset_id"] = identity["no_asset_id"]
                elif fault == "wrong_market":
                    identity["market_id"] = "777"
                elif fault == "invalid_condition":
                    identity["condition_id"] = "0x123"
                elif fault == "overflow":
                    identity["no_asset_id"] = str(2**256)
    return record


def test_an_unverifiable_read_that_a_capture_pass_keeps_never_counts_as_fresh(tmp_path, malformed):
    provider, market = malformed["provider"], malformed["market_id"]
    _watch(tmp_path, provider, market)
    service = CaptureService(tmp_path, reader=lambda *_: malformed, clock_ms=lambda: NOW)
    result = service.run_once({provider: 1})
    # A capture keeps what it read, as an observation or as a failed read, and the report reads either as unknown.
    assert result["attempts"][provider] == result["captured"] + result["gaps"] == 1
    assert observation_age(tmp_path, service.store, NOW)["unknown"] == 1
    assert _verified(tmp_path) == {(provider, market): False}
    assert not (tmp_path / "ops.sqlite").exists()


def test_an_unverifiable_latest_recording_reads_unknown_and_never_falls_back(tmp_path, malformed, monkeypatch):
    provider, market = malformed["provider"], malformed["market_id"]
    _watch(tmp_path, provider, market)
    _watch(tmp_path, "kalshi", "KX-1")
    previous = _polymarket(tmp_path, monkeypatch) if provider == "polymarket" else sample(market, NOW)
    frame = previous["observations"][0]
    frame["captured_at_ms"] = frame["market"]["observed_at_ms"] = frame["book"]["observed_at_ms"] = NOW - 1
    for data in (previous, sample("KX-1", NOW - 500), malformed):
        assert _store(tmp_path, data)
    reopened = ObservationStore(tmp_path, read_only=True)
    assert observation_age(tmp_path, reopened, NOW) == {
        "watched": 2,
        "closed": 0,
        "ages_ms": [500],
        "unknown": 1,
        "p95_ms": None,
        "shortfall": 1,
    }
    # History keeps both rows, and the older valid one never stands in for the latest.
    assert [row["sample"] for row in reopened.history(provider, market)] == [previous, malformed]
    assert _verified(tmp_path) == {(provider, market): False, ("kalshi", "KX-1"): True}


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_older_capture_formats_keep_their_age_after_restart(tmp_path, monkeypatch, version):
    december = sample("KX-1", NOW - 200)
    december["observations"][0]["fees"] = {"fee_type": "quadratic", "multiplier": "1", "model_version": WAIVER_MODEL}
    records = {
        # Kalshi fees recorded before fee models were versioned, the December fee model, and a settled market,
        # which has neither book nor fees. Polymarket with either protocol version's token mapping.
        ("kalshi", "KX-0"): sample("KX-0", NOW - 400),
        ("kalshi", "KX-1"): december,
        ("kalshi", "KX-2"): sample("KX-2", NOW - 100, finalized=True),
        ("polymarket", "123"): _polymarket(tmp_path, monkeypatch, version),
    }
    for provider, market in records:
        _watch(tmp_path, provider, market)
    service = CaptureService(
        tmp_path, reader=lambda _, provider, market: records[provider, market], clock_ms=lambda: NOW
    )
    assert service.run_once({"kalshi": 3, "polymarket": 1})["captured"] == 4
    reopened = CaptureService(tmp_path)
    assert observation_age(tmp_path, reopened.store, NOW) == {
        "watched": 4,
        "closed": 1,
        "ages_ms": [200, 300, 400],
        "unknown": 0,
        "p95_ms": 400,
        "shortfall": 0,
    }
    assert set(_verified(tmp_path).values()) == {True}
    for (provider, market), record in records.items():
        assert reopened.recording(provider, market) == record


def test_damaged_oversized_and_foreign_rows_read_unknown_for_their_own_market_only(tmp_path, monkeypatch):
    names = ["KX-GOOD", "KX-UTF8", "KX-CUT", "KX-HUGE", "KX-V2", "KX-SPOT", "KX-OTHER", "KX-TIME"]
    for name in names:
        _watch(tmp_path, "kalshi", name)
        assert _store(tmp_path, sample(name, NOW - 1000))
    spot = {"venue": "kraken", "pair": "XBTUSD", "observed_at_ms": NOW - 1000, "bids": [], "asks": []}
    damage = {
        "KX-UTF8": ("CAST(x'ff' AS TEXT)", ()),
        "KX-CUT": ("substr(sample, 1, length(sample) - 1)", ()),
        # Still a valid capture once parsed, so only the size bound can keep it out.
        "KX-HUGE": ("sample || printf('%*s', ?, '')", (MAX_TOKEN,)),
        "KX-V2": ("replace(sample, 'prediction-recording.v1', 'prediction-recording.v2')", ()),
        "KX-SPOT": ("?", (json.dumps(spot),)),
        "KX-OTHER": ("?", (json.dumps(sample("KX-GOOD", NOW - 1000)),)),
        # The market's own capture, but taken at another time than the row that holds it.
        "KX-TIME": ("?", (json.dumps(sample("KX-TIME", NOW - 2000)),)),
    }
    with closing(sqlite3.connect(ObservationStore(tmp_path).path)) as db, db:
        for name, (value, args) in damage.items():
            db.execute("UPDATE observation_v1 SET sample=" + value + " WHERE market_id=?", (*args, name))
    parsed = []

    def loads(text):
        parsed.append(len(text))
        return json.loads(text)

    monkeypatch.setattr(observation_store, "json", SimpleNamespace(loads=loads, dumps=json.dumps))
    assert observation_age(tmp_path, ObservationStore(tmp_path, read_only=True), NOW) == {
        "watched": 8,
        "closed": 0,
        "ages_ms": [1000],
        "unknown": 7,
        "p95_ms": None,
        "shortfall": 7,
    }
    items = capture_coverage(tmp_path)["items"]
    assert [row["latest"]["verified"] for row in items] == [True] + [False] * 7
    assert {(row["latest"]["sequence"], row["latest"]["observed_ms"], row["latest"]["gap"]) for row in items} == {
        (1, NOW - 1000, None)
    }
    # The fields coverage gave before, and the verdict. Never the observation itself.
    assert {frozenset(row["latest"]) for row in items} == {
        frozenset({"sequence", "observed_ms", "next_due_ms", "expires_ms", "rules_digest", "gap", "verified"})
    }
    # Each of the two reads parsed at most the latest row of each market, and never the oversized one.
    assert len(parsed) <= 2 * len(names) and max(parsed) < MAX_TOKEN


def test_a_capture_committed_during_a_read_never_mixes_two_rows_of_a_market(tmp_path, monkeypatch):
    for name in ("KX-0", "KX-1"):
        _watch(tmp_path, "kalshi", name)
    foreign = sample("KX-1", NOW - 1000)
    foreign["source"] = "Polymarket public data"
    # KX-0's older row would keep a statement left open, and its lock, alive while KX-0 is checked.
    for data in (sample("KX-0", NOW - 2000), sample("KX-0", NOW - 1000), foreign):
        assert _store(tmp_path, data)
    pending = [sample("KX-1", NOW - 500), sample("KX-1", NOW - 200)]
    commits = []
    verify = capture_module._verified_terms

    def committing(data, key):
        # While a read checks KX-0, a writer that never waits for a lock adds a verifiable row to KX-1.
        if key == ("kalshi", "KX-0"):
            commits.append(_store(tmp_path, pending.pop(0), timeout=0))
        return verify(data, key)

    monkeypatch.setattr(capture_module, "_verified_terms", committing)
    age = observation_age(tmp_path, ObservationStore(tmp_path, read_only=True), NOW)
    assert (age["ages_ms"], age["unknown"]) == ([500, 1000], 0)
    first, second = capture_coverage(tmp_path)["items"]
    # KX-1's time, sequence and verdict all come from the row committed while KX-0 was checked.
    assert commits == [True, True] and first["latest"]["verified"] is True
    assert {k: second["latest"][k] for k in ("sequence", "observed_ms", "verified")} == {
        "sequence": 3,
        "observed_ms": NOW - 200,
        "verified": True,
    }


def test_the_coverage_check_runs_off_the_event_loop(tmp_path, monkeypatch):
    _watch(tmp_path, "kalshi", "KX-0")
    assert _store(tmp_path, sample("KX-0", NOW - 1000))
    where = []
    covered = capture_module.capture_coverage

    def recorded(home):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            where.append("worker thread")
        else:
            where.append("event loop")
        return covered(home)

    monkeypatch.setattr(capture_module, "capture_coverage", recorded)
    status, _, body = api(tmp_path).get()
    assert status == 200 and body["items"][0]["latest"]["verified"] is True
    assert where == ["worker thread"]


@pytest.mark.parametrize(
    ("stored", "args"),
    [
        # Parsing keeps the last of two keys, so this still parses as the valid Kalshi capture it ends with.
        ("? || substr(sample, 2)", ('{"source":"Polymarket public data",',)),
        ("' ' || sample", ()),
        ("sample || ' '", ()),
        ("CAST(sample AS BLOB)", ()),
        ("?", (json.dumps(sample("KX-1", NOW - 1000), separators=(",", ":")),)),
    ],
    ids=["repeated_key", "leading_space", "trailing_space", "stored_as_bytes", "unsorted_keys"],
)
def test_a_latest_row_not_stored_as_capture_writes_it_reads_unknown(tmp_path, stored, args):
    for name in ("KX-0", "KX-1"):
        _watch(tmp_path, "kalshi", name)
        assert _store(tmp_path, sample(name, NOW - 1000))
    with closing(sqlite3.connect(ObservationStore(tmp_path).path)) as db, db:
        db.execute("UPDATE observation_v1 SET sample=" + stored + " WHERE market_id='KX-1'", args)
    reopened = ObservationStore(tmp_path, read_only=True)
    assert observation_age(tmp_path, reopened, NOW) == {
        "watched": 2,
        "closed": 0,
        "ages_ms": [1000],
        "unknown": 1,
        "p95_ms": None,
        "shortfall": 1,
    }
    assert _verified(tmp_path) == {("kalshi", "KX-0"): True, ("kalshi", "KX-1"): False}
    assert [row["sequence"] for row in reopened.history("kalshi", "KX-1")] == [1]


@pytest.mark.parametrize(("gap", "counts"), [("read_failed", False), ("missed_interval", True)])
def test_only_a_capture_that_landed_late_keeps_its_gap_and_still_counts(tmp_path, gap, counts):
    for name in ("KX-0", "KX-1"):
        _watch(tmp_path, "kalshi", name)
    assert _store(tmp_path, sample("KX-0", NOW - 1000))
    # A failed read never holds a capture when a capture pass writes it, but a restored or edited archive can.
    assert ObservationStore(tmp_path).append(
        "kalshi",
        "KX-1",
        sample=sample("KX-1", NOW - 1000),
        observed_ms=NOW - 1000,
        next_due_ms=NOW + 14_000,
        expires_ms=None,
        rules_digest=None,
        gap=gap,
    )
    age = observation_age(tmp_path, ObservationStore(tmp_path, read_only=True), NOW)
    assert (age["ages_ms"], age["unknown"]) == (([1000, 1000], 0) if counts else ([1000], 1))
    assert _verified(tmp_path) == {("kalshi", "KX-0"): True, ("kalshi", "KX-1"): counts}


def test_a_row_committed_between_two_statements_of_a_read_never_mixes_into_the_row_read(tmp_path, monkeypatch):
    for name in ("KX-0", "KX-1"):
        _watch(tmp_path, "kalshi", name)
        assert _store(tmp_path, sample(name, NOW - 1000))
    pending = [sample("KX-0", NOW - 500), sample("KX-0", NOW - 200)]
    commits = []
    connect = ObservationStore._connect

    class Interleaved:
        """A reading connection that lets a writer that never waits commit a KX-0 row before each later statement."""

        def __init__(self, conn):
            self.conn, self.statements = conn, 0

        def execute(self, *args):
            self.statements += 1
            if self.statements > 1 and pending:
                commits.append(_store(tmp_path, pending.pop(0), timeout=0))
            return self.conn.execute(*args)

        def __getattr__(self, name):
            return getattr(self.conn, name)

    monkeypatch.setattr(
        ObservationStore, "_connect", lambda store: Interleaved(connect(store)) if store.read_only else connect(store)
    )
    first, second = capture_coverage(tmp_path)["items"]
    # KX-0's time, sequence and verdict come from the row the read found, not from the row committed after it.
    assert {k: first["latest"][k] for k in ("sequence", "observed_ms", "verified")} == {
        "sequence": 1,
        "observed_ms": NOW - 1000,
        "verified": True,
    }
    assert second["latest"]["verified"] is True
    age = observation_age(tmp_path, ObservationStore(tmp_path, read_only=True), NOW)
    assert (age["ages_ms"], age["unknown"], commits) == ([500, 1000], 0, [True, True])
