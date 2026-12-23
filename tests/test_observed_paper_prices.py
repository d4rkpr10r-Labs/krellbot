"""No simulated execution can stand in for a market observation."""

import json
from decimal import Decimal as D

import pytest

from krellbot.application import global_loss
from tests import test_entry_size_preview_matches_tick_sizing as sizes
from tests import test_prediction_market_workflow as events
from tests.test_paper_exposure_pools import fill, report
from tests.test_paper_global_loss import holding, mark, policy

workstation = events.workstation


def pool(app, headers):
    (item,) = report(app, headers)["pools"]
    return item


def test_no_observation_never_uses_wallet_fill_and_expiry_drops_value(workstation, tmp_path):
    app, headers, venues = workstation
    holding(tmp_path)
    first = pool(app, headers)
    assert first["positions"][0]["valuation"]["state"] == "unknown"
    assert first["valuation"]["net_after_fees"] is None
    mark(tmp_path, venues.ms, "102")
    current = pool(app, headers)
    value = current["positions"][0]["valuation"]
    assert value["source"] == "closed_candle"
    assert value["state"] == "fresh" and value["price"] == "102"
    assert value["observed_ms"] == venues.ms
    assert D(current["valuation"]["net_after_fees"]) == D(2)
    venues.ms += 300001
    expired = pool(app, headers)
    stale = expired["positions"][0]["valuation"]
    assert stale["state"] == "stale" and stale["price"] is None
    assert stale["observed_ms"] == value["observed_ms"]
    assert expired["valuation"]["net_after_fees"] is None
    assert expired["valuation"]["open_value"] is None
    assert not venues.calls


@pytest.mark.usefixtures("home")
def test_closed_spot_bar_beats_simulated_price_even_when_loss_limits_off(
    workstation, tmp_path, monkeypatch, fresh_keyring
):
    app, headers, venues = workstation
    venues.ms = sizes.NOW_S * 1000
    sizes._rules(
        tmp_path,
        "kraken",
        "SUIUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.001",
    )
    sizes._arm(tmp_path, "kraken", "SUIUSD", balance="1000", cap="50")
    csv = sizes._cache(tmp_path, "kraken", "SUIUSD", "9", "10")
    sizes._real_tick(tmp_path, "kraken", csv, monkeypatch)
    # The CLI fixture takes already-closed rows. A still-forming row must
    # never replace the observed close, even if larger and more recent.
    global_loss.record_close(tmp_path, "kraken", "SUIUSD", {"timeframe": "1h"}, sizes._bar(2, "35"))
    assert not global_loss.enabled(tmp_path)
    price = pool(app, headers)["positions"][0]["valuation"]
    assert D(price["price"]) == 10
    assert D(sizes._wallet(tmp_path, "kraken")["recent_fills"][0]["price"]) > 10
    assert price["observed_ms"] == sizes.T0_MS + sizes.HOUR_MS * 2


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_entry_and_held_book_updates_keep_native_bid_and_held_read_out_of_comparison(workstation, provider):
    app, headers, venues = workstation
    venues.poly.no["bids"] = [{"price": "0.14", "size": "100"}]
    fill(app, headers, provider, "test")
    first = pool(app, headers)
    valuation = first["positions"][0]["valuation"]
    assert valuation["state"] == "fresh" and valuation["source"] == "held_bid"
    assert D(valuation["price"]) == (D("0.40") if provider == "kalshi" else D("0.14"))
    assert D(first["valuation"]["net_after_fees"]) == (D("-0.5875") if provider == "kalshi" else D("-1.36"))
    events.command(app, headers, "pause", run_id="test")
    venues.poly.no["bids"] = [{"price": "0.12", "size": "100"}]
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    updated = pool(app, headers)["positions"][0]["valuation"]
    assert D(updated["price"]) == (D("0.40") if provider == "kalshi" else D("0.12"))
    assert updated["observed_ms"] > valuation["observed_ms"]
    # A book read only to value the holding is not strategy evidence.
    assert held["comparison"]["books"] == []


