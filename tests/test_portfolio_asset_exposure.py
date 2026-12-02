"""Account-wide paper exposure by asset, at the last paper fill price, against each wallet's value.

``GET /api/v1/portfolio/exposure`` (``project_asset_exposure``) sums, per venue,
coin and quote, what the armed paper runs own in the M30.1 ledger, values it at
the ledger's mark (the newest paper fill on the pair) and sets it against the
venue's paper wallet value as Portfolio history replays it.

The contract pinned here:

  1. A hand-worked fixture: two venues, three runs on one of them, an outside
     buy (external inventory), an older wallet's unlinked stop fill, and a run
     with no fill.
  2. Each row's quantity and mark are the ledger's, so the two never disagree;
     the wallet value is Portfolio history's replay of that wallet.
  3. Amounts in different quotes are never added: a coin priced in USD and in
     USDT is two rows, each against its own wallet value.
  4. Unknowns stay unknown: no fill, no wallet value, a wallet worth nothing,
     an uncertain holding, coins the wallet doesn't hold: never 0. An unknown
     funder never makes the wallet value unknown.
  5. Partial, ambiguous or mismatched figures are never shown as exact, and
     the rows and the wallet value come from one read of the wallet.
  6. The route: the session gate, a 400 and a 404 in the house shape, no
     exception text, a read off the event loop that writes nothing, and the
     pinned ``/paper/details`` and Portfolio history bodies left as they are.

Prices are fixture data on a synthetic clock. Nothing here is market
performance.
"""

from __future__ import annotations

import json
import threading
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal, localcontext
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.application.paper import (
    asset_exposure_share,
    project_asset_exposure,
    project_paper_pnl_ledger,
    project_portfolio_history,
)
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_paper_pnl_reconciles_with_balance import _engine_run

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000
T_ARM = 1_772_400_000
T_FILL = 1_772_409_600
EXPOSURE_KEYS = {
    "schema_version",
    "mode",
    "presentation",
    "label",
    "mark_source",
    "share_step",
    "venue",
    "wallets",
    "assets",
}
ROW_KEYS = {
    "venue",
    "asset",
    "wallet_asset",
    "quote",
    "pairs",
    "owned_qty",
    "marks",
    "value",
    "value_reason",
    "share",
    "share_reason",
    "figures",
    "reasons",
    "wallet_qty",
    "held_by_all_runs",
    "runs",
}
SHARE_STEP = Decimal("1E-18")


# ---- fixtures ------------------------------------------------------------------


def _armed(pack_id: str, venue: str, pair: str, cash: str, *, at: int = T_ARM) -> kb_config.ArmedPack:
    return kb_config.ArmedPack(
        pack_path=f"/packs/{pack_id}.json",
        pack_sha256="0" * 64,
        pack_id=pack_id,
        pack_version="1.0.0",
        venue=venue,
        pair=pair,
        cap=Decimal(50),
        stop=Decimal(5),
        mode="paper",
        starting_cash=Decimal(cash),
        requires_license=False,
        armed_at_ts=at,
    )


def _arm(home: Path, *armed: kb_config.ArmedPack) -> None:
    kb_config.save_config(home, kb_config.Config(armed=list(armed)))


def _at(hour: int) -> int:
    """A fill time: ``hour`` hours after T_FILL, in milliseconds."""
    return T_FILL * 1000 + hour * HOUR_MS


def _fill(coid: str, pair: str, side: str, qty: str, price: str, fee: str, hour: int, **extra: object) -> dict:
    return {
        "id": coid,
        "coid": coid,
        "pair": pair,
        "side": side,
        "qty": qty,
        "price": price,
        "ts_ms": _at(hour),
        "fee": fee,
        **extra,
    }


def _wallet(home: Path, venue: str, balances: dict[str, str], fills: list[dict]) -> None:
    path = home / "run" / f"paper-{venue}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {"venue": venue, "balances": balances, "open_orders": [], "recent_fills": fills}
    path.write_text(json.dumps(state), encoding="utf-8")


def _tick(hour: int, *, venue: str, pack: str, pair: str, **detail: object) -> dict:
    ts = T_FILL + hour * 3600
    body = {"pair": pair, "mode": "paper", "entry_qty": "0", "exit_qty": "0", "stop_qty": "0", **detail}
    return {"ts": ts, "kind": "tick", "venue": venue, "pack": pack, "bar_ts": ts * 1000, "detail": body}


def _journal(home: Path, *records: dict) -> None:
    path = home / "journal" / "2026-03.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")


