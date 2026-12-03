"""The paper P&L ledger reconciles to the paper wallet, per run and per wallet.

``GET /api/v1/paper/pnl-ledger`` (``project_paper_pnl_ledger``) joins each
paper fill to the run whose journal links it: a buy by ``entry_coid``, a stop
by its ``order_coid`` or ``stop_fill_ids``, an exit by its Outbox exit intent or
``close_coid``. Per run it reports realized P&L at average cost, fees,
unrealized P&L at the last paper fill, starting cash, and owned against
external quantity. Then it checks itself against the wallet.

The contract pinned here:

  1. Realized and unrealized P&L match hand-worked references across buys,
     a partial sale, a stop fill, a full exit and dust.
  2. On a fixture run with real ``PaperVenue`` fills (the engine's own tick
     path), starting cash + realized P&L − fees − cost still held equals the
     wallet's cash to the last digit, and each run's fills hold what its
     journal says it executed. Two runs on one wallet reconcile per wallet.
  3. A difference is flagged with its amount, never hidden.
  4. A requested quantity that never filled is never credited.
  5. A fill no run's journal links is external: no run counts it.
  6. Fees the wallet recorded are 'recorded'; an older fill's fee is
     'derived' exactly as the venue charges it.
  7. A stopped run, no fills, older journals and corrupt fill records are all
     reported, never a crash.
  8. The route: the session gate, a 400 in the house shape, a 404 for a
     selection with no paper run, no exception text, and nothing written.

Prices are fixture data on a synthetic clock. Nothing here is market
performance.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.application.paper import PaperService, project_paper_pnl_ledger
from krellbot.pack.model import Candle
from krellbot.venues.paper import PaperVenue, default_rules
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_paper_run_fills_route import ETH_BREAKOUT, J10_ETH_CANDLES, _seed_rules

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000
# The synthetic clock: armed at T_ARM, every fill after it.
T_ARM = 1_772_400_000
T_FILL = 1_772_409_600
LEDGER_KEYS = {
    "schema_version",
    "mode",
    "presentation",
    "disclaimer",
    "venue",
    "pair",
    "mark_source",
    "fee_taker_bps",
    "status",
    "runs",
    "wallet",
    "skipped_fills",
    "notes",
}


# ---- fixtures ------------------------------------------------------------------


def _sui_pack(home: Path, pack_id: str = "hand-sui") -> Path:
    body = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": pack_id,
        "author": "paper P&L ledger tests",
        "timeframe": "1h",
        "indicators": {"sma20": {"fn": "sma", "src": "close", "len": 20}},
        "entry": ["close", ">", "sma20"],
        "exit": ["close", "<", "sma20"],
        "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    }
    path = home / f"{pack_id}.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _arm_sui(home: Path, *, cash: str = "1000", pack_id: str = "hand-sui", at: int = T_ARM) -> None:
    """Arm SUIUSD on Kraken paper, stamped at ``at`` (T_ARM: before the synthetic fills)."""
    result = PaperService(home=home).arm(
        _sui_pack(home, pack_id), venue="kraken", mode="paper", paper_balance=Decimal(cash), correlation_id=pack_id
    )
    assert result.ok, (result.code, result.message)
    config = kb_config.load_config(home)
    for armed in config.armed:
        if armed.pack_id == pack_id:
            armed.armed_at_ts = at
    kb_config.save_config(home, config)


def _journal(home: Path, *records: dict) -> None:
    """Append tick records as the engine writes them (one JSON object per line)."""
    path = home / "journal" / "2026-03.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")


def _tick(ts: int, *, pack: str = "hand-sui", pair: str = "SUIUSD", venue: str = "kraken", **detail: object) -> dict:
    body = {"pair": pair, "mode": "paper", "entry_qty": "0", "exit_qty": "0", "stop_qty": "0", **detail}
    return {"ts": ts, "kind": "tick", "venue": venue, "pack": pack, "bar_ts": ts * 1000, "detail": body}


class _SuiDesk:
    """Kraken SUIUSD paper fills with the venue's built-in rules: 40 bps taker, 4-place price step."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.bars: list[Candle] = []
        self.venue = PaperVenue(
            "kraken",
            rules_provider=default_rules,
            candle_reader=lambda _venue, _pair: list(self.bars),
            home=home,
            starting_cash=Decimal(1000),
            clock=lambda: float(T_FILL),
        )

    def bar(self, open_: str, low: str, close: str) -> None:
        high = max(Decimal(open_), Decimal(close))
        self.bars.append(
            Candle(len(self.bars) * HOUR_MS, Decimal(open_), high, Decimal(low), Decimal(close), Decimal(1))
        )

    def close_at(self, close: str) -> None:
        self.bar(close, close, close)

    def state(self) -> dict:
        return json.loads((self.home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))

    def cash(self) -> Decimal:
        return Decimal(self.state()["balances"]["USD"])


def _run(body: dict, pack_id: str) -> dict:
    (run,) = [r for r in body["runs"] if r["pack_id"] == pack_id]
    return run


def _row(body: dict, asset: str) -> dict:
    (row,) = [r for r in body["wallet"]["rows"] if r["asset"] == asset]
    return row


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


