"""A registry v2 buy that its wallet's own rule refuses is skipped before any intent, and the preview says so.

HollaEx and Hyperliquid wallets check more than the buy's own size and
notional (``Rules.entry``). The protective stop, at its own price, must meet
the market's minimum notional, and the lot it protects (on HollaEx, net of the
base fee) must still be a whole size step at or above the minimum size. The
tick asks that rule on the wallet's own reads before it commits the buy. A
refusal journals the ``minimum_not_met`` skip with the size preview's own
figures, commits no intent and leaves the wallet as it was. A buy the wallet
then refuses for its cash, or for its terms, is journaled with that refusal,
never as a plain entry that bought nothing.

The tick, wallet, journal and Outbox are the real ones. Candles come from a
fake fetch and public terms from a fake transport; the home is isolated and
the clock fixed. Nothing here is market performance.
"""

from __future__ import annotations

import json
from copy import deepcopy
from decimal import Decimal as D

import pytest

from krellbot import cli, run
from krellbot import journal as kb_journal
from krellbot.application import paper as paper_app
from krellbot.data import expanded_spot
from krellbot.data.cache import write_cache
from krellbot.data.instruments import METADATA_STALE, InstrumentMetadataError
from krellbot.execution.obligations import read_obligations
from krellbot.pack import Candle
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import dispatched_coids
from krellbot.venues.paper import SLIPPAGE_BPS, PaperVenue
from tests.test_expanded_spot_rules import CONSTANTS, MARKETS, mocked
from tests.test_public_paper_market_failure_never_stops_other_venues import FIRST, T1, H, _at, _Unreachable

# HollaEx terms whose minimum size is one size step, with a 0.1% tier fee in BTC.
ONE_STEP = deepcopy(CONSTANTS)
ONE_STEP["pairs"]["btc-usdt"].update(min_size="0.0001", increment_size="0.0001")
ONE_STEP_TERMS = {"constants": ONE_STEP, "tiers": {"1": {"id": "1", "fees": {"taker": {"btc-usdt": "0.1"}}}}}
SLIP = D(SLIPPAGE_BPS) / D(10_000)


def _pack(venue, *, stop_pct, cap=25):
    return {
        "schema_version": 1,
        "id": f"edge-{venue}",
        "version": "1.0.0",
        "label": "Edge",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", ">", "sma2"],
        "exit": ["close", "<", "sma2"],
        "risk": {"max_account_pct": cap, "stop": {"type": "pct", "pct": stop_pct}},
        "markets": [{"venue": venue, "pair": MARKETS[venue]}],
        "venue_registry_version": 2,
    }


def _arm(home, venue, *, balance, stop_pct, cap=25):
    pack = home / f"{venue}.json"
    pack.write_text(json.dumps(_pack(venue, stop_pct=stop_pct, cap=cap)), encoding="utf-8")
    assert run.arm_pack(pack, venue=venue, mode="paper", paper_balance=D(balance), home=home) == 0


def _bars(close, forming=None):
    """Bar 1 closes at ``close``, above its two-bar mean: an entry. ``forming`` adds bar 2, still forming."""
    prices = [D(close) * D("0.9"), D(close)] + ([D(forming)] if forming else [])
    return [Candle(FIRST + i * H, p, p, p, p, D(100)) for i, p in enumerate(prices)]


def _fetch(bars):
    def fetch(venue, pair, tf, transport, *, include_forming=False):
        assert (pair, tf) == (MARKETS[venue], "1h")
        return list(bars)

    return fetch


def _ready(home, monkeypatch, venue, terms, bars):
    """Fresh public terms and the bars in the local cache, as the tick and the size preview read them."""
    mocked(monkeypatch, **terms)
    _at(monkeypatch, T1)
    expanded_spot.refresh(home, venue, MARKETS[venue], now=T1)
    write_cache(home, venue, MARKETS[venue], "1h", bars)


def _tick(venue, bars):
    return cli.cmd_tick(["--venue", venue], fetch=_fetch(bars), transport=_Unreachable())


def _detail(home):
    [record] = [r for r in kb_journal.read_records_lenient(home) if r.get("kind") == "tick"]
    return record["detail"]


def _wallet(home, venue):
    return json.loads((home / "run" / f"paper-{venue}.json").read_bytes())


def _unchanged(home, venue, balance):
    wallet = _wallet(home, venue)
    quote = MARKETS[venue].split("-")[1]
    assert (wallet["recent_fills"], wallet["open_orders"]) == ([], [])
    assert {asset: D(amount) for asset, amount in wallet["balances"].items()} == {quote: D(balance)}


def _committed(home):
    return dispatched_coids(OperationalStore(home / "ops.sqlite"))


