"""Hand-calculated binary forecast scores beside the midpoint saved with each forecast. No fills or cash."""

import json
import random
import sqlite3
import time
from contextlib import closing
from decimal import ROUND_DOWN, Decimal, localcontext

import pytest

from krellbot.application.forecast_scores import baseline, frozen_scores, score
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.observation_store import ObservationStore
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_split import VOID, event, has_holdout, holdout, post, resolve
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_observation_capture import NOW, sample

fixture = recovery.fixture
SCORES = "/api/v1/prediction-forecasts/scores"
UNREADABLE = {"error": {"code": "forecasts_unavailable", "message": "The local forecast records could not be read."}}
NO_ARCHIVE = {
    "error": {
        "code": "capture_unavailable",
        "message": "The local capture archive could not be read. Repair or move it before freezing a split.",
    }
}
ARCHIVE_BUSY = {"error": {"code": "capture_busy", "message": "The local capture archive is busy. Try again shortly."}}
SAVED = {"midpoint": "0.45", "spread": "0.1", "captured_at_ms": NOW, "frame_sha256": "0" * 64}


def prediction(market, probability, outcome, mid, spread, group):
    saved = {**SAVED, "midpoint": mid, "spread": spread} if mid is not None else None
    return {
        **event(market, 100, 200),
        "probability_yes": probability,
        "target_yes": outcome,
        "group": group,
        "baseline": saved,
    }


def public(key, at, **market):
    """A capture of ``key`` as the archive stores public Kalshi data."""
    return {**sample(key, at, **market), "source": "Kalshi public data"}


def save(store, key, at, *, data=None, **market):
    store.append(
        "kalshi",
        key,
        sample=public(key, at, **market) if data is None else data,
        observed_ms=at,
        next_due_ms=at + 1,
        expires_ms=None,
        rules_digest=None,
    )


def forecast(registry, client, clock, store, key, **final):
    """Capture ``key`` a millisecond before its forecast is registered, then settle the forecast."""
    save(store, key, clock.ms - 1, open_ts_ms=0, event_ticker=key)
    resolve(registry, client, clock, key, **final)


def sealed(train, test=()):
    return {
        "version": 1,
        "cutoff_ms": 150,
        "embargo_ms": 0,
        "family_revision": 0,
        "train": train,
        "test": [*test],
        "purged": [],
    }


ROW = {**event("KX-0", NOW + 1000, NOW + 70_000), "as_of_ms": NOW + 500, "event_ticker": "KXTEST-26DEC"}


def test_binary_brier_midpoint_deciles_and_paired_coverage():
    rows = [
        prediction("A", "0.8", "1", "0.5", "0.02", "a"),
        prediction("B", "0.3", "0", "0.5", "0.06", "b"),
        prediction("C", "1", "1", None, None, "c"),
    ]
    report = score(rows, seed=5)
    assert report["n"] == 3 and report["paired"] == 2 and report["unmatched"] == 1
    assert Decimal(report["brier"]).quantize(Decimal("0.000001")) == Decimal("0.043333")
    assert Decimal(report["paired_brier"]) == Decimal("0.065")
    assert Decimal(report["midpoint_brier"]) == Decimal("0.25")
    assert Decimal(report["difference"]) == Decimal("0.185")
    assert [b["n"] for b in report["deciles"]] == [0, 0, 0, 1, 0, 0, 0, 0, 1, 1]
    assert report["deciles"][3]["observed"] == "0" and report["deciles"][8]["observed"] == "1"
    assert report["deciles"][0] == {"n": 0, "forecast": None, "observed": None}
    assert [b["n"] for b in report["spreads"]] == [1, 0, 1]
    assert report["spreads"][1] == {"n": 0, "brier": None, "midpoint_brier": None}
    assert all(k not in report for k in ("pnl", "return", "profit", "fill", "balance"))