def _engine_run(home: Path, *, btc_too: bool = False) -> dict:
    """The engine's own ticks over the J10 ETH fixture: buy, stop fill, buy, signal exit, buy (left open).

    With ``btc_too`` a second pack trades BTC-USD on the same Coinbase wallet
    over the same fixture bars. Returns the wallet.
    """
    from krellbot.cli import cmd_tick

    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    packs = [(ETH_BREAKOUT, "1000")]
    if btc_too:
        _seed_rules(home, "coinbase", "BTC-USD", "BTC", "USD")
        packs.append(
            ({**ETH_BREAKOUT, "id": "btc-breakout", "markets": [{"venue": "coinbase", "pair": "BTC-USD"}]}, "500")
        )
    for pack, cash in packs:
        path = home / f"{pack['id']}.json"
        path.write_text(json.dumps(pack), encoding="utf-8")
        armed = PaperService(home=home).arm(
            path, venue="coinbase", mode="paper", paper_balance=Decimal(cash), correlation_id=pack["id"]
        )
        assert armed.ok, (armed.code, armed.message)
    header, *rows = J10_ETH_CANDLES.read_text(encoding="utf-8").strip().split("\n")
    for bars in range(1, len(rows) + 1):
        csv = home / "data" / f"eth-{bars:02d}.csv"
        csv.parent.mkdir(exist_ok=True)
        csv.write_text("\n".join([header, *rows[:bars]]) + "\n", encoding="utf-8")
        assert (
            cmd_tick(["--venue", "coinbase", "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0
        )
    return json.loads((home / "run" / "paper-coinbase.json").read_text(encoding="utf-8"))


def _set_arm_times(home: Path, offsets: dict[str, int]) -> None:
    """Re-date the armed records: each pack at the latest arm time plus its offset in seconds."""
    config = kb_config.load_config(home)
    latest = max(int(armed.armed_at_ts) for armed in config.armed)
    for armed in config.armed:
        if armed.pack_id in offsets:
            armed.armed_at_ts = latest + offsets[armed.pack_id]
    kb_config.save_config(home, config)


def _wallet_file(home: Path, venue: str) -> Path:
    return home / "run" / f"paper-{venue}.json"


def _rewrite_wallet(home: Path, venue: str, change) -> None:
    path = _wallet_file(home, venue)
    state = json.loads(path.read_text(encoding="utf-8"))
    change(state)
    path.write_text(json.dumps(state), encoding="utf-8")


def _fresh_copy(home: Path, name: str) -> Path:
    """A copy of ``home`` no connection holds open, with a consistent ``ops.sqlite`` and no WAL side files.

    The in-process engine ticks in ``_engine_run`` can keep ``ops.sqlite`` open, so a read there is never
    the store's last connection. ``ops.sqlite`` is copied through SQLite's backup, which includes any rows
    still in its write-ahead log.
    """
    copy = home.parent / f"{home.name}-{name}"
    shutil.copytree(home, copy, ignore=shutil.ignore_patterns("ops.sqlite", "ops.sqlite-wal", "ops.sqlite-shm"))
    source = home / "ops.sqlite"
    if source.is_file():
        with (
            contextlib.closing(sqlite3.connect(source)) as src,
            contextlib.closing(sqlite3.connect(copy / "ops.sqlite")) as dst,
        ):
            src.backup(dst)
    return copy


def _with_garbage_order_records(home: Path) -> Path:
    """A copy of ``home`` whose ``ops.sqlite`` is not a database, made without touching ``home``'s own files.

    The in-process engine ticks in ``_engine_run`` can still hold ``ops.sqlite``
    open, and Windows refuses to delete or replace a file another handle holds.
    The copy has never been opened by anyone, and leaves out the WAL side files.
    """
    copy = home.parent / f"{home.name}-garbage-orders"
    shutil.copytree(home, copy, ignore=shutil.ignore_patterns("ops.sqlite-wal", "ops.sqlite-shm"))
    (copy / "ops.sqlite").write_bytes(b"this is not a database at all")
    return copy


# ---- 1: hand-worked references -------------------------------------------------


def test_a_buy_a_partial_sale_a_stop_fill_and_a_full_exit_match_hand_worked_pnl(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    # Buy 100 at 2.0000 x 1.0005 = 2.0010; fee 200.1 x 0.004 = 0.8004.
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    # Sell 40 at 2.5000 x 0.9995 = 2.49875, down to 2.4987; proceeds 99.948, fee 0.399792 -> 0.3997.
    # Cost of 40 at the 2.001 average is 80.04, so 19.908 is realized.
    desk.close_at("2.5000")
    desk.venue.place_exit("X1", Decimal(40), pair="SUIUSD")
    # A stop for 30 rests at 2.2 and a bar opening at 2.3 touches it: 2.2 x 0.9995 = 2.1989.
    # Proceeds 65.967, fee 0.263868 -> 0.2638; cost 60.03; realized 5.937.
    desk.venue.place_stop("S1", Decimal(30), Decimal("2.2"), pair="SUIUSD")
    desk.bar("2.3000", "2.1000", "2.2500")
    desk.venue.snapshot()
    (stop_fill,) = [f for f in desk.state()["recent_fills"] if f.get("kind") == "stop"]
    # Sell the last 30 at 1.8000 x 0.9995 = 1.7991; proceeds 53.973, fee 0.215892 -> 0.2158; cost 60.03.
    desk.close_at("1.8000")
    desk.venue.place_exit("X2", Decimal(30), pair="SUIUSD")
    _journal(
        home,
        _tick(T_FILL, entry_qty="100", entry_coid="E1"),
        _tick(T_FILL + 1, reason="close", close_coid="X1", exit_qty="40"),
        _tick(T_FILL + 2, entry_coid="S1"),
        _tick(T_FILL + 3, stop_qty="30", stop_fill_ids=[stop_fill["id"]]),
        _tick(T_FILL + 4, reason="close", close_coid="X2", exit_qty="30"),
    )

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None and set(body) == LEDGER_KEYS
    run = _run(body, "hand-sui")
    assert Decimal(run["realized_pnl"]) == Decimal("19.908") + Decimal("5.937") + Decimal("-6.057") == Decimal("19.788")
    assert (run["fees_on_buys"], run["fees_on_sells"], run["fees"]) == ("0.8004", "0.8793", "1.6797")
    assert (run["owned_qty"], run["cost_basis"], run["average_cost"]) == ("0", "0", None)
    assert (run["unrealized_pnl"], run["net_pnl"]) == ("0", "18.1083")
    assert (run["buys"], run["sells"], run["stop_fills"]) == (1, 3, 1)
    assert run["quantity_check"] == {"status": "matches", "journal_qty": "0", "fills_qty": "0", "difference": "0"}
    # Flat: net P&L is exactly the cash the wallet gained.
    assert desk.cash() - Decimal(1000) == Decimal(run["net_pnl"])
    assert body["status"] == "matches"


def test_two_buys_average_their_cost_and_dust_keeps_its_share_of_it(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")  # 100 at 2.0010
    desk.close_at("2.4000")
    desk.venue.place_entry_with_stop("E2", Decimal(50), Decimal("1.5"), pair="SUIUSD")  # 50 at 2.4012
    # 150 for 320.16: average 2.1344. Sell 60 at 2.5987: cost 128.064, realized 27.858.
    desk.close_at("2.6000")
    desk.venue.place_exit("X1", Decimal(60), pair="SUIUSD")
    # Stop 45 of the 90 at 2.3, bar opens 2.35: fills at 2.2988; cost 96.048, realized 7.398.
    desk.venue.place_stop("S1", Decimal(45), Decimal("2.3"), pair="SUIUSD")
    desk.bar("2.3500", "2.2500", "2.3000")
    desk.venue.snapshot()
    (stop_fill,) = [f for f in desk.state()["recent_fills"] if f.get("kind") == "stop"]
    # Exit all but 0.00001 at 2.0989: proceeds 94.450479011; cost 96.047978656 (the average x 44.99999).
    desk.close_at("2.1000")
    desk.venue.place_exit("X2", Decimal("44.99999"), pair="SUIUSD")
    # Someone else's 10 SUI, bought at 2.2011 under a coid no run journaled.
    desk.close_at("2.2000")
    desk.venue.place_entry_with_stop("outside-1", Decimal(10), Decimal("1.5"), pair="SUIUSD")
    _journal(
        home,
        _tick(T_FILL, entry_qty="100", entry_coid="E1"),
        _tick(T_FILL + 1, entry_qty="50", entry_coid="E2"),
        _tick(T_FILL + 2, reason="close", close_coid="X1", exit_qty="60"),
        _tick(T_FILL + 3, entry_coid="S1"),
        _tick(T_FILL + 4, stop_qty="45", stop_fill_ids=[stop_fill["id"]]),
        _tick(T_FILL + 5, reason="close", close_coid="X2", exit_qty="44.99999"),
    )

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    assert Decimal(run["realized_pnl"]) == Decimal("27.858") + Decimal("7.398") + Decimal("-1.597499645")
    assert run["realized_pnl"] == "33.658500355"
    assert (run["fees_on_buys"], run["fees_on_sells"], run["fees"]) == ("1.2806", "1.4151", "2.6957")
    # The dust keeps the 2.1344 average: 0.00001 for 0.000021344.
    assert (run["owned_qty"], run["cost_basis"], run["average_cost"]) == ("0.00001", "0.000021344", "2.1344")
    # Marked at the newest SUIUSD fill (the outside buy at 2.2011): 0.000022011 - 0.000021344.
    assert run["mark"] == {
        "source": "last_paper_fill",
        "price": "2.2011",
        "ts_ms": T_FILL * 1000,
        "side": "buy",
        "own_fill": False,
    }
    assert run["unrealized_pnl"] == "0.000000667"
    assert Decimal(run["net_pnl"]) == Decimal("33.658500355") - Decimal("2.6957") + Decimal("0.000000667")
    # The outside 10 SUI are in the wallet but never this run's.
    assert (run["wallet_qty"], run["external_qty"]) == ("10.00001", "10")
    assert run["quantity_check"]["status"] == "matches"
    usd, sui = _row(body, "USD"), _row(body, "SUI")
    # 1000 + 33.658500355 - 2.6957 - 0.000021344 - (22.011 + 0.088 outside) = the wallet's cash.
    assert usd["unlinked_cash_flow"] == "-22.099"
    assert usd["expected"] == usd["actual"] == "1008.863779011" == format(desk.cash(), "f")
    assert (usd["difference"], usd["status"]) == ("0", "matches")
    assert (sui["owned_by_runs"], sui["unlinked_qty"], sui["expected"], sui["actual"]) == (
        "0.00001",
        "10",
        "10.00001",
        "10.00001",
    )
    assert body["wallet"]["unlinked_fills"] == 1 and body["status"] == "matches"


# ---- 2: real PaperVenue fills through the engine ---------------------------------


def test_an_engine_run_reconciles_to_the_paper_wallets_cash_to_the_last_digit(home: Path) -> None:
    wallet = _engine_run(home)
    fills = wallet["recent_fills"]
    assert [(f["side"], f.get("kind", "market")) for f in fills] == [
        ("buy", "market"),
        ("sell", "stop"),
        ("buy", "market"),
        ("sell", "market"),
        ("buy", "market"),
    ]

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None
    run = _run(body, "j10-eth-breakout")
    price = [Decimal(f["price"]) for f in fills]
    qty = [Decimal(f["qty"]) for f in fills]
    # Average cost by hand: each sale closes the one buy before it.
    realized = (price[1] - price[0]) * qty[0] + (price[3] - price[2]) * qty[2]
    fees = sum(Decimal(f["fee"]) for f in fills)
    assert Decimal(run["realized_pnl"]) == realized == Decimal("-16.652328")
    assert Decimal(run["fees"]) == fees and run["fee_source"] == "recorded"
    assert Decimal(run["cost_basis"]) == qty[4] * price[4] and Decimal(run["owned_qty"]) == qty[4]
    # The accounting identity, to the last digit of the wallet's own balance.
    cash = Decimal(wallet["balances"]["USD"])
    assert Decimal(1000) + Decimal(run["realized_pnl"]) - Decimal(run["fees"]) - Decimal(run["cost_basis"]) == cash
    usd = _row(body, "USD")
    assert (usd["starting_cash"], usd["difference"]) == ("1000", "0")
    assert Decimal(usd["expected"]) == Decimal(usd["actual"]) == cash
    assert (usd["realized_pnl"], usd["fees"], usd["cost_basis_held"]) == (
        run["realized_pnl"],
        run["fees"],
        run["cost_basis"],
    )
    assert _row(body, "ETH")["status"] == "matches"
    assert run["quantity_check"]["status"] == "matches" and run["funded_wallet"] is True
    assert run["wallet_check"] == {
        "status": "matches",
        "owned_qty": run["owned_qty"],
        "wallet_qty": run["wallet_qty"],
        "shortfall": "0",
    }
    assert run["figures"] == {"status": "complete", "reasons": []}
    # The newest ETH-USD fill is this run's own open buy: it marks at its own price.
    assert (run["mark"]["side"], run["mark"]["own_fill"], run["unrealized_pnl"]) == ("buy", True, "0")
    assert body["wallet"]["funded_by"] == {"pack_id": "j10-eth-breakout", "pair": "ETH-USD"}
    assert body["wallet"]["starting_cash_reason"] is None
    assert body["status"] == "matches" and body["notes"] == []


def test_two_runs_share_one_wallet_so_cash_reconciles_per_wallet_and_quantity_per_run(home: Path) -> None:
    wallet = _engine_run(home, btc_too=True)

    body = project_paper_pnl_ledger(home, venue="coinbase")

    assert body is not None and body["pair"] is None
    eth, btc = _run(body, "j10-eth-breakout"), _run(body, "btc-breakout")
    # Each run's own fills: the run's quantity is what its journal says it executed.
    for run, base in ((eth, "ETH"), (btc, "BTC")):
        assert run["quantity_check"]["status"] == "matches"
        assert Decimal(run["owned_qty"]) == Decimal(wallet["balances"][base]) and run["external_qty"] == "0"
        assert run["fills"] == 5 and run["stop_fills"] == 1
    # Only the first run armed on the venue funded the wallet; the second's starting cash was never deposited.
    assert (eth["funded_wallet"], eth["starting_cash"]) == (True, "1000")
    assert (btc["funded_wallet"], btc["starting_cash"]) == (False, "500")
    # Shared cash: one row for the wallet, the sum of both runs.
    usd = _row(body, "USD")
    total = sum(Decimal(r["realized_pnl"]) - Decimal(r["fees"]) - Decimal(r["cost_basis"]) for r in (eth, btc))
    assert Decimal(usd["starting_cash"]) + total == Decimal(usd["actual"]) == Decimal(wallet["balances"]["USD"])
    assert usd["status"] == "matches" and body["status"] == "matches"
    # A pair narrows the runs, never the wallet.
    narrowed = project_paper_pnl_ledger(home, venue="coinbase", pair="BTC-USD")
    assert narrowed is not None and [r["pack_id"] for r in narrowed["runs"]] == ["btc-breakout"]
    assert narrowed["wallet"] == body["wallet"]


# ---- 3: a difference is flagged with its amount ---------------------------------


def test_a_wallet_that_holds_other_than_the_fills_say_is_flagged_with_the_difference(home: Path) -> None:
    _engine_run(home)

    def tamper(state: dict) -> None:
        state["balances"]["USD"] = str(Decimal(state["balances"]["USD"]) + Decimal("0.01"))
        state["balances"]["ETH"] = str(Decimal(state["balances"]["ETH"]) - Decimal("0.00002"))

    _rewrite_wallet(home, "coinbase", tamper)

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None and body["status"] == "mismatch"
    usd, eth = _row(body, "USD"), _row(body, "ETH")
    assert (usd["status"], usd["difference"]) == ("mismatch", "0.01")
    assert Decimal(usd["actual"]) - Decimal(usd["expected"]) == Decimal("0.01")
    assert (eth["status"], eth["difference"]) == ("mismatch", "-0.00002")
    # The run's own numbers still come from its fills alone.
    assert _run(body, "j10-eth-breakout")["quantity_check"]["status"] == "matches"


def test_a_coin_no_fill_explains_is_flagged_and_counted_as_no_runs(home: Path) -> None:
    _engine_run(home)
    _rewrite_wallet(home, "coinbase", lambda state: state["balances"].update({"DOGE": "7"}))

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None and body["status"] == "mismatch"
    doge = _row(body, "DOGE")
    assert (doge["kind"], doge["expected"], doge["actual"], doge["difference"]) == ("other", "0", "7", "7")


# ---- 4 and 5: what a run never counts --------------------------------------------


def test_a_requested_quantity_that_never_filled_is_never_credited(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    # The journal says a second entry of 50 executed, but the wallet has no fill for it,
    # only a resting order under that coid.
    state = desk.state()
    state["open_orders"].append({"coid": "E2", "pair": "SUIUSD", "side": "sell", "qty": "50", "stop_price": "1.5"})
    _wallet_file(home, "kraken").write_text(json.dumps(state), encoding="utf-8")
    _journal(
        home,
        _tick(T_FILL, entry_qty="100", entry_coid="E1"),
        _tick(T_FILL + 1, entry_qty="50", entry_coid="E2"),
    )

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    assert (run["owned_qty"], run["bought_qty"], run["buys"]) == ("100", "100", 1)
    assert Decimal(run["cost_basis"]) == Decimal(100) * Decimal("2.001")
    assert run["quantity_check"] == {
        "status": "mismatch",
        "journal_qty": "150",
        "fills_qty": "100",
        "difference": "-50",
    }
    assert _row(body, "SUI")["owned_by_runs"] == "100"
    assert body["status"] == "mismatch"


def test_fills_of_external_inventory_never_count_as_the_runs_own(home: Path) -> None:
    _engine_run(home)

    def add_outside_buy(state: dict) -> None:
        state["recent_fills"].append(
            {
                "id": "manual",
                "coid": "manual",
                "pair": "ETH-USD",
                "side": "buy",
                "qty": "0.5",
                "price": "1900",
                "fee": "0",
                "ts_ms": 2**41,
            }
        )
        state["balances"]["ETH"] = str(Decimal(state["balances"]["ETH"]) + Decimal("0.5"))
        state["balances"]["USD"] = str(Decimal(state["balances"]["USD"]) - Decimal(950))

    before = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")
    _rewrite_wallet(home, "coinbase", add_outside_buy)

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert before is not None and body is not None
    run, was = _run(body, "j10-eth-breakout"), _run(before, "j10-eth-breakout")
    for key in ("owned_qty", "cost_basis", "realized_pnl", "fees", "bought_qty", "fills", "quantity_check"):
        assert run[key] == was[key], key
    assert (run["external_qty"], body["wallet"]["unlinked_fills"]) == ("0.5", 1)
    eth, usd = _row(body, "ETH"), _row(body, "USD")
    assert (eth["unlinked_qty"], usd["unlinked_cash_flow"]) == ("0.5", "-950")
    assert eth["status"] == usd["status"] == "matches"
    # The outside fill is the newest on the pair, so it is the mark.
    assert run["mark"]["price"] == "1900"
    assert Decimal(run["unrealized_pnl"]) == Decimal(run["owned_qty"]) * Decimal(1900) - Decimal(run["cost_basis"])


# ---- 6: recorded and derived fees ------------------------------------------------


def test_an_older_fill_without_a_recorded_fee_is_derived_exactly_as_the_venue_charged_it(home: Path) -> None:
    _engine_run(home)
    recorded = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    def strip_fees(state: dict) -> None:
        for fill in state["recent_fills"]:
            fill.pop("fee")

    _rewrite_wallet(home, "coinbase", strip_fees)

    derived = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert recorded is not None and derived is not None
    was, run = _run(recorded, "j10-eth-breakout"), _run(derived, "j10-eth-breakout")
    assert (was["fee_source"], run["fee_source"]) == ("recorded", "derived")
    # Taker bps rounded down to the price step: the same fee, to the cent, so the wallet still reconciles.
    assert (run["fees_on_buys"], run["fees_on_sells"]) == (was["fees_on_buys"], was["fees_on_sells"])
    assert derived["status"] == "matches" and derived["fee_taker_bps"] == 120


def test_fees_recorded_on_some_fills_and_derived_on_others_say_mixed(home: Path) -> None:
    _engine_run(home)
    _rewrite_wallet(home, "coinbase", lambda state: state["recent_fills"][0].pop("fee"))

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None and _run(body, "j10-eth-breakout")["fee_source"] == "mixed"
    assert body["status"] == "matches"


def test_a_fee_derived_without_a_price_step_is_only_checked_within_what_rounding_allows(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    # 33 at 2.0010: notional 66.033; 40 bps is 0.264132, which the venue charged rounded down: 0.2641.
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(33), Decimal("1.5"), pair="SUIUSD")

    def unknown_pair(state: dict) -> None:
        # ABCUSD has no rules anywhere and the fill no recorded fee: the ledger can only derive 0.264132.
        (fill,) = state["recent_fills"]
        fill.pop("fee")
        fill["pair"] = "ABCUSD"
        state["balances"]["ABC"] = state["balances"].pop("SUI")

    _rewrite_wallet(home, "kraken", unknown_pair)

    body = project_paper_pnl_ledger(home, venue="kraken")

    assert body is not None and "fee_step_unknown" in body["notes"]
    # The wallet holds 0.000032 more than the unrounded fee leaves: what rounding down explains, so unchecked.
    usd = _row(body, "USD")
    assert (usd["status"], usd["reason"], usd["difference"]) == ("unchecked", "fee_step_unknown", "0.000032")
    assert body["status"] == "unchecked"

    # A difference rounding cannot explain is a mismatch.
    _rewrite_wallet(
        home,
        "kraken",
        lambda state: state["balances"].update({"USD": str(Decimal(state["balances"]["USD"]) - Decimal("0.01"))}),
    )
    usd = _row(project_paper_pnl_ledger(home, venue="kraken"), "USD")
    assert (usd["status"], usd["difference"]) == ("mismatch", "-0.009968")
    # So is one above everything the unrounded fee could over-state (0.264132).
    _rewrite_wallet(
        home,
        "kraken",
        lambda state: state["balances"].update({"USD": str(Decimal(state["balances"]["USD"]) + Decimal("0.3"))}),
    )
    usd = _row(project_paper_pnl_ledger(home, venue="kraken"), "USD")
    assert (usd["status"], usd["difference"]) == ("mismatch", "0.290032")


# ---- 7: stopped runs, empty runs, older journals, corrupt records ----------------


def test_a_stopped_run_keeps_its_rows_but_its_wallets_starting_cash_is_no_longer_known(home: Path) -> None:
    _engine_run(home)
    stopped = PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD", correlation_id="stop")
    assert stopped.ok, stopped.message

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None
    run = _run(body, "j10-eth-breakout")
    # It did fund the wallet, but with its arm gone nothing proves it: unknown, never "didn't".
    assert (run["armed"], run["starting_cash"], run["funded_wallet"]) == (False, None, None)
    assert run["quantity_check"]["status"] == "matches" and run["owned_qty"] != "0"
    usd = _row(body, "USD")
    assert (usd["status"], usd["reason"], usd["expected"], usd["difference"]) == (
        "unchecked",
        "starting_cash_unknown",
        None,
        None,
    )
    assert _row(body, "ETH")["status"] == "matches"
    assert body["wallet"]["starting_cash_reason"] == "no_paper_arm"
    assert body["status"] == "unchecked" and "starting_cash_unknown" in body["notes"]


def test_a_wallet_funded_before_the_first_armed_run_was_armed_has_no_known_starting_cash(home: Path) -> None:
    _arm_sui(home)
    # A tick on the venue older than the arm: some earlier run funded this wallet.
    _journal(home, _tick(T_ARM - 60, pack="earlier"))
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None and body["wallet"]["starting_cash"] is None
    assert _row(body, "USD")["reason"] == "starting_cash_unknown"
    assert body["wallet"]["starting_cash_reason"] == "funded_before_arm"


def test_a_fill_older_than_the_first_arm_means_an_earlier_run_funded_the_wallet(home: Path) -> None:
    # No tick at all: only a fill shows the wallet existed before this run was armed.
    _arm_sui(home, at=T_FILL + 60)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None and body["wallet"]["starting_cash"] is None
    assert body["wallet"]["starting_cash_reason"] == "funded_before_arm"
    assert _row(body, "USD")["status"] == "unchecked"


def test_stopping_the_run_that_funded_a_shared_wallet_leaves_its_cash_unchecked_never_a_false_mismatch(
    home: Path,
) -> None:
    # Both armed before the first tick: ETH (1000) funds the wallet, BTC's 500 is never deposited.
    _engine_run(home, btc_too=True)
    # ETH was armed a second before BTC (the fixture arms both on the real clock, often in one second).
    _set_arm_times(home, {"j10-eth-breakout": -1, "btc-breakout": 0})
    before = project_paper_pnl_ledger(home, venue="coinbase")
    assert before is not None and before["status"] == "matches"
    assert before["wallet"]["funded_by"] == {"pack_id": "j10-eth-breakout", "pair": "ETH-USD"}

    stopped = PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD", correlation_id="stop")
    assert stopped.ok, stopped.message
    after = project_paper_pnl_ledger(home, venue="coinbase")

    # BTC is now the first armed run, but its 500 never funded the wallet: unknown, not a 500 mismatch.
    assert after is not None
    usd = _row(after, "USD")
    assert (usd["status"], usd["reason"], usd["expected"], usd["difference"]) == (
        "unchecked",
        "starting_cash_unknown",
        None,
        None,
    )
    assert (after["wallet"]["starting_cash"], after["wallet"]["funded_by"]) == (None, None)
    assert after["wallet"]["starting_cash_reason"] == "funder_stopped"
    # ETH was armed before BTC and stopped after the wallet existed, so BTC provably didn't fund it;
    # whether the stopped ETH did can no longer be told.
    assert (_run(after, "btc-breakout")["funded_wallet"], _run(after, "j10-eth-breakout")["funded_wallet"]) == (
        False,
        None,
    )
    assert not [row for row in after["wallet"]["rows"] if row["status"] == "mismatch"]
    assert after["status"] == "unchecked"

    # Arming ETH again puts it after BTC in the config; the wallet's starting cash is still unknown.
    again = PaperService(home=home).arm(
        home / "j10-eth-breakout.json", venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id="re"
    )
    assert again.ok, again.message
    rearmed = project_paper_pnl_ledger(home, venue="coinbase")
    assert rearmed is not None and rearmed["wallet"]["starting_cash"] is None
    assert _row(rearmed, "USD")["status"] == "unchecked"


@pytest.mark.parametrize(("stopped_at", "known"), [(T_ARM + 5, True), (T_FILL + 5, False)])
def test_a_run_stopped_before_the_wallet_existed_never_funded_it(home: Path, stopped_at: int, known: bool) -> None:
    # "early" is armed first; it is stopped before the first fill, or after it.
    _arm_sui(home, pack_id="early")
    stopped = PaperService(home=home, clock=lambda: float(stopped_at)).disarm(
        venue="kraken", pair="SUIUSD", correlation_id="stop-early"
    )
    assert stopped.ok, stopped.message
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    if known:
        # Gone before the wallet existed: hand-sui funded it.
        assert body["wallet"]["funded_by"] == {"pack_id": "hand-sui", "pair": "SUIUSD"}
        assert _row(body, "USD")["status"] == "matches"
    else:
        # Armed first and stopped after: it may have funded the wallet.
        assert body["wallet"]["starting_cash_reason"] == "funder_stopped"
        assert _row(body, "USD")["status"] == "unchecked"


def test_a_run_that_ticked_when_the_wallet_was_funded_and_left_no_stop_receipt_may_have_funded_it(
    home: Path,
) -> None:
    # "older" ticked at the funding tick, alongside hand-sui, and has no stop receipt (stopped before
    # receipts existed): it may have been first in config then, so its starting cash may be the wallet's.
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    _journal(home, _tick(T_FILL, pack="older", pair="ADAUSD"), _tick(T_FILL, entry_qty="100", entry_coid="E1"))

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None and body["wallet"]["starting_cash"] is None
    assert body["wallet"]["starting_cash_reason"] == "funder_stopped"
    assert _row(body, "USD")["status"] == "unchecked"


def test_an_older_wallets_unlinked_stop_fill_never_lets_a_run_claim_coins_the_wallet_lacks(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.9"), pair="SUIUSD")
    desk.bar("1.9500", "1.8500", "1.8800")
    desk.venue.snapshot()  # the stop fires at 1.8990

    def before_kq08(state: dict) -> None:
        # Wallets written before 2026-11-25: a stop fill names no order, and no fee or trigger.
        for fill in state["recent_fills"]:
            for key in ("order_coid", "fee", "stop_price"):
                fill.pop(key, None)

    _rewrite_wallet(home, "kraken", before_kq08)
    # Ticks of that time journaled the stop-out as stop_qty "0".
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"), _tick(T_FILL + 3600, stop_qty="0"))

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    # Its own fills say 100 SUI, the wallet holds none: a shortfall, never clamped, never "matches".
    assert run["wallet_check"] == {"status": "mismatch", "owned_qty": "100", "wallet_qty": "0", "shortfall": "100"}
    assert run["external_qty"] is None
    # The stop sale links to no run, so this run's figures may leave it out.
    assert run["figures"] == {"status": "partial", "reasons": ["unlinked_sale"]}
    sui = _row(body, "SUI")
    assert (sui["status"], sui["reason"], sui["shortfall"]) == ("mismatch", "owned_exceeds_wallet", "100")
    assert body["status"] == "mismatch"
    # The wallet's cash still adds up: the unlinked sale counts for the wallet, never for the run.
    assert _row(body, "USD")["status"] == "matches"


def test_a_sale_before_a_runs_first_fill_or_on_another_pair_never_makes_its_figures_partial(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    # Someone else's 10 SUI, bought and sold under coids no run journaled, before this run's first buy.
    desk.venue.place_entry_with_stop("outside-buy", Decimal(10), Decimal("1.5"), pair="SUIUSD")
    desk.venue.place_exit("outside-sell", Decimal(10), pair="SUIUSD")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))

    def other_pair_round_trip(state: dict) -> None:
        # And, after its first buy, an unlinked buy and sale of 1 ABC at 10 with no fee: no net effect.
        for side in ("buy", "sell"):
            coid = f"abc-{side}"
            state["recent_fills"].append(
                {
                    "id": coid,
                    "coid": coid,
                    "pair": "ABCUSD",
                    "side": side,
                    "qty": "1",
                    "price": "10",
                    "fee": "0",
                    "ts_ms": T_FILL * 1000,
                }
            )

    _rewrite_wallet(home, "kraken", other_pair_round_trip)

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None and body["wallet"]["unlinked_fills"] == 4
    assert _run(body, "hand-sui")["figures"] == {"status": "complete", "reasons": []}
    assert body["status"] == "matches"


def test_a_skipped_fill_record_never_reads_as_matching(home: Path) -> None:
    _engine_run(home)
    _rewrite_wallet(home, "coinbase", lambda state: state["recent_fills"].append("not a fill"))

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None and body["skipped_fills"] == 1
    assert {row["status"] for row in body["wallet"]["rows"]} == {"matches"}
    assert body["status"] == "unchecked"


def test_a_ledger_read_never_writes_the_order_records_even_with_a_dead_writers_log(home: Path) -> None:
    _engine_run(home)
    # A copy nothing holds open, so this read would be the store's last connection and could checkpoint.
    home = _fresh_copy(home, "dead-writer")
    # A process committed one more exit intent to ops.sqlite and died without closing: the intent is
    # only in the write-ahead log it left behind.
    intent = {
        "coid": "late-exit",
        "venue": "coinbase",
        "mode": "paper",
        "sent": True,
        "body": json.dumps({"kind": "exit", "pack_id": "j10-eth-breakout", "pair": "ETH-USD", "qty": "0.00001"}),
    }
    child = (
        "import os, sqlite3, sys\n"
        "conn = sqlite3.connect(sys.argv[1])\n"
        "conn.execute(\"INSERT INTO ledger (kind, payload) VALUES ('outbox', ?)\", (sys.argv[2],))\n"
        "conn.commit()\n"
        "os._exit(0)\n"
    )
    child = child.replace(
        "conn = sqlite3.connect(sys.argv[1])\n",
        "conn = sqlite3.connect(sys.argv[1])\nconn.execute('PRAGMA journal_mode=WAL')\n",
    )
    subprocess.run([sys.executable, "-c", child, str(home / "ops.sqlite"), json.dumps(intent)], check=True)
    wal = home / "ops.sqlite-wal"
    assert wal.is_file() and wal.stat().st_size > 0

    def late_exit(state: dict) -> None:
        state["recent_fills"].append(
            {
                "id": "late-exit",
                "coid": "late-exit",
                "pair": "ETH-USD",
                "side": "sell",
                "qty": "0.00001",
                "price": "2000",
                "fee": "0",
                "ts_ms": 2**41,
            }
        )
        state["balances"]["ETH"] = str(Decimal(state["balances"]["ETH"]) - Decimal("0.00001"))
        state["balances"]["USD"] = str(Decimal(state["balances"]["USD"]) + Decimal("0.02"))

    _rewrite_wallet(home, "coinbase", late_exit)
    # Journaled after the engine's ticks (its arm and ticks run on the real clock).
    tick = _tick(2_000_000_000, pack="j10-eth-breakout", pair="ETH-USD", venue="coinbase", exit_qty="0.00001")
    (home / "journal" / "9999-12.jsonl").write_text(json.dumps(tick) + "\n", encoding="utf-8")

    def stored() -> dict[str, str]:
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (home / "ops.sqlite", wal)}

    before = stored()
    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    # Read without checkpointing the log into the store or deleting it.
    assert stored() == before
    # And the log's intent was read: the late exit is the run's own.
    assert body is not None and body["wallet"]["unlinked_fills"] == 0
    assert _run(body, "j10-eth-breakout")["sells"] == 3 and body["status"] == "matches"


@pytest.mark.parametrize("btc_after", [0, 1])
def test_the_run_that_funded_the_wallet_is_never_told_it_did_not(home: Path, btc_after: int) -> None:
    # ETH (1000) funded the wallet; BTC (500) is stopped. Armed in the same second, nothing proves
    # which was first in config; armed a second apart, ETH provably was.
    _engine_run(home, btc_too=True)
    _set_arm_times(home, {"j10-eth-breakout": 0, "btc-breakout": btc_after})
    stopped = PaperService(home=home).disarm(venue="coinbase", pair="BTC-USD", correlation_id="stop-btc")
    assert stopped.ok, stopped.message

    body = project_paper_pnl_ledger(home, venue="coinbase")

    assert body is not None
    eth = _run(body, "j10-eth-breakout")
    if btc_after:
        assert (eth["funded_wallet"], body["wallet"]["starting_cash"]) == (True, "1000")
        assert _row(body, "USD")["status"] == "matches"
    else:
        # Unknown, never "not deposited".
        assert (eth["funded_wallet"], eth["starting_cash"]) == (None, "1000")
        assert body["wallet"]["starting_cash_reason"] == "funder_stopped"
        assert _row(body, "USD")["status"] == "unchecked"
    assert eth["funded_wallet"] is not False


def test_a_stop_receipt_without_an_arm_time_may_have_ended_the_funder(home: Path) -> None:
    # Older stop receipts don't carry the arm time they ended, so that arm may have been first in config.
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    receipt = {
        "ts": T_FILL + 10,
        "kind": "paper_command",
        "venue": "kraken",
        "pack": "early",
        "bar_ts": 0,
        "detail": {
            "command": "disarm",
            "mode": "paper",
            "venue": "kraken",
            "pair": "ADAUSD",
            "pack_id": "early",
            "outcome": "applied",
            "code": "disarmed",
        },
    }
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"), receipt)

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None and body["wallet"]["starting_cash_reason"] == "funder_stopped"
    assert _run(body, "hand-sui")["funded_wallet"] is None
    assert _row(body, "USD")["status"] == "unchecked"


def test_an_outside_sale_while_the_run_holds_coins_reads_partial_and_its_other_coin_not_known(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    # Someone else's 10 SUI, bought and sold under coids no run journaled, while the run holds 100.
    desk.venue.place_entry_with_stop("outside-buy", Decimal(10), Decimal("1.5"), pair="SUIUSD")
    desk.venue.place_exit("outside-sell", Decimal(10), pair="SUIUSD")
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    # Nothing differs: the wallet's rows and the run's checks all match ...
    assert {row["status"] for row in body["wallet"]["rows"]} == {"matches"}
    assert (run["quantity_check"]["status"], run["wallet_check"]["status"]) == ("matches", "matches")
    # ... but the sale may have been the run's, so its figures are partial, its share of the coin
    # is not known, and the ledger never reads as matching.
    assert run["figures"] == {"status": "partial", "reasons": ["unlinked_sale"]}
    assert run["external_qty"] is None
    assert body["status"] == "unchecked"


def test_unreadable_order_records_never_read_as_matching_even_when_nothing_needs_them(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))
    (home / "ops.sqlite").write_bytes(b"this is not a database at all")

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    # No exit here needs the order records, so every row and check matches; the ledger still can't
    # claim it checked everything.
    assert body is not None and "order_records_unreadable" in body["notes"]
    assert {row["status"] for row in body["wallet"]["rows"]} == {"matches"}
    run = _run(body, "hand-sui")
    assert (run["quantity_check"]["status"], run["wallet_check"]["status"]) == ("matches", "matches")
    assert body["status"] == "unchecked"


class _TornRead:
    """An immutable read that another connection's checkpoint tore."""

    def execute(self, *_args, **_kwargs):
        raise sqlite3.DatabaseError("database disk image is malformed")

    def close(self) -> None:
        pass


@pytest.mark.parametrize("read_only_fails", [False, True])
def test_a_torn_immutable_read_of_the_order_records_is_retried_read_only(
    home: Path, monkeypatch, read_only_fails: bool
) -> None:
    _engine_run(home)
    home = _fresh_copy(home, "torn")
    real_connect = sqlite3.connect
    modes: list[str] = []

    def connect(target, *args, **kwargs):
        mode = str(target).rpartition("?")[2]
        modes.append(mode)
        if mode == "immutable=1" or (read_only_fails and mode == "mode=ro"):
            return _TornRead()
        return real_connect(target, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None and modes == ["immutable=1", "mode=ro"]
    if read_only_fails:
        # Unreadable twice: the records are reported unreadable and nothing reads as a mismatch.
        assert "order_records_unreadable" in body["notes"]
        assert body["status"] == "unchecked"
        assert not [row for row in body["wallet"]["rows"] if row["status"] == "mismatch"]
        run = _run(body, "j10-eth-breakout")
        assert "mismatch" not in (run["quantity_check"]["status"], run["wallet_check"]["status"])
    else:
        # The read-only retry read every exit intent: the ledger matches.
        assert body["status"] == "matches" and body["wallet"]["unlinked_fills"] == 0


def test_an_armed_run_with_no_fills_reads_empty_and_unchecked_never_zero_profit(home: Path) -> None:
    _arm_sui(home)

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    assert (run["fills"], run["owned_qty"], run["realized_pnl"], run["mark"], run["fee_source"]) == (
        0,
        "0",
        "0",
        None,
        "none",
    )
    assert (run["armed"], run["starting_cash"], run["wallet_qty"]) == (True, "1000", None)
    assert body["wallet"]["exists"] is False and body["status"] == "unchecked"
    assert {row["reason"] for row in body["wallet"]["rows"]} == {"no_wallet"}


def test_an_older_journal_without_mode_leaves_the_run_ambiguous_and_its_fills_external(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    older = _tick(T_FILL, entry_qty="100", entry_coid="E1")
    del older["detail"]["mode"]  # written before ticks recorded their mode
    _journal(home, older)

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    assert run["quantity_check"]["status"] == "ambiguous"
    # Its own share is not known, so neither is the rest of the coin: never "100 SUI of someone else's".
    assert (run["owned_qty"], run["wallet_qty"], run["external_qty"]) == ("0", "100", None)
    assert body["wallet"]["unlinked_fills"] == 1 and _row(body, "USD")["status"] == "matches"
    # An ambiguous run never reads as checked.
    assert body["status"] == "unchecked"


def test_a_stop_fill_the_journal_has_not_recorded_yet_still_counts_once(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    desk.bar("1.6000", "1.4000", "1.5000")
    desk.venue.snapshot()  # the entry's own stop fires; the next tick would record it
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    assert (run["owned_qty"], run["stop_fills"]) == ("0", 1)
    assert run["quantity_check"] == {"status": "matches", "journal_qty": "0", "fills_qty": "0", "difference": "0"}
    assert body["status"] == "matches"


def test_corrupt_fill_records_are_skipped_counted_and_their_missing_effect_is_shown(home: Path) -> None:
    _engine_run(home)

    def corrupt(state: dict) -> None:
        state["recent_fills"].insert(0, "not a fill")
        state["recent_fills"].append({"pair": "ETH-USD", "side": "buy", "qty": "NaN", "price": "1", "ts_ms": 1})
        state["recent_fills"].append({"pair": "ETH-USD", "side": "teleport", "qty": "1", "price": "1", "ts_ms": 1})
        state["recent_fills"][1]["qty"] = {"oops": True}  # the first real buy

    _rewrite_wallet(home, "coinbase", corrupt)

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None and body["skipped_fills"] == 4 and "fills_skipped" in body["notes"]
    # The real buy that was lost moved the wallet; without it the ledger cannot match, and says so.
    assert _row(body, "USD")["status"] == "mismatch" and body["status"] == "mismatch"


def test_unreadable_order_records_are_noted_and_leave_exits_unlinked(home: Path) -> None:
    _engine_run(home)
    corrupt = _with_garbage_order_records(home)

    body = project_paper_pnl_ledger(corrupt, venue="coinbase", pair="ETH-USD")

    assert body is not None and "order_records_unreadable" in body["notes"]
    # The signal exit is linked only through its Outbox intent, so it is now nobody's.
    assert body["wallet"]["unlinked_fills"] == 1
    run = _run(body, "j10-eth-breakout")
    assert run["figures"] == {"status": "partial", "reasons": ["order_records_unreadable"]}
    # Its quantity and holding can't be checked without the order records: unchecked, never a mismatch.
    assert (run["quantity_check"]["status"], run["wallet_check"]["status"]) == ("unchecked", "unchecked")
    eth = _row(body, "ETH")
    assert (eth["status"], eth["reason"]) == ("unchecked", "order_records_unreadable")
    assert _row(body, "USD")["status"] == "matches"
    assert body["status"] == "unchecked"
    assert not [row for row in body["wallet"]["rows"] if row["status"] == "mismatch"]


def test_the_order_records_read_closes_every_connection_it_opens(home: Path, monkeypatch) -> None:
    """An open SQLite handle keeps ``ops.sqlite`` from being moved or deleted on Windows: the read closes its own."""
    _engine_run(home)
    opened: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def recording_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(sqlite3, "connect", recording_connect)

    body = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert body is not None and body["status"] == "matches"
    assert opened, "the exit intents are read from ops.sqlite"
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")  # a closed connection refuses


# ---- 8: the route ----------------------------------------------------------------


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


def _tree(home: Path) -> dict[str, str]:
    """Every file under ``home`` with its digest, but SQLite's ``-shm`` read marks (lock state, not data)."""
    return {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        for p in sorted(home.rglob("*"))
        if not p.name.endswith("-shm")
    }


def test_the_route_serves_the_ledger_behind_the_session_gate(home: Path) -> None:
    _engine_run(home)
    app = _build_app(home)
    session = _session(app)
    path = "/api/v1/paper/pnl-ledger?venue=coinbase&pair=ETH-USD"

    assert _get(app, path, session=None) == (403, {"detail": "session required"})
    assert _get(app, path, session="invented") == (403, {"detail": "session required"})
    assert _get(app, path, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})
    status, body = _get(app, path, session=session)
    assert status == 200 and body == project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")
    assert (body["mode"], body["presentation"], body["disclaimer"]) == (
        "paper",
        "simulated",
        "Paper ledger from simulated fills, not live P&L",
    )


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("pair=ETH-USD", "invalid_venue"),
        ("venue=&pair=ETH-USD", "invalid_venue"),
        ("venue=nowhere", "invalid_venue"),
        ("venue=..%2Fcoinbase", "invalid_venue"),
        ("venue=Coinbase", "invalid_venue"),
        ("venue=coinbase&pair=", "invalid_pair"),
        ("venue=coinbase&pair=eth-usd", "invalid_pair"),
        ("venue=coinbase&pair=ETH%2FUSD", "invalid_pair"),
        ("venue=coinbase&pair=ETH-USD%0A", "invalid_pair"),
    ],
)
def test_a_bad_venue_or_pair_gets_a_400_in_the_house_error_shape(home: Path, query: str, code: str) -> None:
    _engine_run(home)
    app = _build_app(home)

    status, body = _get(app, f"/api/v1/paper/pnl-ledger?{query}", session=_session(app))

    assert status == 400
    assert set(body) == {"schema_version", "code", "detail"}
    assert (body["schema_version"], body["code"]) == ("1", code)


def test_a_selection_with_no_paper_run_is_a_404(home: Path) -> None:
    _engine_run(home)
    app = _build_app(home)
    session = _session(app)

    for path in ("venue=coinbase&pair=SOL-USD", "venue=kraken", "venue=kraken&pair=SUIUSD"):
        status, body = _get(app, f"/api/v1/paper/pnl-ledger?{path}", session=session)
        assert (status, body) == (
            404,
            {"schema_version": "1", "code": "no_paper_run", "detail": "No paper run on this venue and pair."},
        )


def test_a_corrupt_home_never_puts_exception_text_on_the_wire(home: Path) -> None:
    _engine_run(home)
    corrupt = _with_garbage_order_records(home)
    _wallet_file(corrupt, "coinbase").write_text("{not json", encoding="utf-8")
    with (corrupt / "journal" / "torn.jsonl").open("w", encoding="utf-8") as fh:
        fh.write('{"kind": "tick", "venue": "coinbase", "pack": 7, "detail": []}\n{"torn\n')
    app = _build_app(corrupt)

    status, body = _get(app, "/api/v1/paper/pnl-ledger?venue=coinbase&pair=ETH-USD", session=_session(app))

    assert status == 200 and body["status"] == "unchecked"
    assert {"wallet_unreadable", "order_records_unreadable"} <= set(body["notes"])
    text = json.dumps(body)
    for leak in ("Traceback", "Error", "Exception", "sqlite", "JSONDecode", str(corrupt), str(home)):
        assert leak not in text, leak


def test_reading_the_ledger_writes_nothing(home: Path) -> None:
    _engine_run(home)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)

    for path in (
        "venue=coinbase&pair=ETH-USD",
        "venue=coinbase",
        "venue=kraken&pair=SUIUSD",
        "venue=nowhere",
    ):
        _get(app, f"/api/v1/paper/pnl-ledger?{path}", session=session)

    assert _tree(home) == before
