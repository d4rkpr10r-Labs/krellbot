"""Hand-calculated binary forecast scores, distinct from simulated cash."""

from decimal import Decimal

import pytest

from krellbot.application.forecast_scores import baseline, score
from krellbot.application.observation_store import ObservationStore
from tests.test_forecast_split import event
from tests.test_observation_capture import NOW, sample


def prediction(market, probability, outcome, mid, spread, group):
    return {
        **event(market, 100, 200),
        "probability_yes": probability,
        "target_yes": outcome,
        "group": group,
        "baseline": {"midpoint": mid, "spread": spread} if mid is not None else None,
    }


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
    assert report["deciles"][0]["observed"] is None
    assert [b["n"] for b in report["spreads"]] == [1, 0, 1]
    assert all(k not in report for k in ("pnl", "return", "profit"))


def test_cluster_resampling_and_missing_pairs():
    rows = [prediction("A", "0.8", "1", "0.5", "0.01", "one"), prediction("B", "0.2", "0", "0.4", "0.01", "one")]
    single = score(rows, seed=9)
    assert single["clusters"] == 1 and single["interval"] is None
    rows.append(prediction("C", "0.9", "0", "0.5", "0.08", "two"))
    result = score(rows, seed=57)
    assert result == score(rows[::-1], seed=57)
    assert result["clusters"] == 2
    assert [Decimal(t) for t in result["interval"]] == [Decimal("-0.56"), Decimal("0.165")]
    assert score([])["brier"] is None
    with pytest.raises(ValueError):
        score(rows + rows[:1])


def test_capture_boundary_filters_later_books_and_rejects_missing_coverage(tmp_path):
    store = ObservationStore(tmp_path)
    row = {**event("KX-0", NOW + 1000, NOW + 70_000), "as_of_ms": NOW + 500, "event_ticker": "KXTEST-26DEC"}
    assert baseline(store, row) is None
    for n in (0, 500, 501, 1000):
        data = sample("KX-0", NOW + n)
        store.append(
            "kalshi",
            "KX-0",
            sample=data,
            observed_ms=NOW + n,
            next_due_ms=NOW + n + 1,
            expires_ms=None,
            rules_digest=None,
        )
    reference = baseline(store, row)
    assert reference["captured_at_ms"] == NOW + 500
    assert Decimal(reference["midpoint"]) == Decimal("0.45")
    assert Decimal(reference["spread"]) == Decimal("0.10")
    assert baseline(store, {**row, "event_ticker": "WRONG"}) is None
    assert (
        baseline(store, {**row, "declared_ms": NOW + 90_000, "as_of_ms": NOW + 90_000, "close_ms": NOW + 100_000})
        is None
    )


def test_workstation_freezes_baselines_and_never_reads_test_labels_before_reveal(tmp_path):
    from dataclasses import replace

    from krellbot.application.forecast_split import FrozenSplit
    from krellbot.application.forecasts import ForecastRegistry
    from krellbot.domain.event_contract import EventContractMarket
    from tests.test_forecast_registry import declared
    from tests.test_markets_read_api import HOST, call, session
    from tests.test_ns06_api import _build_app

    app = _build_app(tmp_path)
    headers = session(app)
    url = "/api/v1/prediction-forecasts/scores"
    assert call(app, url, [HOST])[0] == 403
    assert call(app, url, headers)[2] == {"state": "unlocked"}
    store = ObservationStore(tmp_path)
    for n, key in enumerate(("KX-0", "KX-1")):
        at = NOW + n * 500
        sample_data = sample(key, at)
        raw = sample_data["observations"][0]["market"]
        raw["event_ticker"] = key
        market = EventContractMarket.from_dict(raw)
        store.append(
            "kalshi", key, sample=sample_data, observed_ms=at, next_due_ms=at + 100, expires_ms=None, rules_digest=None
        )
        registry = ForecastRegistry(tmp_path, clock_ms=lambda at=at: at + 10)
        assert registry.declare(declared(market_id=key, as_of_ms=at, expires_at_ms=at + 100))
        final = replace(
            market,
            provider_status="finalized",
            lifecycle="finalized",
            result="yes",
            observed_at_ms=at + 80,
            close_ts_ms=at + 70,
        )
        ForecastRegistry(tmp_path, clock_ms=lambda at=at: at + 80).observe(final)
    seal = FrozenSplit(tmp_path).lock(NOW + 250, embargo_ms=0)
    response = call(app, url, headers)[2]
    assert "test" not in response
    assert response["train"]["midpoint_brier"] == "0.3025"
    store.path.unlink()
    FrozenSplit(tmp_path).reveal(seal["sha256"])
    scores = call(app, url, headers)[2]
    assert scores["state"] == "revealed" and scores["test"]["midpoint_brier"] == "0.3025"
    assert scores["sha256"] == seal["sha256"]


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


def test_no_midpoint_across_a_sequence_gap(tmp_path):
    row = {**event("KX-0", NOW + 1000, NOW + 70_000), "as_of_ms": NOW + 500, "event_ticker": "KXTEST-26DEC"}
    store = ObservationStore(tmp_path)
    store.append(
        "kalshi",
        "KX-0",
        sample=sample("KX-0", NOW),
        observed_ms=NOW,
        next_due_ms=NOW + 1,
        expires_ms=None,
        rules_digest=None,
        gap="sequence_gap",
    )
    assert baseline(store, row) is None


def test_midpoints_and_brier_ignore_the_callers_precision_and_rounding(tmp_path):
    from decimal import ROUND_DOWN, localcontext

    row = {**event("KX-0", NOW + 1000, NOW + 70_000), "as_of_ms": NOW + 500, "event_ticker": "KXTEST-26DEC"}
    store = ObservationStore(tmp_path)
    store.append(
        "kalshi",
        "KX-0",
        sample=sample("KX-0", NOW),
        observed_ms=NOW,
        next_due_ms=NOW + 1,
        expires_ms=None,
        rules_digest=None,
    )
    reference = baseline(store, row)
    assert reference is not None
    rows = [prediction(str(i), str(i / 10), "0", "0.5", "0.02", "a") for i in range(1, 4)]
    expected = score(rows)
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.rounding = ROUND_DOWN
        assert baseline(store, row) == reference
        assert score(rows) == expected