def test_calibration_and_spread_ranges_include_their_lower_edge_and_the_last_includes_one():
    probabilities = ["0", "0.099999999999999999", "0.1", "0.5", "0.899999999999999999", "0.9", "1"]
    rows = [prediction(f"M{i}", p, "1", None, None, "g") for i, p in enumerate(probabilities)]
    report = score(rows)
    assert [b["n"] for b in report["deciles"]] == [2, 1, 0, 0, 0, 1, 0, 0, 1, 2]
    assert report["deciles"][9] == {"n": 2, "forecast": "0.95", "observed": "1"}
    spreads = ["0.02", "0.021", "0.05", "0.051"]
    rows = [prediction(f"S{i}", "0.5", "1", "0.5", s, f"g{i}") for i, s in enumerate(spreads)]
    assert [b["n"] for b in score(rows)["spreads"]] == [1, 2, 1]


def test_difference_is_the_mean_of_each_pairs_difference_rounded_once():
    rows = [
        prediction("A", "0.5", "0", "0.5", "0.02", "a"),
        prediction("B", "0.5", "0", "0.5", "0.02", "b"),
        prediction("C", "0.499999999999999998", "0", "0.5", "0.02", "c"),
    ]
    # The midpoint's squared errors are 0.25 each. C's own is 0.249999999999999998000000000000000004,
    # so the differences sum to 0.000000000000000001999999999999999996. A third of that rounds once,
    # at the 48th significant digit. Subtracting two rounded means instead keeps only 30 of them.
    assert score(rows)["difference"] == "0." + "0" * 18 + "666666666666666665" + "3" * 30


def test_cluster_resampling_and_missing_pairs():
    rows = [prediction("A", "0.8", "1", "0.5", "0.01", "one"), prediction("B", "0.2", "0", "0.4", "0.01", "one")]
    single = score(rows, seed=9)
    assert single["clusters"] == 1 and single["interval"] is None
    rows.append(prediction("C", "0.9", "0", "0.5", "0.08", "two"))
    result = score(rows, seed=57)
    assert result == score(rows[::-1], seed=57)
    assert result["clusters"] == 2 and result["seed"] == 57
    assert result["interval"] == ["-0.56", "0.165"]
    assert score([])["brier"] is None and score([])["interval"] is None
    with pytest.raises(ValueError):
        score(rows + rows[:1])


def test_family_draws_use_only_random_whose_sequence_python_keeps_for_a_seed(monkeypatch):
    rows = [
        prediction("A", "0.8", "1", "0.5", "0.01", "one"),
        prediction("B", "0.2", "0", "0.4", "0.01", "one"),
        prediction("C", "0.9", "0", "0.5", "0.08", "two"),
    ]

    def refuse(*args, **kwargs):
        raise AssertionError("Python keeps only the sequence of random() for a seed.")

    for name in ("choices", "choice", "randrange", "randint", "shuffle", "sample", "getrandbits"):
        monkeypatch.setattr(random.Random, name, refuse)
    assert score(rows, seed=57)["interval"] == ["-0.56", "0.165"]


def test_capture_boundary_filters_later_books_and_rejects_missing_coverage(tmp_path):
    store = ObservationStore(tmp_path)
    assert baseline(store, ROW) is None
    for n in (0, 500, 501, 1000):
        save(store, "KX-0", NOW + n)
    reference = baseline(store, ROW)
    assert reference["captured_at_ms"] == NOW + 500
    assert Decimal(reference["midpoint"]) == Decimal("0.45")
    assert Decimal(reference["spread"]) == Decimal("0.10")
    assert len(reference["frame_sha256"]) == 64
    assert baseline(store, {**ROW, "event_ticker": "WRONG"}) is None
    late = {**ROW, "declared_ms": NOW + 90_000, "as_of_ms": NOW + 90_000, "close_ms": NOW + 100_000}
    assert baseline(store, late) is None


def test_a_late_reading_supplies_the_midpoint_but_a_failed_read_hides_every_earlier_one(tmp_path):
    def latest(name, gap, *, read=True):
        store = ObservationStore(tmp_path / name)
        save(store, "KX-0", NOW)
        store.append(
            "kalshi",
            "KX-0",
            sample=public("KX-0", NOW + 400) if read else None,
            observed_ms=NOW + 400,
            next_due_ms=NOW + 401,
            expires_ms=None,
            rules_digest=None,
            gap=gap,
        )
        return baseline(store, ROW)

    # A missed interval says only that this reading came late. Its book is still the latest one.
    assert latest("late", "missed_interval")["captured_at_ms"] == NOW + 400
    assert latest("failed", "read_failed", read=False) is None
    assert latest("unknown reason", "sequence_gap") is None


