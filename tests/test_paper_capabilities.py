"""Local capabilities distinguish scheduled coverage from a current observation."""

import json
from pathlib import Path

import pytest

from krellbot.application import venue_capabilities as registry
from krellbot.application.research import ResearchService
from krellbot.data.scheduled_venues import PUBLIC_CANDLE_HOSTS
from krellbot.data.spot_public import supported_spot_pairs
from krellbot.predictions.fees import FEE_MODEL_VERSION
from krellbot.run import _fee_bps_for_venue
from krellbot.secrets import VENUES
from krellbot.venues.paper import SLIPPAGE_BPS, _fee_bps_for
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app

PATH = "/api/v1/paper/capabilities"
OFFLINE = {"pionex", "ourbit", "toobit", "xt", "deepcoin", "btcc"}


@pytest.mark.parametrize("venue", sorted(VENUES))
def test_spot_contract_matches_sources_and_engine_costs(venue, tmp_path):
    rows = registry.coverage()["spot"]
    assert len(rows) == 24 and rows.keys() == VENUES
    row = rows[venue]
    assert row["fee_bps"] == _fee_bps_for(venue) == _fee_bps_for_venue(venue)
    assert row["fee_bps"] == ResearchService(tmp_path)._default_fee(venue)
    assert row["slippage_bps"] == SLIPPAGE_BPS
    assert row["fee_basis"] == "taker, per side"
    assert row["file_only"] == (venue in OFFLINE)
    assert row["source"] == PUBLIC_CANDLE_HOSTS.get(venue, "local CSV")
    assert row["schedule"] == ("none" if venue in OFFLINE else "hourly")
    assert row["coverage"] == ("file" if venue in OFFLINE else "public")
    assert row["instruments"]
    if supported_spot_pairs(venue):
        assert list(row["instruments"]) == list(supported_spot_pairs(venue))
    for instrument, intervals in row["instruments"].items():
        assert intervals == (["1h"] if instrument in {"ETHUSD", "ETH-USD"} else ["1h", "4h", "1d"])


def test_frontend_coverage_is_identical_to_static_contract():
    snapshot = Path(__file__).parents[1] / "frontend/src/features/paper/paperCoverage.json"
    static = registry.coverage()
    # A model revision belongs to the backend that is currently running.
    for row in static["events"].values():
        row.pop("fee_model")
    assert json.loads(snapshot.read_text(encoding="utf-8")) == static


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_public_event_books_and_known_fee_basis(provider):
    row = registry.coverage()["events"][provider]
    assert row["max_age_ms"] == 60_000 and row["schedule"] == "rotation"
    assert row["coverage"] == "binary" and row["file_only"] is False
    assert row["instrument"] == "market_id" and row["interval"] == "snapshot"
    assert row["fee_model"] == (FEE_MODEL_VERSION if provider == "kalshi" else "polymarket-usdc-taker-v1")
    assert "taker" in row["fee_basis"]
    assert row["source"] == (
        ["external-api.kalshi.com"] if provider == "kalshi" else ["clob.polymarket.com", "gamma-api.polymarket.com"]
    )


def test_authenticated_read_keeps_unobserved_checks_unknown_and_offline_explicit(tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    app = _build_app(tmp_path)
    app.state.krellbot.scheduler_write_root = tmp_path
    assert call(app, PATH, [HOST])[0] == 403
    status, _, doc = call(app, PATH, session(app))
    assert status == 200 and doc["schema_version"] == "1"
    assert doc["coverage"] == registry.coverage()
    assert doc["scheduler"]["enabled"] is False
    assert doc["scheduler"]["next_tick_ms"] is None
    assert doc["scheduler"]["prediction_offline"] is True
    assert doc["scheduler"]["max_prediction_runs"] == 2
    assert doc["last_checks"] == {"spot": [], "events": []}
    assert not (tmp_path / "ops.sqlite").exists()


def test_estimates_are_conditional_on_current_scheduler_state(tmp_path):
    row = registry.capabilities(tmp_path, now=3610, scheduler={"enabled": True, "kind": "container"})["scheduler"]
    assert row["next_tick_ms"] == 3660000
    assert registry.capabilities(tmp_path, now=3610, scheduler=None)["scheduler"]["enabled"] is None


def test_only_validated_check_times_are_projected(tmp_path, monkeypatch):
    from krellbot.application import prediction_runs

    monkeypatch.setattr(
        prediction_runs,
        "_read_runs",
        lambda path: [
            {"provider": "kalshi", "market_id": "KX", "last_check_ms": 123, "source": "private"},
            {"provider": "polymarket", "market_id": "42", "last_check_ms": 0},
        ],
    )
    data = registry.capabilities(tmp_path, now=3600, scheduler={})
    assert data["last_checks"]["events"] == [{"provider": "kalshi", "market_id": "KX", "last_check_ms": 123}]
    assert "private" not in json.dumps(data)


def test_spot_check_comes_from_the_matching_paper_arm_only(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from krellbot import config, journal

    arm = SimpleNamespace(mode="paper", venue="kraken", pair="SUIUSD", pack_id="mine", armed_at_ts=10)
    monkeypatch.setattr(config, "load_config", lambda home: SimpleNamespace(armed=[arm]))
    tick = {"kind": "tick", "venue": arm.venue, "pack": arm.pack_id, "detail": {"pair": arm.pair, "mode": "paper"}}
    monkeypatch.setattr(
        journal,
        "read_records_lenient",
        lambda home: [
            {**tick, "ts": 12},
            {**tick, "ts": 13, "pack": "other"},
            {**tick, "ts": 14, "venue": "coinbase"},
            {**tick, "ts": 15, "detail": {"pair": arm.pair, "mode": "live"}},
            {**tick, "ts": 16},
        ],
    )
    doc = registry.capabilities(tmp_path, now=15, scheduler=None)
    assert doc["last_checks"]["spot"] == [{"venue": "kraken", "pair": "SUIUSD", "last_check_ms": 12000}]