@pytest.mark.parametrize(
    ("venue", "balance", "stop_pct", "close", "terms"),
    [
        # 0.00012 UBTC from an 11 USDC budget: 10.81 to buy, but the 10% stop rests 0.00012 x 81000 = 9.72.
        pytest.param("hyperliquid", "44", 10, "90000", {}, id="hyperliquid-stop-notional-9.72"),
        # 0.00011 UBTC from a 10.2 to 11 USDC budget: the 5% stop rests 0.00011 x 87400 = 9.614.
        pytest.param("hyperliquid", "40.8", 5, "92000", {}, id="hyperliquid-92000-budget-10.2"),
        pytest.param("hyperliquid", "42.4", 5, "92000", {}, id="hyperliquid-92000-budget-10.6"),
        pytest.param("hyperliquid", "44", 5, "92000", {}, id="hyperliquid-92000-budget-11"),
        # 0.0001 BTC from a 9.3 to 12 USDT budget: net of the 0.1% fee, the protected lot rounds to 0.
        pytest.param("hollaex", "37.2", 5, "90000", ONE_STEP_TERMS, id="hollaex-lot-budget-9.3"),
        pytest.param("hollaex", "42", 5, "90000", ONE_STEP_TERMS, id="hollaex-lot-budget-10.5"),
        pytest.param("hollaex", "48", 5, "90000", ONE_STEP_TERMS, id="hollaex-lot-budget-12"),
    ],
)
def test_a_buy_its_wallet_rule_refuses_is_skipped_before_any_intent_as_the_preview_says(
    home, fresh_keyring, monkeypatch, venue, balance, stop_pct, close, terms
):
    bars = _bars(close)
    _ready(home, monkeypatch, venue, terms, bars)
    _arm(home, venue, balance=balance, stop_pct=stop_pct)
    preview = paper_app.project_armed_size_preview(home, venue=venue, pair=MARKETS[venue], now=T1)

    assert _tick(venue, bars) == 0

    detail = _detail(home)
    assert preview["would_skip"] == detail["entry_skipped"] == "minimum_not_met"
    # The journaled skip carries the preview's own figures, digit for digit.
    assert (detail["cash_for_cap"], detail["costmin"], detail["ordermin"]) == (
        preview["budget"],
        preview["min_notional"],
        preview["min_quantity"],
    )
    assert (detail["sized_qty"], detail["sized_notional"]) == (preview["qty"], preview["notional"])
    assert (detail["entry_qty"], detail["intent_refused"], detail["metadata_refusal"]) == ("0", None, None)
    assert _committed(home) == set() and read_obligations(home).unresolved == ()
    _unchanged(home, venue, balance)


@pytest.mark.parametrize(
    ("venue", "balance", "stop_pct", "close", "terms", "skip"),
    [
        pytest.param("hyperliquid", "44", 10, "90000", {}, "minimum_not_met", id="hyperliquid-refused"),
        pytest.param("hyperliquid", "48", 10, "90000", {}, None, id="hyperliquid-taken"),
        pytest.param("hollaex", "48", 5, "90000", ONE_STEP_TERMS, "minimum_not_met", id="hollaex-refused"),
        pytest.param("hollaex", "72.4", 5, "90000", ONE_STEP_TERMS, None, id="hollaex-taken"),
    ],
)
def test_a_pack_not_yet_armed_previews_the_skip_its_first_tick_journals(
    home, fresh_keyring, monkeypatch, venue, balance, stop_pct, close, terms, skip
):
    bars = _bars(close)
    _ready(home, monkeypatch, venue, terms, bars)
    draft = paper_app.project_pack_size_preview(
        home, venue=venue, pack=_pack(venue, stop_pct=stop_pct), paper_balance=D(balance), now=T1
    )
    _arm(home, venue, balance=balance, stop_pct=stop_pct)

    assert _tick(venue, bars) == 0

    detail = _detail(home)
    assert draft["would_skip"] == detail.get("entry_skipped") == skip
    assert (draft["budget"], draft["qty"]) == (
        (detail["cash_for_cap"], detail["sized_qty"])
        if skip
        else (draft["budget"], _wallet(home, venue)["recent_fills"][0]["qty"])
    )