def _two_venues(home: Path) -> None:
    """The hand-worked fixture.

    Kraken, one USD wallet funded once with 1000 USD by ``sui-a`` (armed first):

    1. ``sui-a`` buys 100 SUI at 2.00, fee 0.80 (USD 799.20).
    2. ``ada-b`` buys 200 ADA at 0.50, fee 0.40 (USD 698.80).
    3. Someone else's 10 SUI at 2.10, fee 0.084, under a coid no run journaled:
       external inventory (USD 677.716).
    4. ``ada-b``'s stop fires: 200 ADA at 0.45, fee 0.36, written as an older
       wallet wrote stop fills, naming no order, and journaled as
       ``stop_qty "0"``. No run links it (USD 767.356, ADA 0).
    5. ``sui-a`` sells 40 SUI at 2.50, fee 0.40 (USD 866.956, SUI 70).

    ``dot-c`` (DOTUSD) is armed there too and has never filled.

    Coinbase, a USD wallet of its own, funded with 2012 USD by ``eth-d``, which
    buys 0.5 ETH at 2000 for a fee of 12 (USD 1000).
    """
    _arm(
        home,
        _armed("sui-a", "kraken", "SUIUSD", "1000"),
        _armed("ada-b", "kraken", "ADAUSD", "500"),
        _armed("dot-c", "kraken", "DOTUSD", "250"),
        _armed("eth-d", "coinbase", "ETH-USD", "2012"),
    )
    _wallet(
        home,
        "kraken",
        {"USD": "866.956", "SUI": "70", "ADA": "0"},
        [
            _fill("A1", "SUIUSD", "buy", "100", "2.00", "0.80", 1),
            _fill("B1", "ADAUSD", "buy", "200", "0.50", "0.40", 2),
            _fill("outside-1", "SUIUSD", "buy", "10", "2.10", "0.084", 3),
            _fill("S-legacy", "ADAUSD", "sell", "200", "0.45", "0.36", 4, kind="stop"),
            _fill("X1", "SUIUSD", "sell", "40", "2.50", "0.40", 5),
        ],
    )
    _wallet(home, "coinbase", {"USD": "1000", "ETH": "0.5"}, [_fill("D1", "ETH-USD", "buy", "0.5", "2000", "12", 2)])
    _journal(
        home,
        _tick(1, venue="kraken", pack="sui-a", pair="SUIUSD", entry_qty="100", entry_coid="A1"),
        _tick(1, venue="kraken", pack="dot-c", pair="DOTUSD"),
        _tick(2, venue="kraken", pack="ada-b", pair="ADAUSD", entry_qty="200", entry_coid="B1"),
        _tick(2, venue="coinbase", pack="eth-d", pair="ETH-USD", entry_qty="0.5", entry_coid="D1"),
        _tick(4, venue="kraken", pack="ada-b", pair="ADAUSD"),  # an older tick: the stop-out as stop_qty "0"
        _tick(5, venue="kraken", pack="sui-a", pair="SUIUSD", reason="close", close_coid="X1", exit_qty="40"),
    )


def _rows(body: dict) -> dict[tuple[str, str, str], dict]:
    return {(row["venue"], row["asset"], row["quote"]): row for row in body["assets"]}


def _wallets(body: dict) -> dict[tuple[str, str], dict]:
    return {(w["venue"], w["quote"]): w for w in body["wallets"]}


def _share(value: str, wallet_value: str) -> str:
    """A share worked by hand: the ratio, rounded half to even to 18 places, trailing zeros dropped."""
    text = format((Decimal(value) / Decimal(wallet_value)).quantize(SHARE_STEP), "f")
    return text.rstrip("0").rstrip(".")


# ---- 1: the hand-worked fixture --------------------------------------------------


def test_exposure_by_asset_matches_a_hand_worked_two_venue_fixture(home: Path) -> None:
    _two_venues(home)

    body = project_asset_exposure(home)

    assert body is not None and set(body) == EXPOSURE_KEYS
    assert (body["mode"], body["presentation"], body["label"], body["mark_source"]) == (
        "paper",
        "simulated",
        "paper, last fill mark",
        "last_paper_fill",
    )
    assert body["share_step"] == "0.000000000000000001" and body["venue"] is None
    # Declared (config) order: kraken's runs, then coinbase's.
    assert [(r["venue"], r["asset"], r["quote"]) for r in body["assets"]] == [
        ("kraken", "SUI", "USD"),
        ("kraken", "ADA", "USD"),
        ("kraken", "DOT", "USD"),
        ("coinbase", "ETH", "USD"),
    ]
    assert all(set(row) == ROW_KEYS for row in body["assets"])

    # Kraken's wallet value, replayed: 866.956 USD cash + 70 SUI x 2.50 + 0 ADA x 0.45.
    wallets = _wallets(body)
    assert wallets[("kraken", "USD")] == {
        "venue": "kraken",
        "quote": "USD",
        "equity": "1041.956",
        "equity_ts_ms": _at(5),
        "equity_reason": None,
        "reasons": [],
    }
    # Coinbase: 1000 USD cash + 0.5 ETH x 2000.
    assert (wallets[("coinbase", "USD")]["equity"], wallets[("coinbase", "USD")]["equity_ts_ms"]) == ("2000", _at(2))

    rows = _rows(body)
    sui = rows[("kraken", "SUI", "USD")]
    # sui-a bought 100 and sold 40: it owns 60. The outside 10 SUI are in the wallet, never in the row.
    assert (sui["owned_qty"], sui["wallet_qty"], sui["held_by_all_runs"]) == ("60", "70", "60")
    assert sui["marks"] == [
        {"pair": "SUIUSD", "source": "last_paper_fill", "price": "2.5", "ts_ms": _at(5), "side": "sell"}
    ]
    assert (sui["value"], sui["value_reason"]) == ("150", None)
    assert (sui["share"], sui["share_reason"]) == (_share("150", "1041.956"), None)
    # 150 / 1041.956 = 0.1439600136666039640829..., half to even at the 18th place.
    assert sui["share"] == "0.143960013666603964"
    assert (sui["figures"], sui["reasons"]) == ("exact", [])
    assert [r["pack_id"] for r in sui["runs"]] == ["sui-a"]

    ada = rows[("kraken", "ADA", "USD")]
    # ada-b's own fills hold 200 ADA, the wallet none: never clamped, flagged, never exact.
    assert (ada["owned_qty"], ada["wallet_qty"]) == ("200", "0")
    assert ada["marks"][0]["price"] == "0.45" and ada["marks"][0]["ts_ms"] == _at(4)
    # No value or share is put on coins the wallet doesn't hold (200 x 0.45 would read 90, 8.64%).
    assert (ada["value"], ada["value_reason"]) == (None, "owned_exceeds_wallet")
    assert (ada["share"], ada["share_reason"]) == (None, "value_unknown")
    assert ada["figures"] == "not_exact"
    assert ada["reasons"] == ["owned_exceeds_wallet", "unlinked_sale"]
    (run,) = ada["runs"]
    assert (run["owned_qty"], run["wallet_qty"], run["shortfall"]) == ("200", "0", "200")
    # The run itself is flagged, so the screen can name it: its own fills exceed the wallet, and a sale isn't linked.
    assert (run["journal_qty"], run["reasons"]) == ("200", ["owned_exceeds_wallet", "unlinked_sale"])

    dot = rows[("kraken", "DOT", "USD")]
    # No fill on DOTUSD: no price, so its value and share are not known. Never 0.
    assert (dot["owned_qty"], dot["marks"]) == ("0", [])
    assert (dot["value"], dot["value_reason"]) == (None, "no_fill")
    assert (dot["share"], dot["share_reason"]) == (None, "value_unknown")

    eth = rows[("coinbase", "ETH", "USD")]
    assert (eth["owned_qty"], eth["value"], eth["share"], eth["figures"]) == ("0.5", "1000", "0.5", "exact")