def test_cleared_native_bids_invalidate_older_read_without_changing_holdings(workstation):
    app, headers, venues = workstation
    fill(app, headers, "polymarket", "test")
    venues.poly.no["bids"] = []
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    position = pool(app, headers)["positions"][0]
    assert position["valuation"]["state"] == "unknown"
    assert position["valuation"]["price"] is None
    assert position["quantity"] == "5"


def test_held_bid_read_under_another_outcome_token_is_unknown_and_not_evidence(workstation, monkeypatch):
    from krellbot.predictions.polymarket import PolymarketPublic

    app, headers, venues = workstation
    fill(app, headers, "polymarket", "test")
    assert pool(app, headers)["positions"][0]["valuation"]["state"] == "fresh"
    events.command(app, headers, "pause", run_id="test")
    read = PolymarketPublic.get_recording_book

    def remapped(self, market_id):
        book, native = read(self, market_id)
        return book, {**native, "no_asset_id": "321"}

    monkeypatch.setattr(PolymarketPublic, "get_recording_book", remapped)
    venues.poly.no["bids"] = [{"price": "0.12", "size": "100"}]
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    position = pool(app, headers)["positions"][0]
    assert position["valuation"]["state"] == "unknown" and position["valuation"]["price"] is None
    assert position["quantity"] == "5"
    # The valuation read stays out of this check's evidence, which keeps its own token mapping.
    assert held["comparison"]["books"] == [] and held["comparison"]["native_sha256"]


def test_unavailable_held_book_makes_value_and_loss_unknown_not_the_last_bid(workstation, tmp_path):
    from krellbot.predictions.public_http import PredictionReadError

    app, headers, venues = workstation
    fill(app, headers, "kalshi", "test")
    policy(app, headers, {"USD": "1000"})
    assert pool(app, headers)["positions"][0]["valuation"]["state"] == "fresh"
    assert global_loss.refusal(tmp_path) is None
    events.command(app, headers, "pause", run_id="test")
    read = venues.get_json_with_metadata

    def unavailable(url):
        if url.split("?")[0].endswith("/orderbook"):
            raise PredictionReadError(503, "prediction_unavailable", "Public market data is unavailable.")
        return read(url)

    venues.get_json_with_metadata = unavailable
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    position = pool(app, headers)["positions"][0]
    # Missing means unknown. The earlier bid is never reused while the current one is missing.
    assert position["valuation"]["state"] == "unknown" and position["valuation"]["price"] is None
    assert position["quantity"] == "5"
    assert global_loss.refusal(tmp_path) == "paper_loss_unknown"


def test_event_book_reader_remains_usable_without_comparison_context(workstation):
    from krellbot.application.markets import prediction_providers
    from krellbot.application.prediction_runs import _book

    _, _, venues = workstation
    client = prediction_providers(transport=venues)["kalshi"]
    book, stamp = _book(client, events.config("kalshi"), lambda: venues.ms)
    assert book.executable("sell_yes")[0].price == D("0.4") and stamp == venues.ms


@pytest.mark.parametrize("broken", ["future", "wrong identity", "bad price", "unbounded"])
def test_malformed_mark_cannot_fabricate_a_valuation(workstation, tmp_path, broken):
    app, headers, venues = workstation
    holding(tmp_path)
    path = global_loss._mark_path(tmp_path, ["coinbase", "ETH-USD", "spot"])
    mark(tmp_path, venues.ms, "103")
    raw = json.loads(path.read_bytes())
    if broken == "future":
        raw["at_ms"] += 1
    elif broken == "wrong identity":
        raw["key"][1] = "BTC-USD"
    elif broken == "unbounded":
        raw["price"] = "1e100000000"
    else:
        raw["price"] = "NaN"
    path.write_text(json.dumps(raw))
    result = pool(app, headers)
    assert result["valuation"]["state"] == "unknown"
    assert result["valuation"]["net_after_fees"] is None