@pytest.mark.parametrize(
    ("venue", "balance", "stop_pct", "close", "terms", "lot"),
    [
        # 0.00013 UBTC from 12 USDC: the 10% stop rests 0.00013 x 81000 = 10.53.
        pytest.param("hyperliquid", "48", 10, "90000", {}, "0.00013", id="hyperliquid-stop-notional-10.53"),
        # 0.00012 UBTC from 11.06 USDC: the 5% stop rests 0.00012 x 87400 = 10.488.
        pytest.param("hyperliquid", "44.24", 5, "92000", {}, "0.00012", id="hyperliquid-92000-budget-11.06"),
        # 0.0002 BTC from 18.1 USDT: 0.0001 left to protect after the fee.
        pytest.param("hollaex", "72.4", 5, "90000", ONE_STEP_TERMS, "0.0001", id="hollaex-lot-budget-18.1"),
    ],
)
def test_a_buy_its_wallet_rule_takes_is_bought_with_no_skip(
    home, fresh_keyring, monkeypatch, venue, balance, stop_pct, close, terms, lot
):
    bars = _bars(close)
    _ready(home, monkeypatch, venue, terms, bars)
    _arm(home, venue, balance=balance, stop_pct=stop_pct)
    preview = paper_app.project_armed_size_preview(home, venue=venue, pair=MARKETS[venue], now=T1)

    assert _tick(venue, bars) == 0

    detail = _detail(home)
    assert preview["would_skip"] is None and "entry_skipped" not in detail
    [buy] = _wallet(home, venue)["recent_fills"]
    [stop] = _wallet(home, venue)["open_orders"]
    assert buy["qty"] == preview["qty"] and D(buy["managed_qty"]) == D(stop["qty"]) == D(lot)


def test_a_buy_its_wallet_refuses_for_cash_is_journaled_as_refused_and_retired(
    home, fresh_keyring, monkeypatch, capsys
):
    # The whole 100 USDC sizes 0.0011 UBTC at bar 1's 90000; the wallet prices it from the forming
    # bar's 91000, 91045 after slippage: 100.1495 plus its fee, more than the wallet holds.
    bars = _bars("90000", forming="91000")
    _ready(home, monkeypatch, "hyperliquid", {}, bars)
    _arm(home, "hyperliquid", balance="100", stop_pct=5, cap=100)

    assert _tick("hyperliquid", bars) == 0

    detail = _detail(home)
    assert (detail["entry_qty"], detail["intent_refused"]) == ("0", "insufficient_funds")
    assert "entry_skipped" not in detail
    assert "venue refused: insufficient_funds" in capsys.readouterr().out
    # Retired as refused once journaled: nothing executed, and nothing is left to hold entries.
    assert len(_committed(home)) == 1 and read_obligations(home).unresolved == ()
    _unchanged(home, "hyperliquid", "100")


def test_a_buy_its_wallet_refuses_for_its_terms_is_journaled_with_that_refusal(
    home, fresh_keyring, monkeypatch, capsys
):
    bars = _bars("90000")
    _ready(home, monkeypatch, "hyperliquid", {}, bars)
    _arm(home, "hyperliquid", balance="48", stop_pct=10)

    def stale(self, coid, qty, stop, *, pair, order=None):
        raise InstrumentMetadataError(METADATA_STALE, self.venue, pair, "terms went stale")

    monkeypatch.setattr(PaperVenue, "place_entry_with_stop", stale)
    assert _tick("hyperliquid", bars) == 0

    detail = _detail(home)
    assert (detail["entry_qty"], detail["metadata_refusal"]) == ("0", METADATA_STALE)
    assert "entry signal, no simulated buy: instrument rules unavailable or invalid" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("venue", "budget", "stop_pct", "close", "terms"),
    [
        pytest.param("hyperliquid", "11", 10, "90000", {}, id="hyperliquid-refused"),
        pytest.param("hyperliquid", "12", 10, "90000", {}, id="hyperliquid-taken"),
        pytest.param("hollaex", "12", 5, "90000", ONE_STEP_TERMS, id="hollaex-refused"),
        pytest.param("hollaex", "18.1", 5, "90000", ONE_STEP_TERMS, id="hollaex-taken"),
    ],
)
def test_the_preview_skips_exactly_the_buys_its_debit_says_the_wallet_takes_nothing_for(
    home, monkeypatch, venue, budget, stop_pct, close, terms
):
    mocked(monkeypatch, **terms)
    rules = expanded_spot.refresh(home, venue, MARKETS[venue], now=T1)
    close, budget = D(close), D(budget)
    stop = close * (1 - D(stop_pct) / 100)
    qty, _notional, skip = paper_app._tick_entry(budget, close, rules, venue, fill_close=close, stop=stop)
    debit = paper_app._wallet_entry_debit(venue, qty, close, rules, budget, stop=stop)
    try:
        price, _lot, _trigger, _base_fee, quote_fee = rules.entry(qty, close, SLIP, stop)
        taken = price * qty + quote_fee
    except ValueError:
        taken = D(0)
    assert debit == taken
    assert (skip == "minimum_not_met") == (debit == 0)