def test_the_wallet_value_is_portfolio_historys_replay_of_each_wallet(home: Path) -> None:
    _two_venues(home)

    body = project_asset_exposure(home)
    history = project_portfolio_history(home)

    assert body is not None
    # Portfolio history adds the USD wallets of both venues; each wallet here is one of its two parts.
    total = sum(Decimal(w["equity"]) for w in body["wallets"] if w["quote"] == "USD")
    assert history["equity_by_quote"]["USD"][-1]["value"] == str(total) == "3041.956"
    # With one venue, the wallet's value is Portfolio history's total, point for point at the end.
    kraken_only = project_asset_exposure(home, venue="kraken")
    assert kraken_only is not None and [w["venue"] for w in kraken_only["wallets"]] == ["kraken"]
    assert _wallets(kraken_only)[("kraken", "USD")]["equity"] == "1041.956"


# ---- 2: the ledger and this view never disagree ------------------------------------


def _assert_rows_agree_with_the_ledger(home: Path, body: dict) -> None:
    from krellbot.application.paper import base_quote

    for venue in {row["venue"] for row in body["assets"]}:
        ledger = project_paper_pnl_ledger(home, venue=venue)
        assert ledger is not None
        armed = [run for run in ledger["runs"] if run["armed"]]
        for row in (r for r in body["assets"] if r["venue"] == venue):
            runs = [run for run in armed if base_quote(run["pair"]) == (row["wallet_asset"], row["quote"])]
            assert runs, row
            assert Decimal(row["owned_qty"]) == sum(Decimal(run["owned_qty"]) for run in runs)
            assert [r["owned_qty"] for r in row["runs"]] == [run["owned_qty"] for run in runs]
            ledger_marks = {run["pair"]: run["mark"] for run in runs if run["mark"] is not None}
            assert {m["pair"]: m for m in row["marks"]} == {
                pair: {"pair": pair, **{k: mark[k] for k in ("source", "price", "ts_ms", "side")}}
                for pair, mark in ledger_marks.items()
            }
            assert row["asset"] == runs[0]["base"]


def test_each_assets_quantity_and_mark_are_the_ledgers_on_the_hand_worked_fixture(home: Path) -> None:
    _two_venues(home)

    body = project_asset_exposure(home)

    assert body is not None
    _assert_rows_agree_with_the_ledger(home, body)


def test_each_assets_quantity_and_mark_are_the_ledgers_on_an_engine_run(home: Path) -> None:
    wallet = _engine_run(home, btc_too=True)

    body = project_asset_exposure(home)

    assert body is not None
    _assert_rows_agree_with_the_ledger(home, body)
    rows = _rows(body)
    for base in ("ETH", "BTC"):
        row = rows[("coinbase", base, "USD")]
        # Two armed runs share the Coinbase wallet; each coin is one run's, held in full.
        assert row["owned_qty"] == row["wallet_qty"] == str(Decimal(wallet["balances"][base]).normalize())
        assert row["figures"] == "exact"
        assert row["value"] == str(Decimal(row["owned_qty"]) * Decimal(row["marks"][0]["price"]))
    (value,) = body["wallets"]
    assert value["equity"] == project_portfolio_history(home)["equity_by_quote"]["USD"][-1]["value"]
    shares = sum(Decimal(rows[("coinbase", b, "USD")]["share"]) for b in ("ETH", "BTC"))
    cash = Decimal(wallet["balances"]["USD"])
    # The coins' shares and the cash's share make up the whole wallet (to the 18th place).
    assert abs(shares + cash / Decimal(value["equity"]) - 1) <= Decimal("2E-18")


# ---- 3: quotes are never mixed -----------------------------------------------------


