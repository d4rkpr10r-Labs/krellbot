"""Registry v2 paper fills read back with the quantity, fee and fee asset their wallet recorded.

A HollaEx buy pays its fee in BTC, out of what it bought; a Hyperliquid buy,
and every sell, pays in the quote. The fills export lists every HollaEx and
Hyperliquid fill with the gross quantity and the fee exactly as the wallet
stored them, in the asset it took the fee in. The P&L ledger skips, and
counts, a HollaEx buy whose protected lot (``managed_qty``) is missing or
more than the buy kept after its fee, rather than count it. The fills read
for Paper runs names the fee's asset only when it is the pair's base or
quote; a fee in any other asset reads as unavailable, never with a guessed
asset.

The tick, wallets and journal are the real ones, read through the
authenticated loopback workstation. Candles come from a fake fetch and
public terms from a fake transport; the home is isolated and the clock fixed.
Nothing here is market performance.
"""

from __future__ import annotations

import json

import pytest

from krellbot.application import paper as paper_app
from tests.test_paper_venue_acceptance import workstation  # noqa: F401
from tests.test_public_paper_market_failure_never_stops_other_venues import T1, _arm, _at, _tick, _wallet, mocked


def _bought(home, monkeypatch, *venues):
    mocked(monkeypatch)
    _at(monkeypatch, T1)
    for venue in venues:
        _arm(home, venue)
    assert _tick() == 0


def _rewrite(home, venue, change):
    path = home / "run" / f"paper-{venue}.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    change(state["recent_fills"][0])
    path.write_text(json.dumps(state), encoding="utf-8")


def test_the_export_lists_every_v2_fill_with_its_gross_quantity_and_fee_as_stored(home, fresh_keyring, monkeypatch):
    _bought(home, monkeypatch, "hollaex", "hyperliquid")
    _at(monkeypatch, T1 + 3600)
    assert _tick() == 0  # bar 2 crashes through both stops

    body = paper_app.project_paper_fills_export(home)
    rows = [dict(zip(body["columns"], row)) for row in body["rows"]]
    fills = [row for row in rows if row["row_type"] == "fill"]
    stored = {(venue, f["id"]): f for venue in ("hollaex", "hyperliquid") for f in _wallet(home, venue)["recent_fills"]}
    assert (body["fills"], body["skipped_fills"], len(stored)) == (4, 0, 4)
    assert sorted(row["venue"] for row in rows if row["row_type"] == "starting_cash") == ["hollaex", "hyperliquid"]
    assert sorted((row["venue"], row["fill_id"]) for row in fills) == sorted(stored)
    for row in fills:
        fill = stored[row["venue"], row["fill_id"]]
        assert (row["qty"], row["price"], row["fee"], row["fee_asset"], row["fee_asset_source"]) == (
            fill["qty"],
            fill["price"],
            fill["fee"],
            fill["fee_asset"],
            "recorded",
        )
    [buy] = [row for row in fills if row["venue"] == "hollaex" and row["side"] == "buy"]
    assert (buy["qty"], buy["fee"], buy["fee_asset"], buy["quote_asset"]) == ("0.00275", "0.0000034375", "BTC", "USDT")


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda buy: buy.pop("managed_qty"), id="no-protected-lot"),
        pytest.param(lambda buy: buy.update(managed_qty="0"), id="empty-protected-lot"),
        pytest.param(lambda buy: buy.update(managed_qty=buy["qty"]), id="lot-larger-than-kept-after-fee"),
    ],
)
def test_the_ledger_skips_a_hollaex_btc_fee_buy_whose_protected_lot_is_damaged(
    home, fresh_keyring, monkeypatch, damage
):
    _bought(home, monkeypatch, "hollaex")
    whole = paper_app.project_paper_pnl_ledger(home, venue="hollaex", pair="BTC-USDT")
    assert (whole["skipped_fills"], whole["wallet"]["fills"]) == (0, 1)

    _rewrite(home, "hollaex", damage)

    ledger = paper_app.project_paper_pnl_ledger(home, venue="hollaex", pair="BTC-USDT")
    assert (ledger["skipped_fills"], ledger["wallet"]["fills"]) == (1, 0)
    # Never read as checked: the coins the skipped buy left in the wallet are explained by no fill.
    assert "fills_skipped" in ledger["notes"] and ledger["status"] != "matches"


@pytest.mark.parametrize(
    ("venue", "pair", "recorded", "fee_asset", "fee"),
    [
        pytest.param("hollaex", "BTC-USDT", None, "BTC", "0.0000034375", id="hollaex-base-as-recorded"),
        pytest.param("hollaex", "BTC-USDT", "USDT", "USDT", "0.0000034375", id="hollaex-quote"),
        pytest.param("hollaex", "BTC-USDT", "ETH", None, None, id="hollaex-another-asset"),
        pytest.param("hollaex", "BTC-USDT", "<b>BTC</b>", None, None, id="hollaex-markup"),
        pytest.param("hollaex", "BTC-USDT", "", "USDT", "0.0000034375", id="hollaex-empty-reads-quote"),
        pytest.param("hyperliquid", "UBTC-USDC", None, "USDC", None, id="hyperliquid-quote-as-recorded"),
        pytest.param("hyperliquid", "UBTC-USDC", "USD", None, None, id="hyperliquid-usd-is-not-usdc"),
    ],
)
def test_the_fills_read_names_a_fee_asset_only_when_it_is_the_pairs_base_or_quote(
    home,
    fresh_keyring,
    monkeypatch,
    workstation,  # noqa: F811
    venue,
    pair,
    recorded,
    fee_asset,
    fee,
):
    _bought(home, monkeypatch, venue)
    if recorded is not None:
        _rewrite(home, venue, lambda buy: buy.update(fee_asset=recorded))
    stored_fee = _wallet(home, venue)["recent_fills"][0]["fee"]

    status, body = workstation(f"/api/v1/paper/fills?venue={venue}&pair={pair}")

    assert status == 200
    [buy] = body["fills"]
    assert buy["fee_asset"] == fee_asset
    assert buy["fee"] == (fee or (stored_fee if fee_asset is not None else None))