def test_only_a_tradable_unit_binary_market_from_public_data_supplies_a_midpoint(tmp_path):
    def reference(name, **change):
        store = ObservationStore(tmp_path / name)
        save(store, "KX-0", NOW, **change)
        return baseline(store, ROW)

    assert reference("public") is not None
    assert reference("fixture", data=sample("KX-0", NOW)) is None
    scalar = {"model": "unsupported", "notional": "1", "currency": "USD", "unsupported_reason": "scalar_market"}
    assert reference("scalar", payoff=scalar) is None
    assert reference("not yet open", open_ts_ms=NOW + 1) is None
    assert reference("paused", lifecycle="paused") is None
    assert reference("combination", is_combination=True) is None


def test_no_midpoint_from_a_one_sided_crossed_or_off_grid_book(tmp_path):
    def reference(name, book):
        data = public("KX-0", NOW)
        data["observations"][0]["book"].update(book)
        store = ObservationStore(tmp_path / name)
        save(store, "KX-0", NOW, data=data)
        return baseline(store, ROW)

    def level(price):
        return [{"price": price, "quantity": "10"}]

    assert reference("two-sided", {})["midpoint"] == "0.45"
    assert reference("no asks", {"yes_asks": [], "no_bids": []}) is None
    assert reference("no bids", {"yes_bids": [], "no_asks": []}) is None
    assert reference("locked", {"yes_asks": level("0.40"), "no_bids": level("0.60")}) is None
    assert reference("off grid", {"yes_bids": level("0.405"), "no_asks": level("0.595")}) is None