def _usd_and_usdt(home: Path, *, usdt_balance: str | None = "397") -> None:
    """Coinbase ETH priced in USD (0.2 at 2000) and in USDT (0.3 at 2010), no fees, one wallet."""
    _arm(home, _armed("eth-usd", "coinbase", "ETH-USD", "1000"), _armed("eth-usdt", "coinbase", "ETH-USDT", "1000"))
    balances = {"USD": "600", "ETH": "0.5"}
    if usdt_balance is not None:
        balances["USDT"] = usdt_balance
    _wallet(
        home,
        "coinbase",
        balances,
        [
            _fill("U1", "ETH-USD", "buy", "0.2", "2000", "0", 1),
            _fill("T1", "ETH-USDT", "buy", "0.3", "2010", "0", 2),
        ],
    )
    _journal(
        home,
        _tick(1, venue="coinbase", pack="eth-usd", pair="ETH-USD", entry_qty="0.2", entry_coid="U1"),
        _tick(2, venue="coinbase", pack="eth-usdt", pair="ETH-USDT", entry_qty="0.3", entry_coid="T1"),
    )


def test_a_coin_priced_in_two_quotes_is_two_rows_and_never_one_sum(home: Path) -> None:
    _usd_and_usdt(home)

    body = project_asset_exposure(home)

    assert body is not None
    rows = _rows(body)
    assert set(rows) == {("coinbase", "ETH", "USD"), ("coinbase", "ETH", "USDT")}
    usd, usdt = rows[("coinbase", "ETH", "USD")], rows[("coinbase", "ETH", "USDT")]
    # Each against its own wallet value in its own quote: 600 + 0.2 x 2000, and 397 + 0.3 x 2010.
    assert (usd["owned_qty"], usd["value"], usd["share"]) == ("0.2", "400", "0.4")
    assert (usdt["owned_qty"], usdt["value"], usdt["share"]) == ("0.3", "603", "0.603")
    wallets = _wallets(body)
    assert (wallets[("coinbase", "USD")]["equity"], wallets[("coinbase", "USDT")]["equity"]) == ("1000", "1000")
    # Nothing adds the two quotes: no row worth 1003 of anything, no wallet worth 2000, one value per quote.
    assert [w["quote"] for w in body["wallets"]] == ["USD", "USDT"]
    assert {row["value"] for row in body["assets"]} == {"400", "603"}
    assert {w["equity"] for w in body["wallets"]} == {"1000"}
    # Both rows see the whole wallet's ETH and every run's fills of it, so a shortfall across quotes shows.
    assert usd["held_by_all_runs"] == usdt["held_by_all_runs"] == "0.5" == usd["wallet_qty"]


def test_a_quote_whose_wallet_value_is_unknown_leaves_only_that_quotes_shares_unknown(home: Path) -> None:
    _usd_and_usdt(home, usdt_balance=None)

    body = project_asset_exposure(home)

    assert body is not None
    rows, wallets = _rows(body), _wallets(body)
    # The wallet holds no USDT, so the USDT deposit can't be read back: no value, never a USD one instead.
    assert (wallets[("coinbase", "USDT")]["equity"], wallets[("coinbase", "USDT")]["equity_reason"]) == (
        None,
        "deposit_unknown",
    )
    usdt = rows[("coinbase", "ETH", "USDT")]
    assert (usdt["value"], usdt["share"], usdt["share_reason"]) == ("603", None, "deposit_unknown")
    assert rows[("coinbase", "ETH", "USD")]["share"] == "0.4"


# ---- 4: unknowns stay unknown -------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "wallet_value", "expected"),
    [
        (None, Decimal(100), (None, "value_unknown")),
        (Decimal(5), None, (None, "wallet_value_unknown")),
        (Decimal(5), Decimal(0), (None, "wallet_value_not_positive")),
        (Decimal(0), Decimal(0), (None, "wallet_value_not_positive")),
        (Decimal(5), Decimal(-10), (None, "wallet_value_not_positive")),
        (Decimal(0), Decimal(100), (Decimal(0), None)),
        (Decimal(1), Decimal(3), (Decimal("0.333333333333333333"), None)),
        (Decimal(2), Decimal(3), (Decimal("0.666666666666666667"), None)),
        # Exact ties at the 19th place round to the even 18th digit: half up would give 1E-18 and 3E-18.
        (Decimal("5E-19"), Decimal(1), (Decimal(0), None)),
        (Decimal("2.5E-18"), Decimal(1), (Decimal("2E-18"), None)),
        (Decimal("1.5E-18"), Decimal(1), (Decimal("2E-18"), None)),
    ],
)
@pytest.mark.parametrize("caller_rounding", [None, ROUND_HALF_UP, ROUND_UP])
def test_a_share_is_a_decimal_ratio_and_unknown_whenever_either_side_is(
    value: Decimal | None,
    wallet_value: Decimal | None,
    expected: tuple[Decimal | None, str | None],
    caller_rounding: str | None,
) -> None:
    # Whatever rounding the calling thread's context has, the share rounds half to even.
    with localcontext() as ctx:
        if caller_rounding is not None:
            ctx.rounding = caller_rounding
        share, reason = asset_exposure_share(value, wallet_value)
    assert (share, reason) == expected
    assert share is None or isinstance(share, Decimal)


def test_an_armed_run_with_no_wallet_yet_has_no_value_and_no_share(home: Path) -> None:
    _arm(home, _armed("eth-d", "coinbase", "ETH-USD", "1000"))

    body = project_asset_exposure(home)

    assert body is not None
    (row,) = body["assets"]
    assert (row["owned_qty"], row["value"], row["share"], row["share_reason"]) == ("0", None, None, "value_unknown")
    assert (row["figures"], row["wallet_qty"]) == ("exact", None)
    (value,) = body["wallets"]
    assert (value["equity"], value["equity_reason"]) == (None, "no_fills")


def test_an_unknown_funder_never_makes_the_wallet_value_unknown(home: Path) -> None:
    _two_venues(home)
    # The run that funded Kraken's wallet is no longer armed: the ledger can't know the starting cash.
    config = kb_config.load_config(home)
    config.armed = [armed for armed in config.armed if armed.pack_id != "sui-a"]
    kb_config.save_config(home, config)
    ledger = project_paper_pnl_ledger(home, venue="kraken")
    assert ledger is not None and ledger["wallet"]["starting_cash_reason"] == "funder_stopped"

    body = project_asset_exposure(home, venue="kraken")

    assert body is not None
    # The wallet's value reads its deposit back from the wallet itself, whoever funded it.
    assert _wallets(body)[("kraken", "USD")]["equity"] == "1041.956"
    rows = _rows(body)
    # A stopped run's coins stay in the wallet's value, never in a row.
    assert set(rows) == {("kraken", "ADA", "USD"), ("kraken", "DOT", "USD")}
    # Any share still unknown here is unknown for its own row's reason, never for the wallet's value.
    assert {row["share_reason"] for row in rows.values()} == {"value_unknown"}


def test_a_venue_with_no_armed_paper_run_is_none_and_an_empty_home_has_no_rows(home: Path) -> None:
    assert project_asset_exposure(home) == {
        "schema_version": "1",
        "mode": "paper",
        "presentation": "simulated",
        "label": "paper, last fill mark",
        "mark_source": "last_paper_fill",
        "share_step": "0.000000000000000001",
        "venue": None,
        "wallets": [],
        "assets": [],
    }
    _two_venues(home)
    assert project_asset_exposure(home, venue="binance") is None
    live = _armed("live-eth", "binance", "ETHUSDT", "1000")
    live.mode = "live"
    config = kb_config.load_config(home)
    config.armed.append(live)
    kb_config.save_config(home, config)
    # A live arm is never read.
    assert project_asset_exposure(home, venue="binance") is None


# ---- 5: never shown as exact when it isn't --------------------------------------------


def test_unreadable_order_records_leave_every_coin_on_the_venue_not_exact(home: Path) -> None:
    _two_venues(home)
    (home / "ops.sqlite").write_bytes(b"this is not a database at all")

    body = project_asset_exposure(home, venue="kraken")

    assert body is not None
    for row in body["assets"]:
        assert row["figures"] == "not_exact" and "order_records_unreadable" in row["reasons"], row["asset"]


def test_an_older_journal_without_mode_leaves_the_coin_ambiguous_never_exact(home: Path) -> None:
    _two_venues(home)
    path = home / "journal" / "2026-03.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for record in lines:
        if record["pack"] == "sui-a":
            del record["detail"]["mode"]  # written before ticks recorded their mode
    path.write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")

    sui = _rows(project_asset_exposure(home, venue="kraken") or {"assets": []})[("kraken", "SUI", "USD")]

    assert sui["figures"] == "not_exact" and "journal_ambiguous" in sui["reasons"]
    # The ledger credits an ambiguous run nothing, and so does this row's quantity, under "not exact".
    assert sui["owned_qty"] == "0"
    # Its coins are still in the wallet, so a value or share from that 0 would understate it: neither is known.
    assert (sui["value"], sui["value_reason"]) == (None, "holding_unknown")
    assert (sui["share"], sui["share_reason"]) == (None, "value_unknown")


def test_a_fill_linked_to_two_runs_leaves_the_holding_unknown_never_a_smaller_value(home: Path) -> None:
    _two_venues(home)
    # A stopped run's older tick names sui-a's entry coid: the ledger gives that fill to neither run.
    _journal(home, _tick(0, venue="kraken", pack="old-sui", pair="SUIUSD", entry_qty="100", entry_coid="A1"))
    ledger = project_paper_pnl_ledger(home, venue="kraken")
    assert ledger is not None and "fill_linked_to_two_runs" in ledger["notes"]

    body = project_asset_exposure(home, venue="kraken")

    assert body is not None
    for row in body["assets"]:
        assert row["figures"] == "not_exact" and "fill_linked_to_two_runs" in row["reasons"], row["asset"]
        # The DOT row has no fill at all; every other row's holding isn't certain.
        assert row["value"] is None and row["share"] is None, row["asset"]
    sui = _rows(body)[("kraken", "SUI", "USD")]
    assert sui["value_reason"] == "holding_unknown"