def test_workstation_saves_midpoints_at_the_lock_and_shows_nothing_held_back_before_reveal(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    host, origin, cookie, _ = headers
    assert call(app, SCORES, [host, origin, cookie])[2] == {"state": "unlocked"}
    for refused in ([host, origin], [host, ("Origin", "http://evil.example"), cookie]):
        assert call(app, SCORES, refused)[0] == 403
    assert call(app, SCORES, [("Host", "evil.example"), cookie])[0:3:2] == (403, {"detail": "loopback only"})
    store = ObservationStore(tmp_path)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    forecast(registry, client, clock, store, "TRAIN")
    cutoff = clock.ms
    forecast(registry, client, clock, store, "TEST")
    locked = post(app, headers, {"cutoff_ms": cutoff, "embargo_ms": 0})[2]
    assert locked["train"][0]["baseline"]["midpoint"] == "0.45"
    response = call(app, SCORES, [host, origin, cookie])[2]
    assert response["state"] == "locked" and response["counts"] == {"train": 1, "held": 1}
    assert "test" not in response and "TEST" not in json.dumps(response)
    assert response["train"]["brier"] == "0.36" and response["train"]["midpoint_brier"] == "0.3025"
    # Removing the archive after the lock cannot move a saved midpoint.
    store.path.unlink()
    FrozenSplit(tmp_path).reveal(locked["sha256"])
    revealed = call(app, SCORES, [host, origin, cookie])[2]
    assert revealed["state"] == "revealed" and revealed["sha256"] == locked["sha256"]
    assert revealed["counts"] == {"train": 1, "held": 1, "test": 1, "purged": 0}
    assert revealed["test"]["paired"] == 1 and revealed["test"]["midpoint_brier"] == "0.3025"
    assert revealed["train"] == response["train"]


def test_scores_before_reveal_are_the_same_whatever_held_forecasts_resolved_to(tmp_path, fixture):
    _, clock, client, _ = fixture
    start = clock.ms
    responses = []
    for name, final in (("yes", {}), ("no", {"result": "no", "settlement_value": Decimal(0)}), ("void", VOID)):
        home = tmp_path / name
        clock.ms = start
        registry = ForecastRegistry(home, clock_ms=clock)
        store = ObservationStore(home)
        forecast(registry, client, clock, store, "TRAIN")
        cutoff = clock.ms
        forecast(registry, client, clock, store, "TEST")
        forecast(registry, client, clock, store, "OTHER", proven=name != "void", **final)
        FrozenSplit(home).lock(cutoff, embargo_ms=0)
        responses.append({k: v for k, v in frozen_scores(home).items() if k != "sha256"})
    assert responses[0] == responses[1] == responses[2]
    assert responses[0]["counts"] == {"train": 1, "held": 2} and "test" not in responses[0]


def test_unreadable_capture_archive_refuses_the_lock_and_locks_nothing(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    store = ObservationStore(tmp_path)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    forecast(registry, client, clock, store, "TRAIN")
    plan = {"cutoff_ms": clock.ms, "embargo_ms": 0}
    forecast(registry, client, clock, store, "TEST")
    store.path.write_bytes(b"not an archive")
    assert post(app, headers, plan)[0:3:2] == (503, NO_ARCHIVE)
    assert not has_holdout(tmp_path)
    # Without an archive the lock goes ahead and every forecast is unmatched.
    store.path.unlink()
    assert post(app, headers, plan)[2]["train"][0]["baseline"] is None
    assert frozen_scores(tmp_path)["train"]["unmatched"] == 1


def test_capture_archive_held_by_another_connection_answers_busy_at_once_and_locks_nothing(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    store = ObservationStore(tmp_path)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    forecast(registry, client, clock, store, "TRAIN")
    plan = {"cutoff_ms": clock.ms, "embargo_ms": 0}
    forecast(registry, client, clock, store, "TEST")
    with closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        started = time.monotonic()
        try:
            status, extra, body = post(app, headers, plan)
        finally:
            waited = time.monotonic() - started
            other.execute("ROLLBACK")
    assert (status, extra["retry-after"], body) == (409, "1", ARCHIVE_BUSY)
    # The store's write transaction never waits out the archive's five-second lock timeout.
    assert waited < 2.5
    assert not has_holdout(tmp_path)
    # Trying again once the archive is free saves the midpoints, so moving the archive was never needed.
    locked = post(app, headers, plan)
    assert locked[2]["train"][0]["baseline"]["midpoint"] == "0.45"
    # Once a split is locked, the archive is not read again, so a held archive changes no reply.
    with closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        try:
            assert post(app, headers, plan)[0:3:2] == locked[0:3:2]
        finally:
            other.execute("ROLLBACK")


DAMAGED_CAPTURES = {
    "sample not JSON": "sample='{'",
    "sample text not UTF-8": "sample=CAST(x'ff' AS TEXT)",
    "gap text not UTF-8": "gap=CAST(x'ff' AS TEXT)",
}


@pytest.mark.parametrize("change", DAMAGED_CAPTURES.values(), ids=DAMAGED_CAPTURES)
def test_a_capture_that_cannot_be_read_leaves_only_its_forecast_unmatched(tmp_path, fixture, change):
    _, clock, client, _ = fixture
    store = ObservationStore(tmp_path)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    forecast(registry, client, clock, store, "TRAIN")
    cutoff = clock.ms
    forecast(registry, client, clock, store, "TEST")
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute(f"UPDATE observation_v1 SET {change} WHERE market_id='TRAIN'")
    locked = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert locked["train"][0]["baseline"] is None
    assert FrozenSplit(tmp_path).reveal(locked["sha256"])["test"][0]["baseline"]["midpoint"] == "0.45"


def test_split_locked_before_midpoints_were_saved_stays_readable_with_every_forecast_unmatched(tmp_path):
    rows = [prediction("A", "0.8", "1", None, None, "a")]
    del rows[0]["baseline"]
    holdout(tmp_path, json.dumps(sealed(rows)))
    report = frozen_scores(tmp_path)
    assert report["state"] == "locked" and report["train"]["paired"] == 0
    assert report["train"]["unmatched"] == 1 and report["train"]["brier"] == "0.04"


DAMAGED_ROWS = {
    "probability not a decimal": {"probability_yes": "NaN"},
    "probability a number": {"probability_yes": 0.5},
    "probability with too many places": {"probability_yes": "0." + "1" * 19},
    "not settled": {"outcome": "pending"},
    "no binary target": {"target_yes": None},
    "no event group": {"group": None},
    "midpoint not a probability": {"baseline": {**SAVED, "midpoint": "NaN"}},
    "midpoint at the boundary": {"baseline": {**SAVED, "midpoint": "1"}},
    "midpoint not an object": {"baseline": "0.45"},
    "midpoint fields missing": {"baseline": {"midpoint": "0.45", "spread": "0.1"}},
}


@pytest.mark.parametrize("change", DAMAGED_ROWS.values(), ids=DAMAGED_ROWS)
def test_damaged_sealed_record_answers_a_coded_503_and_no_scores(tmp_path, change):
    app = _build_app(tmp_path)
    host, origin, cookie, _ = session(app)
    good = prediction("A", "0.8", "1", "0.5", "0.02", "a")
    damaged = {**prediction("B", "0.8", "1", "0.5", "0.02", "b"), **change}

    def scores():
        status, _, body = call(app, SCORES, [host, origin, cookie])
        return status, {k: v for k, v in body.items() if k != "sha256"}

    holdout(tmp_path, json.dumps(sealed([good, damaged])))
    assert scores() == (503, UNREADABLE)
    # A damaged held-back record changes nothing until the reveal, then refuses the scores.
    holdout(tmp_path, json.dumps(sealed([good], [damaged])))
    before = scores()
    holdout(tmp_path, json.dumps(sealed([good], [prediction("B", "0.8", "1", "0.5", "0.02", "b")])))
    assert before[0] == 200 and before == scores()
    holdout(tmp_path, json.dumps(sealed([good], [damaged])), revealed=1)
    assert scores() == (503, UNREADABLE)


def test_damaged_holdout_or_store_answers_a_coded_503(tmp_path):
    app = _build_app(tmp_path)
    host, origin, cookie, _ = session(app)
    holdout(tmp_path, json.dumps(sealed([prediction("A", "0.8", "1", "0.5", "0.02", "a")])))
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_holdout_v1 SET digest='0'")
    assert call(app, SCORES, [host, origin, cookie])[0:3:2] == (503, UNREADABLE)


def test_polymarket_coincident_tokens_do_not_count_as_a_matched_reference(tmp_path, monkeypatch):
    from krellbot.predictions.replay import capture
    from tests.test_polymarket_public_binary_markets import Transport

    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    data = capture(tmp_path, "polymarket", "123", Transport())
    raw = data["observations"][0]
    row = {
        **event("123", NOW + 100, NOW + 100000, provider="polymarket"),
        "event_ticker": raw["market"]["event_ticker"],
    }
    store = ObservationStore(tmp_path)

    def append(at):
        store.append(
            "polymarket", "123", sample=data, observed_ms=at, next_due_ms=at + 1, expires_ms=None, rules_digest=None
        )

    append(NOW)
    assert baseline(store, row) is not None
    raw["captured_at_ms"] += 1
    for ref in (raw, raw["book"]):
        ref["instrument"]["no_asset_id"] = ref["instrument"]["yes_asset_id"]
    append(NOW + 1)
    assert baseline(store, row) is None


def test_midpoints_and_brier_ignore_the_callers_precision_and_rounding(tmp_path):
    store = ObservationStore(tmp_path)
    save(store, "KX-0", NOW)
    reference = baseline(store, ROW)
    assert reference is not None and reference["midpoint"] == "0.45"
    rows = [prediction(str(i), str(i / 10), "0", "0.5", "0.02", "a") for i in range(1, 4)]
    rows.append(prediction("4", "0.123456789012345678", "1", "0.45", "0.1", "b"))
    expected = score(rows)
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.rounding = ROUND_DOWN
        assert baseline(store, ROW) == reference
        assert score(rows) == expected