def test_a_journal_that_disagrees_with_the_fills_alone_makes_the_row_not_exact(home: Path) -> None:
    _usd_and_usdt(home)
    # The journal says a second entry of 0.1 ETH executed, but no fill exists for it: fills 0.2, journal 0.3.
    _journal(home, _tick(3, venue="coinbase", pack="eth-usd", pair="ETH-USD", entry_qty="0.1", entry_coid="never"))

    eth = _rows(project_asset_exposure(home) or {"assets": []})[("coinbase", "ETH", "USD")]

    (run,) = eth["runs"]
    assert (run["owned_qty"], run["journal_qty"], run["reasons"]) == ("0.2", "0.3", ["journal_differs"])
    assert (eth["figures"], eth["reasons"]) == ("not_exact", ["journal_differs"])
    # Every ETH in the wallet is some run's own fill, so the extra 0.1 can't be hiding there: the fills' quantity
    # keeps its value, flagged.
    assert (eth["wallet_qty"], eth["held_by_all_runs"]) == ("0.5", "0.5")
    assert (eth["owned_qty"], eth["value"], eth["value_reason"]) == ("0.2", "400", None)


def test_a_journal_above_the_fills_while_the_wallet_holds_unexplained_coins_leaves_the_holding_unknown(
    home: Path,
) -> None:
    _two_venues(home)
    # The journal says a second entry of 50 executed, but no fill links to it: fills 60, journal 110. The wallet
    # holds 70 SUI, 10 of them from a fill no run links, which could be part of that entry.
    _journal(home, _tick(6, venue="kraken", pack="sui-a", pair="SUIUSD", entry_qty="50", entry_coid="never-filled"))

    sui = _rows(project_asset_exposure(home, venue="kraken") or {"assets": []})[("kraken", "SUI", "USD")]

    (run,) = sui["runs"]
    assert (run["owned_qty"], run["journal_qty"], run["reasons"]) == ("60", "110", ["journal_differs"])
    assert (sui["figures"], sui["reasons"]) == ("not_exact", ["journal_differs"])
    assert (sui["owned_qty"], sui["wallet_qty"], sui["held_by_all_runs"]) == ("60", "70", "60")
    assert (sui["value"], sui["value_reason"], sui["share"]) == (None, "holding_unknown", None)


def test_a_journal_coid_that_no_fill_carries_never_reads_as_a_zero_holding(home: Path) -> None:
    _arm(home, _armed("sui-a", "kraken", "SUIUSD", "1000"))
    _wallet(home, "kraken", {"USD": "799.20", "SUI": "100"}, [_fill("A1", "SUIUSD", "buy", "100", "2.00", "0.80", 1)])
    # A hand-edited journal: the entry is recorded, but under a coid the fill doesn't carry.
    _journal(home, _tick(1, venue="kraken", pack="sui-a", pair="SUIUSD", entry_qty="100", entry_coid="A1-other"))

    body = project_asset_exposure(home)

    assert body is not None
    (sui,) = body["assets"]
    # The run's linked fills say 0, its journal 100, and the wallet holds 100 SUI no run's fills explain.
    assert (sui["owned_qty"], sui["wallet_qty"], sui["runs"][0]["journal_qty"]) == ("0", "100", "100")
    # Never "0.00 USD" or "0.00%": the holding isn't known.
    assert (sui["value"], sui["value_reason"]) == (None, "holding_unknown")
    assert (sui["share"], sui["share_reason"]) == (None, "value_unknown")
    assert sui["figures"] == "not_exact" and "journal_differs" in sui["reasons"]
    # The wallet's own value is still known: 799.20 + 100 x 2.00.
    assert _wallets(body)[("kraken", "USD")]["equity"] == "999.2"


def test_one_unreadable_coin_balance_is_not_the_whole_wallet_unreadable(home: Path) -> None:
    _two_venues(home)
    path = home / "run" / "paper-kraken.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["balances"]["SUI"] = "not a number"
    path.write_text(json.dumps(state), encoding="utf-8")

    body = project_asset_exposure(home, venue="kraken")

    assert body is not None
    sui = _rows(body)[("kraken", "SUI", "USD")]
    assert "balance_unreadable" in sui["reasons"] and "wallet_unreadable" not in sui["reasons"]
    assert (sui["value"], sui["value_reason"], sui["share"]) == (None, "balance_unreadable", None)
    # The wallet's cash and fills still read, so its value is known.
    assert _wallets(body)[("kraken", "USD")]["equity"] == "1041.956"


def test_a_wallet_whose_coins_differ_from_its_fills_makes_every_share_there_not_exact(home: Path) -> None:
    _two_venues(home)
    path = home / "run" / "paper-kraken.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["balances"]["SUI"] = "75"  # 5 SUI no fill explains
    path.write_text(json.dumps(state), encoding="utf-8")

    body = project_asset_exposure(home, venue="kraken")

    assert body is not None
    assert _wallets(body)[("kraken", "USD")]["reasons"] == ["wallet_differs_from_fills"]
    for row in body["assets"]:
        assert row["figures"] == "not_exact" and "wallet_differs_from_fills" in row["reasons"], row["asset"]
    # The run's own quantity is still its fills': 60, not the wallet's 75.
    assert _rows(body)[("kraken", "SUI", "USD")]["owned_qty"] == "60"


def test_a_shortfall_across_runs_is_flagged_even_when_no_single_run_exceeds_the_wallet(home: Path) -> None:
    _usd_and_usdt(home)
    path = home / "run" / "paper-coinbase.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["balances"]["ETH"] = "0.4"  # each run's own 0.2 and 0.3 fit, their 0.5 together doesn't
    path.write_text(json.dumps(state), encoding="utf-8")

    rows = _rows(project_asset_exposure(home) or {"assets": []})

    for quote in ("USD", "USDT"):
        row = rows[("coinbase", "ETH", quote)]
        assert row["figures"] == "not_exact" and "owned_exceeds_wallet" in row["reasons"], quote
        assert (row["held_by_all_runs"], row["wallet_qty"]) == ("0.5", "0.4")
        assert (row["value"], row["value_reason"], row["share"]) == (None, "owned_exceeds_wallet", None), quote


def test_a_shortfall_left_unchecked_by_unreadable_order_records_still_puts_no_value_on_it(home: Path) -> None:
    _two_venues(home)
    (home / "ops.sqlite").write_bytes(b"this is not a database at all")

    ada = _rows(project_asset_exposure(home, venue="kraken") or {"assets": []})[("kraken", "ADA", "USD")]

    # The ledger leaves the shortfall unchecked (the exit may be one it can't link), but 200 ADA still exceed 0.
    assert "owned_exceeds_wallet" not in ada["runs"][0]["reasons"] and "wallet_unchecked" in ada["runs"][0]["reasons"]
    assert (ada["value"], ada["value_reason"], ada["share"]) == (None, "owned_exceeds_wallet", None)


def test_a_shortfall_across_runs_left_unchecked_still_puts_no_value_on_it(home: Path) -> None:
    _usd_and_usdt(home)
    (home / "ops.sqlite").write_bytes(b"this is not a database at all")
    path = home / "run" / "paper-coinbase.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["balances"]["ETH"] = "0.4"  # each run's 0.2 and 0.3 fit; together they exceed the wallet
    path.write_text(json.dumps(state), encoding="utf-8")

    rows = _rows(project_asset_exposure(home) or {"assets": []})

    for quote in ("USD", "USDT"):
        row = rows[("coinbase", "ETH", quote)]
        # No run, and no ledger row, says owned_exceeds_wallet: the ledger can't check it without the order records.
        assert "owned_exceeds_wallet" not in row["reasons"], quote
        assert (row["held_by_all_runs"], row["wallet_qty"]) == ("0.5", "0.4")
        assert (row["value"], row["value_reason"], row["share"]) == (None, "owned_exceeds_wallet", None), quote


def test_the_rows_and_the_wallet_value_come_from_one_read_of_the_wallet(home: Path, monkeypatch) -> None:
    from krellbot.application import paper

    _two_venues(home)
    real = paper._read_paper_wallet
    path = home / "run" / "paper-kraken.json"
    reads: list[str] = []

    def read_then_a_tick(home_arg, venue):
        state = real(home_arg, venue)
        reads.append(venue)
        if venue == "kraken" and len(reads) == 1:
            # A tick lands right after the first read of the wallet: sui-a sells 10 more SUI at 3.00. Any later
            # read, by the ledger or by the replay, would see it.
            after = json.loads(path.read_text(encoding="utf-8"))
            after["recent_fills"].append(_fill("X2", "SUIUSD", "sell", "10", "3.00", "0.12", 6))
            after["balances"].update({"USD": "896.836", "SUI": "60"})
            path.write_text(json.dumps(after), encoding="utf-8")
        return state

    monkeypatch.setattr(paper, "_read_paper_wallet", read_then_a_tick)

    body = project_asset_exposure(home, venue="kraken")

    assert body is not None
    assert reads == ["kraken"]  # one read, whoever needs the wallet
    # Rows and value are both from before the tick: 60 SUI at 2.50, exact, against 1041.956 (after it: 1076.836,
    # with the 3.00 sale as the mark and as a sale no run links).
    sui = _rows(body)[("kraken", "SUI", "USD")]
    assert (sui["owned_qty"], sui["marks"][0]["price"], sui["value"]) == ("60", "2.5", "150")
    assert (sui["figures"], sui["reasons"]) == ("exact", [])
    assert _wallets(body)[("kraken", "USD")]["equity"] == "1041.956"
    # And a fresh read sees the tick in both.
    after = project_asset_exposure(home, venue="kraken")
    assert after is not None and _wallets(after)[("kraken", "USD")]["equity"] == "1076.836"


# ---- 6: the route ---------------------------------------------------------------------


def _session(app) -> str:
    _bootstrap_and_get_csrf(app, "boot-test-token")
    return next(iter(app.state.krellbot.sessions))


def _get(app, path: str, *, session: str | None, origin: str = f"http://127.0.0.1:{TEST_PORT}") -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", origin)]
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    status, flat, raw, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    assert [v for k, v in flat if k.lower() == "cache-control"] == ["no-store"] or status == 403
    return status, json.loads(raw)


def _tree(home: Path) -> dict[str, bytes]:
    """Every file under ``home`` with its bytes, but SQLite's ``-shm`` read marks (lock state, not data)."""
    return {
        str(p.relative_to(home)): p.read_bytes() if p.is_file() else b"dir"
        for p in sorted(home.rglob("*"))
        if not p.name.endswith("-shm")
    }


def test_the_route_serves_the_exposure_behind_the_session_gate(home: Path) -> None:
    _two_venues(home)
    app = _build_app(home)
    session = _session(app)
    path = "/api/v1/portfolio/exposure"

    assert _get(app, path, session=None) == (403, {"detail": "session required"})
    assert _get(app, path, session="invented") == (403, {"detail": "session required"})
    assert _get(app, path, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})
    status, body = _get(app, path, session=session)
    assert status == 200 and body == project_asset_exposure(home)
    status, narrowed = _get(app, f"{path}?venue=coinbase", session=session)
    assert status == 200 and narrowed == project_asset_exposure(home, venue="coinbase")
    assert [row["venue"] for row in narrowed["assets"]] == ["coinbase"]


@pytest.mark.parametrize("query", ["venue=", "venue=nowhere", "venue=..%2Fkraken", "venue=Kraken", "venue=kraken%0A"])
def test_a_bad_venue_gets_a_400_in_the_house_error_shape(home: Path, query: str) -> None:
    _two_venues(home)
    app = _build_app(home)

    status, body = _get(app, f"/api/v1/portfolio/exposure?{query}", session=_session(app))

    assert status == 400
    assert body == {
        "schema_version": "1",
        "code": "invalid_venue",
        "detail": "venue must be a known venue id, e.g. coinbase",
    }


def test_a_venue_with_no_armed_paper_run_is_a_404_and_no_venue_is_an_empty_200(home: Path) -> None:
    app = _build_app(home)
    session = _session(app)

    status, body = _get(app, "/api/v1/portfolio/exposure", session=session)
    assert status == 200 and (body["assets"], body["wallets"]) == ([], [])
    _two_venues(home)
    status, body = _get(app, "/api/v1/portfolio/exposure?venue=binance", session=session)
    assert (status, body) == (
        404,
        {"schema_version": "1", "code": "no_paper_run", "detail": "No paper run armed on this venue."},
    )


def test_a_failed_read_answers_a_fixed_message_never_its_text(home: Path, monkeypatch) -> None:
    _two_venues(home)
    app = _build_app(home)
    session = _session(app)

    def boom(*_args, **_kwargs):
        raise RuntimeError(f"Traceback: sqlite3 exploded reading {home}")

    monkeypatch.setattr("krellbot.application.paper.project_asset_exposure", boom)
    status, body = _get(app, "/api/v1/portfolio/exposure", session=session)

    assert (status, body) == (
        500,
        {"schema_version": "1", "code": "exposure_unavailable", "detail": "Krellbot could not read paper exposure."},
    )


@pytest.mark.parametrize("wallet", ["{not json", "[1, 2]"])
def test_a_corrupt_home_never_puts_exception_text_on_the_wire(home: Path, wallet: str) -> None:
    _two_venues(home)
    (home / "ops.sqlite").write_bytes(b"this is not a database at all")
    # Torn, or valid JSON that isn't a wallet: either way it can't be read, never a crash.
    (home / "run" / "paper-kraken.json").write_text(wallet, encoding="utf-8")
    with (home / "journal" / "torn.jsonl").open("w", encoding="utf-8") as fh:
        fh.write('{"kind": "tick", "venue": "kraken", "pack": 7, "detail": []}\n{"torn\n')
    app = _build_app(home)

    status, body = _get(app, "/api/v1/portfolio/exposure", session=_session(app))

    assert status == 200
    kraken = [row for row in body["assets"] if row["venue"] == "kraken"]
    assert kraken and all(row["figures"] == "not_exact" and row["share"] is None for row in kraken)
    # Not "no paper fill yet": the fills just can't be read.
    assert {row["value_reason"] for row in kraken} == {"wallet_unreadable"}
    assert _wallets(body)[("kraken", "USD")]["equity_reason"] == "wallet_unreadable"
    text = json.dumps(body)
    for leak in ("Traceback", "Error", "Exception", "sqlite", "JSONDecode", str(home)):
        assert leak not in text, leak


def test_the_read_runs_off_the_event_loop(home: Path, monkeypatch) -> None:
    _two_venues(home)
    app = _build_app(home)
    session = _session(app)
    threads: list[threading.Thread] = []
    real = project_asset_exposure

    def spy(*args, **kwargs):
        threads.append(threading.current_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr("krellbot.application.paper.project_asset_exposure", spy)
    status, _body = _get(app, "/api/v1/portfolio/exposure", session=session)

    assert status == 200 and len(threads) == 1
    assert threads[0] is not threading.main_thread()


def test_reading_the_exposure_writes_nothing_under_home(home: Path) -> None:
    _engine_run(home, btc_too=True)
    _two_venues_home = home  # the engine's own home, with its order records, journal and wallet
    app = _build_app(_two_venues_home)
    session = _session(app)
    before = _tree(home)

    for path in ("", "?venue=coinbase", "?venue=kraken", "?venue=nowhere"):
        _get(app, f"/api/v1/portfolio/exposure{path}", session=session)
    project_asset_exposure(home)

    assert _tree(home) == before


def test_paper_details_and_portfolio_history_are_unchanged_by_the_exposure(home: Path) -> None:
    _two_venues(home)
    app = _build_app(home)
    session = _session(app)
    reads = ("/api/v1/paper/details", "/api/v1/portfolio/history")
    before = [_get(app, path, session=session) for path in reads]

    _get(app, "/api/v1/portfolio/exposure", session=session)

    after = [_get(app, path, session=session) for path in reads]
    assert after == before
    (details_status, details), (history_status, history) = after
    assert details_status == 200 and history_status == 200
    # Nothing of the exposure is added to either pinned body.
    for body in (details, history):
        assert not {"assets", "wallets", "share_step", "label"} & set(body)
    assert set(history) == {"schema_version", "equity", "equity_by_quote", "deployments"}
