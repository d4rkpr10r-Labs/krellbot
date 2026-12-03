"""Why a paper run differed from its backtest, bar by bar (backtest-to-paper attribution).

``GET /api/v1/paper/replay-compare`` (``project_replay_compare``) replays an
armed paper pack over the bars its paper ticks evaluated since it was armed,
through the research path (``ResearchService``: the same evaluator and
backtest engine a research run uses), on a dataset that covers those bars,
and lines each bar up with the run's journal tick.

The contract pinned here:

  1. Every bar since arm gets one class: ``match``, ``signal_gated`` (naming
     the gate the journal recorded, or the backtest rule), ``signal_without_
     fill``, ``bar_missing`` (naming the side that has no bar),
     ``decision_differs`` (showing both decisions), or ``unknown`` with a
     reason when the journal cannot tell, never a guessed class.
  2. A bar where both sides traded compares the paper fill price with the
     backtest's modelled fill price, as exact Decimal strings.
  3. The declared model differences between the paper venue and the backtest
     fill model are listed, each citing the code it comes from.
  4. Only Kraken and Coinbase arms are replayed; any other venue reads
     'venue not supported for replay'. No covering dataset, changed pack
     bytes and a run with no ticks are typed reasons, never a partial guess.
  5. The replay uses the armed record's exact pack bytes, finds its dataset
     through the M29.2 coverage manifest, and links the M29.1 research run of
     those bytes on that market.
  6. The route: the session gate, a 400 in the house shape, a 404 when no
     paper run is armed, labelled paper evidence and backtest, and nothing
     written to the home.

Every candle is synthetic fixture data, every fill a local paper simulation,
and every backtest figure a replay: none of it is live results or market
performance.
"""

from __future__ import annotations

import hashlib
import json
import time
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import (
    CLASSES,
    MODEL_DIFFERENCES,
    project_replay_compare,
)
from krellbot.backtest.engine import Backtester
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.data.cache import write_cache
from krellbot.pack.model import Candle
from krellbot.run import coid_for
from krellbot.strategy_ir.v1 import strip_editor
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_paper_run_fills_route import ETH_BREAKOUT, J10_ETH_CANDLES, _seed_rules

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000
HEADER, *J10_ROWS = J10_ETH_CANDLES.read_text(encoding="utf-8").strip().split("\n")
J10_BARS = [int(row.split(",")[0]) for row in J10_ROWS]
# What the research path's evaluator reads on each J10 bar (``target.reason``).
J10_SIGNALS = (
    ["warmup"] * 3
    + ["exit"]
    + ["entry"] * 6
    + ["exit"] * 7
    + ["entry", "flat", "exit", "flat", "entry", "flat", "entry"]
)
SLIP_UP = Decimal("1.0005")
SLIP_DOWN = Decimal("0.9995")
CENT = Decimal("0.01")
BODY_KEYS = {
    "schema_version",
    "mode",
    "basis",
    "label",
    "venue",
    "pair",
    "pack_id",
    "timeframe",
    "status",
    "unavailable",
    "window",
    "dataset",
    "research_run",
    "replay",
    "counts",
    "bar_count",
    "bars",
    "bars_omitted",
    "model_differences",
    "notes",
}
BAR_KEYS = {"bar_ts", "class", "side", "reason_code", "reason", "gate", "paper", "replay", "fill_comparisons"}


# ---- fixtures -----------------------------------------------------------------


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


def _candles(rows: list[str]) -> list[Candle]:
    out = []
    for row in rows:
        ts, open_, high, low, close, volume = row.split(",")
        out.append(Candle(int(ts), Decimal(open_), Decimal(high), Decimal(low), Decimal(close), Decimal(volume)))
    return out


def _store_dataset(home: Path, rows: list[str], *, venue: str = "coinbase", pair: str = "ETH-USD") -> str:
    """Import ``rows`` into the content-addressed dataset store, as a cache import does; its digest."""
    _path, digest = write_cache(home, venue, pair, "1h", _candles(rows))
    return digest


def _catalog_dataset(home: Path, rows: list[str], dataset_id: str = "j10") -> Path:
    """A user CSV named in ``datasets.json``: research runs it by ``dataset_id``."""
    path = home / "user-data" / f"{dataset_id}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    catalog = home / "datasets.json"
    body = json.loads(catalog.read_text(encoding="utf-8")) if catalog.exists() else {}
    body[dataset_id] = str(path)
    catalog.write_text(json.dumps(body), encoding="utf-8")
    return path


def _arm_eth(home: Path, pack: dict | None = None) -> kb_config.ArmedPack:
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    path = home / "eth-breakout.json"
    path.write_text(json.dumps(pack or ETH_BREAKOUT), encoding="utf-8")
    armed = PaperService(home=home).arm(
        path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id="replay-compare"
    )
    assert armed.ok, (armed.code, armed.message)
    (record,) = kb_config.load_config(home).armed
    return record


def _tick_engine(home: Path, venue: str, header: str, rows: list[str]) -> None:
    """One engine tick over ``rows``, as the hourly tick reads the day so far."""
    from krellbot.cli import cmd_tick

    csv = home / "data" / f"{venue}-{len(rows):02d}.csv"
    csv.parent.mkdir(exist_ok=True)
    csv.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    assert cmd_tick(["--venue", venue, "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0


def _eth_engine_run(home: Path, *, skip: tuple[int, ...] = (), paused: tuple[int, ...] = ()) -> kb_config.ArmedPack:
    """The engine's own paper ticks over the J10 ETH day, one bar at a time.

    A bar in ``skip`` gets no tick (the scheduler missed that hour); new buys
    are paused while the tick of a bar in ``paused`` runs.
    """
    armed = _arm_eth(home)
    service = PaperService(home=home)
    for index in range(len(J10_ROWS)):
        if index in skip:
            continue
        if index in paused:
            assert service.pause_entries(venue="coinbase", pair="ETH-USD").ok
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[: index + 1])
        if index in paused:
            assert service.resume_entries(venue="coinbase", pair="ETH-USD").ok
    return armed


def _wallet(home: Path, venue: str = "coinbase") -> dict:
    return json.loads((home / "run" / f"paper-{venue}.json").read_text(encoding="utf-8"))


def _stop_fill(fill_id: str, price: str, trigger: str) -> dict:
    return {
        "id": fill_id,
        "coid": fill_id,
        "kind": "stop",
        "pair": "ETH-USD",
        "side": "sell",
        "qty": "0.1",
        "price": price,
        "stop_price": trigger,
        "ts_ms": 1,
    }


def _write_wallet(home: Path, fills: list[dict]) -> None:
    wallet = home / "run" / "paper-coinbase.json"
    wallet.parent.mkdir(parents=True, exist_ok=True)
    wallet.write_text(
        json.dumps({"venue": "coinbase", "balances": {"USD": "700"}, "open_orders": [], "recent_fills": fills}),
        encoding="utf-8",
    )


def _journal(home: Path, *records: dict) -> None:
    path = home / "journal" / "2026-12.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")


def _tick(armed: kb_config.ArmedPack, index: int, reason: str, **fields: object) -> dict:
    """A paper tick record for J10 bar ``index`` with the keys ``run.tick`` journals."""
    detail = {
        "pair": armed.pair,
        "mode": "paper",
        "reason": reason,
        "entry_qty": "0",
        "exit_qty": "0",
        "stop_qty": "0",
        "owned_qty_after": "0",
        "entries_blocked": False,
        "entries_paused": False,
        "kill_switch": False,
        "ensure_stop_failed": False,
        "entry_coid": "",
        "no_double_order": False,
        "metadata_refusal": None,
        "intent_refused": None,
        "decision_trace_bars": index + 1,
        "decision_reason": reason,
        **fields,
    }
    return {
        "ts": armed.armed_at_ts + index + 1,
        "kind": "tick",
        "venue": armed.venue,
        "pack": armed.pack_id,
        "bar_ts": J10_BARS[index],
        "detail": detail,
    }


def _flat_until_entry(armed: kb_config.ArmedPack, **entry_fields: object) -> list[dict]:
    """J10 bars 0-3 as the replay reads them, then bar 4's entry signal with ``entry_fields``."""
    ticks = [_tick(armed, i, J10_SIGNALS[i]) for i in range(4)]
    return [*ticks, _tick(armed, 4, "entry", **entry_fields)]


def _long_until_exit(armed: kb_config.ArmedPack, **exit_fields: object) -> list[dict]:
    """J10 bars 0-9 with an entry on bar 4, then bar 10's exit signal with ``exit_fields``."""
    coid = coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue="coinbase",
        pair="ETH-USD",
        bar_ts=J10_BARS[4],
        intent="entry",
    )
    ticks = [_tick(armed, i, J10_SIGNALS[i]) for i in range(4)]
    ticks.append(_tick(armed, 4, "entry", entry_qty="0.1", owned_qty_after="0.1", entry_coid=coid))
    ticks.extend(_tick(armed, i, "entry", owned_qty_after="0.1") for i in range(5, 10))
    return [*ticks, _tick(armed, 10, "exit", owned_qty_after="0.1", **exit_fields)]


def _compare(home: Path, venue: str = "coinbase", pair: str = "ETH-USD") -> dict:
    body = project_replay_compare(home, venue=venue, pair=pair)
    assert body is not None
    return body


def _bar(body: dict, bar_ts: int) -> dict:
    (row,) = [b for b in body["bars"] if b["bar_ts"] == bar_ts]
    return row


def _classes(body: dict) -> dict[int, str]:
    return {b["bar_ts"]: b["class"] for b in body["bars"]}


# ---- 1 and 2: every bar since arm, and the fills ------------------------------------


def test_every_bar_the_paper_run_evaluated_is_classified_and_the_raised_stop_reads_decision_differs(
    home: Path,
) -> None:
    armed = _eth_engine_run(home)
    digest = _store_dataset(home, J10_ROWS)

    body = _compare(home)

    assert set(body) == BODY_KEYS
    assert body["status"] == "compared" and body["unavailable"] is None
    assert (body["venue"], body["pair"], body["pack_id"], body["timeframe"]) == (
        "coinbase",
        "ETH-USD",
        armed.pack_id,
        "1h",
    )
    assert body["window"] == {"from_bar_ms": J10_BARS[0], "to_bar_ms": J10_BARS[-1], "paper_ticks": 24}
    assert [b["bar_ts"] for b in body["bars"]] == J10_BARS
    assert all(set(b) == BAR_KEYS for b in body["bars"])
    assert body["bar_count"] == 24 and body["bars_omitted"] == 0
    assert set(body["counts"]) == set(CLASSES)
    assert body["counts"] == {
        "match": 23,
        "signal_gated": 0,
        "signal_without_fill": 0,
        "bar_missing": 0,
        "decision_differs": 1,
        "unknown": 0,
    }
    assert [b["paper"]["signal"] for b in body["bars"]] == J10_SIGNALS
    assert [b["replay"]["signal"] for b in body["bars"]] == J10_SIGNALS

    # Bar 10: the paper's raised stop (3403.11) filled at the open; the backtest's
    # entry stop (2963.885) did not, so the two hold different positions.
    stopped = _bar(body, J10_BARS[10])
    assert stopped["class"] == "decision_differs" and stopped["reason_code"] == "positions_differ"
    assert stopped["reason"] == (
        "Paper's stop filled on this bar and the backtest's did not, so they hold different positions."
    )
    assert stopped["side"] is None and stopped["gate"] is None
    assert (stopped["paper"]["position"], stopped["replay"]["position"]) == ("flat", "long")
    (paper_stop,) = stopped["paper"]["stops"]
    assert (paper_stop["price"], paper_stop["trigger"], paper_stop["trigger_bar_ts"]) == (
        "3059.98",
        "3403.11",
        J10_BARS[10],
    )
    # The backtest sells on bar 11, where its own stop fills before the queued exit.
    assert stopped["replay"]["action"] == "exited"
    modelled = stopped["replay"]["fill"]
    assert (modelled["kind"], modelled["bar_ts"]) == ("stop", J10_BARS[11])
    assert Decimal(modelled["price"]) == Decimal("2653.73") * SLIP_DOWN

    # The dataset was found in the content-addressed store, and its coverage is M29.2's.
    dataset = body["dataset"]
    assert dataset["data_manifest_sha256"] == digest
    assert dataset["source_kind"] == "content-addressed cache coinbase/ETH-USD/1h"
    assert dataset["dataset_id"] is None
    coverage = dataset["coverage"]
    assert (coverage["first_bar_ms"], coverage["last_bar_ms"], coverage["missing_count"]) == (
        J10_BARS[0],
        J10_BARS[-1],
        0,
    )
    assert coverage["label"] == "complete" and coverage["duplicate_count"] == 0

    # The replay is a backtest of the armed record's own pack bytes at the paper venue's costs.
    pack = json.loads(Path(armed.pack_path).read_text(encoding="utf-8"))
    replay = body["replay"]
    assert replay["pack_sha256"] == receipt_pack_sha256(strip_editor(pack))
    assert replay["data_manifest_sha256"] == digest
    assert (replay["fee_bps"], replay["slippage_bps"], replay["slippage_mult"]) == (120, 5, 1.0)
    assert replay["starting_cash"] == "1000"
    # The dataset starts at the first evaluated bar: no history, and the replay trades from there.
    assert (replay["history_bars"], replay["history_from_ms"], replay["trade_from_ms"]) == (0, None, J10_BARS[0])
    assert replay["to_ms"] == J10_BARS[-1]


def test_a_bar_both_sides_traded_compares_the_paper_fill_with_the_modelled_fill_exactly(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    fills = {f["coid"]: f for f in _wallet(home)["recent_fills"]}

    body = _compare(home)

    # Bar 4 buys: paper at bar 4's close plus slippage, rounded down to the cent;
    # the backtest at bar 5's open plus slippage, unrounded.
    entry = _bar(body, J10_BARS[4])
    assert entry["class"] == "match" and entry["reason_code"] == "same_decision"
    assert (entry["paper"]["action"], entry["replay"]["action"]) == ("entered", "entered")
    (compared,) = entry["fill_comparisons"]
    assert compared["kind"] == "entry"
    paper_buy = (Decimal("3046.99") * SLIP_UP).quantize(CENT, rounding=ROUND_DOWN)
    assert compared["paper_price"] == str(paper_buy) == "3048.51"
    assert compared["paper_price"] == fills[entry["paper"]["fill"]["coid"]]["price"]
    assert compared["paper_qty"] == "0.10696"
    assert compared["modelled_price"] == "3051.5650200"
    assert Decimal(compared["modelled_price"]) == Decimal("3050.04") * SLIP_UP
    assert compared["modelled_bar_ts"] == J10_BARS[5]
    # The backtest sizes 33% of 1000 at its own price and fee, in 8-decimal steps.
    assert compared["modelled_qty"] == "0.10685892"

    # Bar 19 exits: paper at bar 19's close less slippage, the backtest at bar 20's open.
    exit_ = _bar(body, J10_BARS[19])
    assert exit_["class"] == "match"
    (sold,) = exit_["fill_comparisons"]
    assert sold["kind"] == "exit"
    assert sold["paper_price"] == str((Decimal("1816.59") * SLIP_DOWN).quantize(CENT, rounding=ROUND_DOWN))
    assert Decimal(sold["modelled_price"]) == Decimal("1816.59") * SLIP_DOWN
    assert sold["modelled_bar_ts"] == J10_BARS[20]
    for b in body["bars"]:
        for comparison in b["fill_comparisons"]:
            for key in ("paper_price", "modelled_price", "paper_qty", "modelled_qty"):
                assert "E" not in comparison[key] and "e" not in comparison[key]

    # A bar where neither side trades has nothing to compare.
    assert _bar(body, J10_BARS[6])["fill_comparisons"] == []


def test_a_paused_entry_reads_gated_by_the_pause_and_the_positions_then_differ(home: Path) -> None:
    _eth_engine_run(home, paused=(17,))
    _store_dataset(home, J10_ROWS)

    body = _compare(home)

    gated = _bar(body, J10_BARS[17])
    assert gated["class"] == "signal_gated" and gated["side"] == "paper"
    assert gated["gate"]["code"] == "entries_paused"
    assert gated["gate"]["journaled"] == "entries_paused"
    assert (gated["paper"]["action"], gated["replay"]["action"]) == ("none", "entered")
    assert gated["fill_comparisons"] == []
    # The backtest bought; the paper run did not, until both are flat again on bar 20.
    for index in (18, 19):
        row = _bar(body, J10_BARS[index])
        assert row["class"] == "decision_differs" and row["reason_code"] == "positions_differ"
        assert (row["paper"]["position"], row["replay"]["position"]) == ("flat", "long")
    assert _bar(body, J10_BARS[20])["class"] == "match"
    assert body["counts"]["signal_gated"] == 1 and body["counts"]["decision_differs"] == 3


def test_a_bar_on_one_side_only_reads_bar_missing_and_names_that_side(home: Path) -> None:
    # The scheduler missed bar 13's hour; the dataset has no bar 15.
    _eth_engine_run(home, skip=(13,))
    _store_dataset(home, [row for i, row in enumerate(J10_ROWS) if i != 15])

    body = _compare(home)

    no_tick = _bar(body, J10_BARS[13])
    assert (no_tick["class"], no_tick["side"], no_tick["reason_code"]) == ("bar_missing", "paper", "paper_tick_missing")
    assert no_tick["paper"] is None and no_tick["replay"]["signal"] == "exit"
    no_bar = _bar(body, J10_BARS[15])
    assert (no_bar["class"], no_bar["side"], no_bar["reason_code"]) == ("bar_missing", "replay", "replay_bar_missing")
    assert no_bar["replay"] is None and no_bar["paper"]["signal"] == "exit"
    assert body["counts"]["bar_missing"] == 2
    assert body["window"]["paper_ticks"] == 23
    assert body["dataset"]["coverage"]["missing_count"] == 1
    assert body["dataset"]["coverage"]["missing_first"] == [J10_BARS[15]]


SUI_PACK = {
    "schema_version": 1,
    "id": "sui-always-in",
    "version": "1.0.0",
    "label": "SUI always in",
    "author": "replay-compare tests",
    "timeframe": "1h",
    "indicators": {"ma": {"fn": "sma", "src": "close", "len": 2}},
    "entry": {"all": [["volume", ">", 0], ["ma", ">", 0]]},
    "exit": ["ma", "<", 0],
    "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 5}},
    "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
}
SUI_T0 = 1_772_406_000_000
SUI_ROWS = [
    f"{SUI_T0 + i * HOUR_MS},{o},{h},{low},{c},100"
    for i, (o, h, low, c) in enumerate(
        [
            ("2.00", "2.01", "1.99", "2.00"),
            ("2.00", "2.02", "1.99", "2.00"),
            ("2.01", "2.03", "2.00", "2.02"),
            ("2.00", "2.00", "1.80", "1.85"),
            ("1.86", "1.90", "1.85", "1.88"),
            ("1.88", "1.92", "1.87", "1.90"),
            ("1.90", "1.91", "1.89", "1.90"),
        ]
    )
]


def test_a_kraken_stop_then_re_entry_on_one_tick_reads_gated_by_the_backtest_stop_bar_rule(home: Path) -> None:
    """Paper fills its stop in the tick's snapshot, then buys again on that tick; the backtest does not.

    The paper re-entry right after a stop is already parked (docs/milestones/PARKING.md,
    the J10 ETH stop line); this pins how the comparison names it.
    """
    _seed_rules(home, "kraken", "SUIUSD", "SUI", "USD", price_increment="0.0001")
    path = home / "sui.json"
    path.write_text(json.dumps(SUI_PACK), encoding="utf-8")
    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    for count in range(1, len(SUI_ROWS)):
        _tick_engine(home, "kraken", HEADER, SUI_ROWS[:count])
    _store_dataset(home, SUI_ROWS, venue="kraken", pair="SUIUSD")

    body = _compare(home, "kraken", "SUIUSD")

    assert body["status"] == "compared"
    bars = [SUI_T0 + i * HOUR_MS for i in range(6)]
    assert [b["class"] for b in body["bars"]] == [
        "match",
        "match",
        "match",
        "signal_gated",
        "decision_differs",
        "match",
    ]
    stop_bar = _bar(body, bars[3])
    assert stop_bar["side"] == "replay" and stop_bar["gate"]["code"] == "stop_bar"
    assert stop_bar["replay"]["held_by"] == "stop_bar"
    assert stop_bar["gate"]["journaled"] is None
    assert (stop_bar["paper"]["action"], stop_bar["replay"]["action"]) == ("entered", "none")
    (stop,) = [c for c in stop_bar["fill_comparisons"] if c["kind"] == "stop"]
    # Paper's stop was raised to 2.02 x 0.95 = 1.919; the backtest's stayed at 2.00 x 0.95 = 1.90.
    assert stop["paper_price"] == str((Decimal("1.919") * SLIP_DOWN).quantize(Decimal("0.0001"), rounding=ROUND_DOWN))
    assert Decimal(stop["modelled_price"]) == Decimal("1.90") * SLIP_DOWN
    assert stop_bar["paper"]["stops"][0]["trigger"] == "1.9190"
    differs = _bar(body, bars[4])
    assert (differs["paper"]["position"], differs["replay"]["position"]) == ("long", "flat")
    assert body["replay"]["fee_bps"] == 40


def test_when_both_stops_filled_the_reason_never_says_only_one_did(home: Path) -> None:
    """Paper's stop sold part of the position on the bar the backtest's stop sold all of it."""
    _seed_rules(home, "kraken", "SUIUSD", "SUI", "USD", price_increment="0.0001")
    path = home / "sui.json"
    path.write_text(json.dumps(SUI_PACK), encoding="utf-8")
    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    (armed,) = kb_config.load_config(home).armed
    _store_dataset(home, SUI_ROWS, venue="kraken", pair="SUIUSD")
    bars = [SUI_T0 + i * HOUR_MS for i in range(4)]

    def tick(index: int, reason: str, **fields: object) -> dict:
        record = _tick(armed, 0, reason, **fields)
        return {**record, "ts": armed.armed_at_ts + index + 1, "bar_ts": bars[index]}

    coid = coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue="kraken",
        pair="SUIUSD",
        bar_ts=bars[1],
        intent="entry",
    )
    fired = f"stop-SUIUSD-{bars[3]}"
    _journal(
        home,
        tick(0, "warmup"),
        tick(1, "entry", entry_qty="100", owned_qty_after="100", entry_coid=coid),
        tick(2, "entry", owned_qty_after="100"),
        tick(3, "entry", stop_qty="50", stop_fill_ids=[fired], owned_qty_after="50"),
    )

    row = _bar(_compare(home, "kraken", "SUIUSD"), bars[3])

    assert (row["class"], row["reason_code"]) == ("decision_differs", "positions_differ")
    assert row["paper"]["stops"][0]["trigger_bar_ts"] == bars[3] and row["replay"]["stop"] is not None
    assert row["reason"] == (
        "Paper and the backtest came into this bar holding different positions (paper long, backtest flat)."
    )


# ---- 1: gates, fills not made, unknowns -------------------------------------------


@pytest.mark.parametrize(
    ("fields", "code", "journaled"),
    [
        ({"kill_switch": True, "entries_paused": True}, "kill_switch", "kill_switch"),
        ({"entries_paused": True}, "entries_paused", "entries_paused"),
        ({"entries_blocked": True}, "license", "entries_blocked"),
        ({"intent_refused": "daily_loss_limit"}, "daily_loss", "daily_loss_limit"),
        ({"intent_refused": "loss_limit_unavailable"}, "daily_loss", "loss_limit_unavailable"),
        ({"intent_refused": "ownership_ambiguous"}, "ownership_ambiguous", "ownership_ambiguous"),
        ({"intent_refused": "store_full"}, "intent_refused", "store_full"),
        ({"metadata_refusal": "metadata_stale"}, "instrument_metadata", "metadata_stale"),
        ({"entry_skipped": "minimum_not_met"}, "entry_skipped", "minimum_not_met"),
    ],
)
def test_an_entry_the_journal_held_names_the_gate(home: Path, fields: dict, code: str, journaled: str) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed, **fields))

    row = _bar(_compare(home), J10_BARS[4])

    assert (row["class"], row["side"], row["reason_code"]) == ("signal_gated", "paper", "gated")
    assert row["gate"]["code"] == code and row["gate"]["journaled"] == journaled
    assert isinstance(row["gate"]["text"], str) and row["gate"]["text"]
    assert row["replay"]["action"] == "entered"


@pytest.mark.parametrize(
    ("fields", "code", "journaled"),
    [
        ({"exits_held_by": ["unlinked-sell"]}, "exits_held", "exits_held_by"),
        ({"exits_pending": ["earlier-exit"]}, "exit_pending", "exits_pending"),
        ({"intent_refused": "store_full"}, "intent_refused", "store_full"),
    ],
)
def test_an_exit_the_journal_held_names_the_hold(home: Path, fields: dict, code: str, journaled: str) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_long_until_exit(armed, **fields))

    row = _bar(_compare(home), J10_BARS[10])

    assert (row["class"], row["side"]) == ("signal_gated", "paper")
    assert row["gate"]["code"] == code and row["gate"]["journaled"] == journaled
    assert (row["paper"]["position"], row["replay"]["position"]) == ("long", "long")


def test_an_entry_the_tick_sent_without_a_paper_fill_reads_signal_without_fill(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    sent = coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue="coinbase",
        pair="ETH-USD",
        bar_ts=J10_BARS[4],
        intent="entry",
    )
    _journal(home, *_flat_until_entry(armed, entry_coid=sent))

    row = _bar(_compare(home), J10_BARS[4])

    assert (row["class"], row["side"], row["reason_code"]) == ("signal_without_fill", "paper", "paper_entry_not_filled")
    assert row["gate"] is None


def test_an_exit_due_without_a_paper_sale_reads_signal_without_fill(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_long_until_exit(armed))

    row = _bar(_compare(home), J10_BARS[10])

    assert (row["class"], row["side"], row["reason_code"]) == ("signal_without_fill", "paper", "paper_exit_not_filled")


def test_an_unsent_entry_with_no_journaled_gate_reads_unknown_never_a_guess(home: Path) -> None:
    """The tick holds entries for unresolved orders (``reconcile_blocked``) but does not journal it."""
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed))

    row = _bar(_compare(home), J10_BARS[4])

    assert (row["class"], row["side"], row["reason_code"]) == ("unknown", "paper", "entry_hold_not_journaled")
    assert row["gate"] is None
    assert "reconcile_blocked" in row["reason"]


def test_a_paper_stop_on_the_forming_bar_after_a_decision_reads_decision_differs_and_says_so(home: Path) -> None:
    """A forming bar can fill paper's stop before the tick decides the closed bar before it.

    The tick then buys again on the same tick (parked: docs/milestones/PARKING.md, the J10 ETH stop line);
    the backtest is still long on that closed bar.
    """
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    ticks = _long_until_exit(armed)[:6]
    fired = f"stop-ETH-USD-{J10_BARS[7]}"
    ticks.append(
        _tick(armed, 6, "entry", entry_qty="0.1", stop_qty="0.1", stop_fill_ids=[fired], owned_qty_after="0.1")
    )
    _journal(home, *ticks)
    _write_wallet(home, [_stop_fill(fired, "3100.00", "3101.55")])

    row = _bar(_compare(home), J10_BARS[6])

    assert (row["class"], row["reason_code"]) == ("decision_differs", "positions_differ")
    assert "still-forming bar" in row["reason"]
    (stop,) = row["paper"]["stops"]
    assert (stop["price"], stop["trigger"], stop["trigger_bar_ts"]) == ("3100.00", "3101.55", J10_BARS[7])
    assert (row["paper"]["position"], row["paper"]["action"]) == ("flat", "entered")
    assert (row["replay"]["position"], row["replay"]["stop"]) == ("long", None)


def test_a_different_signal_reads_decision_differs_with_both_decisions(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    ticks = _flat_until_entry(armed)
    ticks[-1] = _tick(armed, 4, "flat")
    _journal(home, *ticks)

    row = _bar(_compare(home), J10_BARS[4])

    assert (row["class"], row["reason_code"]) == ("decision_differs", "signals_differ")
    assert (row["paper"]["signal"], row["replay"]["signal"]) == ("flat", "entry")
    assert (row["paper"]["action"], row["replay"]["action"]) == ("none", "entered")


def test_two_ticks_for_one_bar_or_an_unreadable_tick_read_unknown(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    ticks = _flat_until_entry(armed)
    unreadable = _tick(armed, 2, "warmup", owned_qty_after="lots")
    _journal(home, *ticks[:2], unreadable, ticks[3], ticks[4], {**ticks[4], "ts": ticks[4]["ts"] + 1})

    body = _compare(home)

    assert (_bar(body, J10_BARS[2])["class"], _bar(body, J10_BARS[2])["reason_code"]) == ("unknown", "tick_unreadable")
    twice = _bar(body, J10_BARS[4])
    assert (twice["class"], twice["reason_code"]) == ("unknown", "duplicate_ticks")


def test_a_dataset_that_ends_on_an_actionable_bar_reads_unknown_for_the_replay(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS[:5])
    _journal(home, *_flat_until_entry(armed, entry_qty="0.1", owned_qty_after="0.1"))

    row = _bar(_compare(home), J10_BARS[4])

    assert (row["class"], row["side"], row["reason_code"]) == ("unknown", "replay", "dataset_ends")
    assert row["replay"]["action"] == "none" and row["replay"]["held_by"] == "dataset_ends"


def test_ticks_before_the_arm_and_records_that_are_not_evaluations_are_not_bars(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    old = {**_tick(armed, 0, "warmup"), "ts": armed.armed_at_ts - 10}
    other_pack = {**_tick(armed, 1, "warmup"), "pack": "someone-else"}
    other_pair = _tick(armed, 0, "warmup", pair="BTC-USD")
    live = _tick(armed, 1, "warmup", mode="live")
    reconciled = _tick(armed, 3, "reconciled")
    no_candles = {**_tick(armed, 3, "no_candles"), "bar_ts": 0}
    _journal(home, old, other_pack, other_pair, live, reconciled, no_candles, *_flat_until_entry(armed)[2:4])

    body = _compare(home)

    assert [b["bar_ts"] for b in body["bars"]] == [J10_BARS[2], J10_BARS[3]]
    assert body["window"] == {"from_bar_ms": J10_BARS[2], "to_bar_ms": J10_BARS[3], "paper_ticks": 2}


# ---- 4: typed reasons ---------------------------------------------------------------


def _unavailable(body: dict, code: str) -> None:
    assert body["status"] == "unavailable"
    assert body["unavailable"]["code"] == code
    assert isinstance(body["unavailable"]["message"], str) and body["unavailable"]["message"]
    assert body["bars"] == [] and body["counts"] is None and body["bar_count"] is None
    # The declared model differences hold whatever the data.
    assert body["model_differences"] == MODEL_DIFFERENCES


def test_an_arm_on_another_venue_reads_venue_not_supported_for_replay(home: Path) -> None:
    _seed_rules(home, "binance", "BTCUSDT", "BTC", "USDT")
    path = home / "btc.json"
    path.write_text(
        json.dumps({**ETH_BREAKOUT, "id": "btc-breakout", "markets": [{"venue": "binance", "pair": "BTCUSDT"}]}),
        encoding="utf-8",
    )
    assert PaperService(home=home).arm(path, venue="binance", mode="paper", paper_balance=Decimal(1000)).ok

    body = _compare(home, "binance", "BTCUSDT")

    _unavailable(body, "venue_not_supported_for_replay")
    assert body["unavailable"]["message"] == "venue not supported for replay"


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param(None, id="no dataset at all"),
        pytest.param(J10_ROWS[:20], id="ends before the last tick"),
        pytest.param(J10_ROWS[1:], id="starts after the first tick"),
    ],
)
def test_no_dataset_covering_every_tick_is_a_typed_reason_never_a_partial_replay(home: Path, rows) -> None:
    _eth_engine_run(home)
    if rows is not None:
        _store_dataset(home, rows)

    body = _compare(home)

    _unavailable(body, "no_covering_dataset")
    assert body["window"] == {"from_bar_ms": J10_BARS[0], "to_bar_ms": J10_BARS[-1], "paper_ticks": 24}


def test_a_user_csv_no_research_run_names_for_this_market_is_not_used(home: Path) -> None:
    """A user CSV says nothing about its market, so only one a research run of this market used is replayed."""
    _eth_engine_run(home)
    _catalog_dataset(home, J10_ROWS)

    _unavailable(_compare(home), "no_covering_dataset")


def test_pack_bytes_changed_since_arm_refuse_the_replay(home: Path) -> None:
    armed = _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    Path(armed.pack_path).write_text(json.dumps({**ETH_BREAKOUT, "label": "edited"}), encoding="utf-8")

    _unavailable(_compare(home), "pack_changed_since_arm")


def test_a_run_with_no_tick_since_arm_is_a_typed_reason(home: Path) -> None:
    _arm_eth(home)
    _store_dataset(home, J10_ROWS)

    body = _compare(home)

    _unavailable(body, "no_ticks_since_arm")
    assert body["window"] is None


def test_a_venue_pair_with_no_paper_arm_reads_none(home: Path) -> None:
    _arm_eth(home)

    assert project_replay_compare(home, venue="kraken", pair="SUIUSD") is None


def test_a_live_arm_is_never_read(home: Path) -> None:
    config = kb_config.Config(
        armed=[
            kb_config.ArmedPack(
                pack_path=str(home / "missing-live-pack.json"),
                pack_sha256="0" * 64,
                pack_id="live-pack",
                pack_version="1.0.0",
                venue="coinbase",
                pair="ETH-USD",
                cap=Decimal(10),
                stop=Decimal(0),
                mode="live",
                starting_cash=None,
                requires_license=False,
                armed_at_ts=1,
            )
        ]
    )
    kb_config.save_config(home, config)

    assert project_replay_compare(home, venue="coinbase", pair="ETH-USD") is None


# ---- 5: the research path and the research run --------------------------------------


def test_the_replay_links_the_research_run_of_the_armed_pack_bytes_and_its_dataset(home: Path) -> None:
    from tests.test_ns06_jobs import _bootstrap_session, _get_job, _submit_job
    from tests.test_ns06_jobs import _build_app as _build_jobs_app

    armed = _eth_engine_run(home)
    _catalog_dataset(home, J10_ROWS, "j10-eth")
    app = _build_jobs_app(home)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_job(
        app, csrf, session, {"kind": "research.backtest", "pack_path": armed.pack_path, "dataset_id": "j10-eth"}
    )
    assert status in (200, 201, 202), job
    deadline = time.monotonic() + 30
    snapshot = job
    while time.monotonic() < deadline and snapshot["state"] not in {"succeeded", "failed", "cancelled"}:
        time.sleep(0.02)
        _status, snapshot = _get_job(app, csrf, session, job["id"])
    assert snapshot["state"] == "succeeded", snapshot
    run_record = app.state.krellbot.jobs.run_for(job["id"])["run"]

    status, body = _get(app, "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD", session=session)

    assert status == 200 and body["status"] == "compared"
    assert body["research_run"]["run_id"] == run_record["run_id"]
    assert body["research_run"]["data_manifest_sha256"] == run_record["inputs"]["data_manifest_sha256"]
    assert body["research_run"]["same_dataset"] is True
    # The user CSV was found through the research run's coverage manifest and the catalog.
    assert body["dataset"]["source_kind"] == "user CSV — venue not verified"
    assert body["dataset"]["dataset_id"] == "j10-eth"
    assert body["dataset"]["data_manifest_sha256"] == run_record["inputs"]["data_manifest_sha256"]
    assert body["replay"]["pack_sha256"] == run_record["inputs"]["pack_sha256"]
    # The research run started with research's default cash; the replay starts with the run's own.
    assert body["replay"]["starting_cash"] == "1000"
    assert body["counts"]["match"] == 23


def test_without_a_research_run_the_link_reads_none_with_a_note(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)

    status, body = _get(app, "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD", session=_session(app))

    assert status == 200 and body["research_run"] is None
    assert any("research run" in note for note in body["notes"])


# ---- the replay starts where paper started ----------------------------------------

DAY_MS = 24 * HOUR_MS
# The J10 day again, a day earlier: history before the paper run's first bar, with trades of its own.
J10_HISTORY_ROWS = [f"{int(row.split(',')[0]) - DAY_MS},{row.split(',', 1)[1]}" for row in J10_ROWS]


def test_the_replay_warms_up_on_history_but_trades_nothing_before_the_first_compared_bar(home: Path) -> None:
    """Indicators read the history; the replay comes to paper's first bar flat with exactly its starting cash."""
    rows = J10_HISTORY_ROWS + J10_ROWS
    _arm_eth(home)
    for index in range(len(J10_ROWS)):
        # The tick's reader returns the history too, as a public candle fetch does.
        _tick_engine(home, "coinbase", HEADER, rows[: len(J10_HISTORY_ROWS) + index + 1])
    _store_dataset(home, rows)
    # A backtest that traded the history would come to J10 bar 0 long, with other cash.
    traded = Backtester(ETH_BREAKOUT, _candles(rows), starting_cash=Decimal(1000), fee_bps=120, slippage_bps=5)
    before = traded.run()[len(J10_HISTORY_ROWS) - 1]
    assert traded.trade_count > 0 and before.qty_after > 0 and before.cash_after != Decimal(1000)

    body = _compare(home)

    replay = body["replay"]
    assert (replay["history_bars"], replay["history_from_ms"]) == (24, J10_BARS[0] - DAY_MS)
    assert (replay["trade_from_ms"], replay["history_missing_count"], replay["starting_cash"]) == (
        J10_BARS[0],
        0,
        "1000",
    )
    assert body["window"]["from_bar_ms"] == J10_BARS[0]
    assert [b["bar_ts"] for b in body["bars"]] == J10_BARS
    # Warm indicators: bars 0-3 read a signal, not warmup, on both sides.
    assert [b["replay"]["signal"] for b in body["bars"][:4]] == ["exit"] * 4
    assert [b["paper"]["signal"] for b in body["bars"]] == [b["replay"]["signal"] for b in body["bars"]]
    first = _bar(body, J10_BARS[0])
    assert first["class"] == "match" and first["replay"]["position"] == "flat"
    # The first modelled entry is sized from the run's 1000, not from cash the history left.
    (entry,) = _bar(body, J10_BARS[4])["fill_comparisons"]
    price = Decimal(entry["modelled_price"])
    budget = Decimal(1000) * 33 / 100
    assert Decimal(entry["modelled_qty"]) == (budget / (price * Decimal("1.012"))).quantize(
        Decimal("0.00000001"), rounding=ROUND_DOWN
    )
    assert body["counts"]["match"] == 23 and body["counts"]["decision_differs"] == 1


def test_a_run_first_ticking_mid_dataset_starts_flat_there(home: Path) -> None:
    """A replay of past candles whose first tick is bar 6: the backtest's own bar-4 entry is history, not a position."""
    _eth_engine_run(home, skip=tuple(range(6)))
    _store_dataset(home, J10_ROWS)

    body = _compare(home)

    assert body["counts"] == {
        "match": 18,
        "signal_gated": 0,
        "signal_without_fill": 0,
        "bar_missing": 0,
        "decision_differs": 0,
        "unknown": 0,
    }
    assert (body["replay"]["history_bars"], body["replay"]["trade_from_ms"]) == (6, J10_BARS[6])
    first = _bar(body, J10_BARS[6])
    assert (first["paper"]["action"], first["replay"]["position"], first["replay"]["action"]) == (
        "entered",
        "flat",
        "entered",
    )


def test_history_reaches_back_at_most_the_replay_history_bars(home: Path, monkeypatch) -> None:
    import krellbot.application.paper_replay_compare as compare

    _eth_engine_run(home, skip=tuple(range(6)))
    _store_dataset(home, J10_ROWS)
    monkeypatch.setattr(compare, "REPLAY_HISTORY_BARS", 4)

    replay = _compare(home)["replay"]

    assert (replay["history_bars"], replay["history_from_ms"], replay["trade_from_ms"]) == (4, J10_BARS[2], J10_BARS[6])


def test_bars_between_the_arm_and_the_first_tick_read_bar_missing_on_the_paper_side(home: Path) -> None:
    """Armed a minute into bar 4, first ticked on bar 6: bars 4 and 5 were due and no tick evaluated them."""
    _eth_engine_run(home, skip=tuple(range(6)))
    config = kb_config.load_config(home)
    config.armed[0].armed_at_ts = J10_BARS[4] // 1000 + 60
    kb_config.save_config(home, config)
    _store_dataset(home, J10_ROWS)

    body = _compare(home)

    assert body["window"]["from_bar_ms"] == J10_BARS[4]
    assert body["replay"]["trade_from_ms"] == J10_BARS[4]
    # Bar 3 closed before the arm: history, not a missed bar.
    assert [b["bar_ts"] for b in body["bars"]] == J10_BARS[4:]
    for index in (4, 5):
        row = _bar(body, J10_BARS[index])
        assert (row["class"], row["side"], row["reason_code"]) == ("bar_missing", "paper", "paper_tick_missing")
    # The backtest bought on bar 4's signal; paper, ticking first on bar 6, was flat.
    first_tick = _bar(body, J10_BARS[6])
    assert (first_tick["class"], first_tick["reason_code"]) == ("decision_differs", "positions_differ")
    assert body["counts"]["bar_missing"] == 2


def test_a_run_whose_first_tick_evaluates_the_bar_forming_at_its_arm_misses_no_bar(home: Path) -> None:
    """The usual schedule: armed during bar 6, the next tick evaluates bar 6 once it closes."""
    _eth_engine_run(home, skip=tuple(range(6)))
    config = kb_config.load_config(home)
    config.armed[0].armed_at_ts = J10_BARS[6] // 1000 + 1800
    kb_config.save_config(home, config)
    _store_dataset(home, J10_ROWS)

    body = _compare(home)

    assert body["window"]["from_bar_ms"] == J10_BARS[6]
    assert body["counts"]["bar_missing"] == 0 and body["counts"]["match"] == 18


# ---- more branches pinned ---------------------------------------------------------


def test_a_sale_paper_made_because_it_could_not_place_its_stop_reads_decision_differs(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    ticks = _long_until_exit(armed)[:7]
    ticks.append(_tick(armed, 7, "entry", exit_qty="0.1", owned_qty_after="0", ensure_stop_failed=True))
    _journal(home, *ticks)

    row = _bar(_compare(home), J10_BARS[7])

    assert (row["class"], row["reason_code"]) == ("decision_differs", "stop_unplaced_exit")
    assert (row["paper"]["position"], row["paper"]["action"]) == ("long", "sold_stop_unplaced")
    assert row["paper"]["fill"]["kind"] == "exit"
    assert (row["replay"]["position"], row["replay"]["action"]) == ("long", "none")


def test_an_entry_the_backtest_could_not_fund_reads_signal_without_fill_for_the_replay(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    config = kb_config.load_config(home)
    config.armed[0].starting_cash = Decimal("0.00001")
    kb_config.save_config(home, config)

    row = _bar(_compare(home), J10_BARS[4])

    assert (row["class"], row["side"], row["reason_code"]) == (
        "signal_without_fill",
        "replay",
        "replay_entry_not_funded",
    )
    assert (row["paper"]["action"], row["replay"]["action"], row["replay"]["fill"]) == (
        "entered",
        "entry_not_funded",
        None,
    )
    assert row["fill_comparisons"] == []


def test_an_entry_paper_could_not_fund_names_the_journaled_cash_gate(home: Path) -> None:
    """Paper balance 2 at a 33% cap is 0.66 of cash, under the 1 USD minimum: the entry is never placed."""
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    path = home / "eth-breakout.json"
    path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    assert PaperService(home=home).arm(path, venue="coinbase", mode="paper", paper_balance=Decimal(2)).ok
    for index in range(6):
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[: index + 1])
    _store_dataset(home, J10_ROWS)

    row = _bar(_compare(home), J10_BARS[4])

    assert (row["class"], row["side"], row["reason_code"]) == ("signal_gated", "paper", "gated")
    assert (row["gate"]["code"], row["gate"]["journaled"]) == ("entry_skipped", "insufficient_cash")
    assert "not enough cash" in row["gate"]["text"]
    assert row["replay"]["action"] == "entered"
    assert _wallet(home)["recent_fills"] == []


def test_a_paper_stop_on_an_earlier_bar_no_tick_evaluated_says_so(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    ticks = _long_until_exit(armed)[:7]
    fired = f"stop-ETH-USD-{J10_BARS[7]}"
    ticks.append(
        _tick(armed, 8, "entry", stop_qty="0.1", stop_fill_ids=[fired], owned_qty_after="0", entries_paused=True)
    )
    _journal(home, *ticks)
    _write_wallet(home, [_stop_fill(fired, "3300.00", "3301.55")])

    body = _compare(home)

    assert _bar(body, J10_BARS[7])["class"] == "bar_missing"
    row = _bar(body, J10_BARS[8])
    assert (row["class"], row["reason_code"]) == ("decision_differs", "positions_differ")
    assert row["reason"] == (
        "Paper's stop filled on an earlier bar that no tick evaluated, and the backtest's did not, "
        "so they hold different positions."
    )
    assert row["paper"]["stops"][0]["trigger_bar_ts"] == J10_BARS[7]


def test_a_fill_after_a_gap_in_the_dataset_is_never_compared_as_a_match(home: Path) -> None:
    """With bar 5 missing, the backtest fills bar 4's entry at bar 6's open: not paper's next bar."""
    _eth_engine_run(home)
    _store_dataset(home, [row for index, row in enumerate(J10_ROWS) if index != 5])

    body = _compare(home)

    row = _bar(body, J10_BARS[4])
    assert (row["class"], row["side"], row["reason_code"]) == ("unknown", "replay", "replay_fill_after_gap")
    assert row["replay"]["fill"]["bar_ts"] == J10_BARS[6]
    assert row["fill_comparisons"] == []
    assert _bar(body, J10_BARS[5])["class"] == "bar_missing"


def test_a_locked_holdout_on_the_compared_bars_is_a_typed_reason_and_one_on_history_only_is_not(home: Path) -> None:
    from krellbot.research.holdout_locks import HoldoutLockKey, holdout_locks_path, record_holdout_lock

    rows = J10_HISTORY_ROWS + J10_ROWS
    _arm_eth(home)
    for index in range(len(J10_ROWS)):
        _tick_engine(home, "coinbase", HEADER, rows[: len(J10_HISTORY_ROWS) + index + 1])
    _store_dataset(home, rows)
    key = HoldoutLockKey(strategy_id=ETH_BREAKOUT["id"], venue="coinbase", pair="ETH-USD", tf="1h")
    # Locked on the history day only: those bars are evaluated, never traded or scored.
    record_holdout_lock(
        home,
        key,
        holdout_from_ms=J10_BARS[0] - DAY_MS,
        holdout_to_ms=J10_BARS[-1] - DAY_MS,
        locked_at="2026-03-01T00:00:00Z",
        job_id="fixture-job",
        run_id=None,
    )
    assert _compare(home)["status"] == "compared"

    # The same strategy locked on bars the replay trades instead.
    holdout_locks_path(home).unlink()
    record_holdout_lock(
        home,
        key,
        holdout_from_ms=J10_BARS[10],
        holdout_to_ms=J10_BARS[12],
        locked_at="2026-03-01T00:00:00Z",
        job_id="fixture-job",
        run_id=None,
    )
    body = _compare(home)

    _unavailable(body, "holdout_locked")
    assert body["unavailable"]["refusal_code"] == "holdout_overlap"


def test_bars_listed_are_the_newest_and_counts_cover_every_bar(home: Path, monkeypatch) -> None:
    import krellbot.application.paper_replay_compare as compare

    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    monkeypatch.setattr(compare, "BARS_LISTED_MAX", 5)

    body = _compare(home)

    assert [b["bar_ts"] for b in body["bars"]] == J10_BARS[-5:]
    assert (body["bar_count"], body["bars_omitted"], sum(body["counts"].values())) == (24, 19, 24)


def test_a_store_file_whose_bytes_are_not_its_digest_is_not_a_dataset(home: Path) -> None:
    from krellbot.data.cache import dataset_version_path

    _eth_engine_run(home)
    impostor = dataset_version_path(home, "coinbase", "ETH-USD", "1h", "a" * 64)
    impostor.parent.mkdir(parents=True)
    impostor.write_text("\n".join([HEADER, *J10_ROWS]) + "\n", encoding="utf-8")

    _unavailable(_compare(home), "no_covering_dataset")


# ---- research runs read through ``read_runs`` ---------------------------------------

J10_LONGER_ROWS = [*J10_ROWS, f"{J10_BARS[-1] + HOUR_MS},1954.20,1960.00,1950.00,1955.00,300"]


def _run_row(run_id: str, digest: str, *, state: str = "succeeded", coverage_venue: str = "coinbase") -> dict:
    """A stored research run's evidence row, as ``JobManager.run_evidence`` returns it."""
    return {
        "state": state,
        "run": {
            "run_id": run_id,
            "inputs": {
                "pack_sha256": receipt_pack_sha256(strip_editor(ETH_BREAKOUT)),
                "data_manifest_sha256": digest,
                "venue": "coinbase",
                "pair": "ETH-USD",
                "tf": "1h",
                "fee_bps": 120,
                "slippage_bps": 5,
                "slippage_mult": 1.0,
            },
        },
        "coverage": {"venue": coverage_venue, "pair": "ETH-USD", "tf": "1h", "data_manifest_sha256": digest},
    }


def _two_datasets(home: Path) -> str:
    """J10 in the store, and a longer J10 user CSV in the catalog; returns the CSV's digest."""
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    path = _catalog_dataset(home, J10_LONGER_ROWS, "longer")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_dataset_a_research_run_of_these_pack_bytes_used_is_preferred_and_its_newest_run_linked(home: Path) -> None:
    digest = _two_datasets(home)
    rows = [_run_row("run-older", digest), _run_row("run-newer", digest)]

    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", read_runs=lambda **_: rows)

    assert (body["dataset"]["dataset_id"], body["dataset"]["data_manifest_sha256"]) == ("longer", digest)
    assert body["dataset"]["source_kind"] == "user CSV — venue not verified"
    assert body["research_run"]["run_id"] == "run-newer" and body["research_run"]["same_dataset"] is True


def test_a_failed_research_run_is_not_linked_and_the_store_is_preferred_without_a_link(home: Path) -> None:
    digest = _two_datasets(home)
    rows = [_run_row("run-failed", digest, state="failed")]

    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", read_runs=lambda **_: rows)

    assert body["research_run"] is None
    assert body["dataset"]["dataset_id"] is None
    assert body["dataset"]["source_kind"] == "content-addressed cache coinbase/ETH-USD/1h"


def test_a_user_csv_whose_coverage_names_another_market_is_not_this_markets_dataset(home: Path) -> None:
    _eth_engine_run(home)
    path = _catalog_dataset(home, J10_ROWS, "other")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rows = [_run_row("run-elsewhere", digest, coverage_venue="kraken")]

    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", read_runs=lambda **_: rows)

    _unavailable(body, "no_covering_dataset")


# ---- the pack the replay runs ---------------------------------------------------------


def _rewrite_pack(home: Path, raw: bytes) -> None:
    """Replace the armed pack file's bytes and re-record their sha256, as a fresh arm of them would."""
    config = kb_config.load_config(home)
    Path(config.armed[0].pack_path).write_bytes(raw)
    config.armed[0].pack_sha256 = hashlib.sha256(raw).hexdigest()
    kb_config.save_config(home, config)


@pytest.mark.parametrize(
    ("raw", "code", "refusal"),
    [
        pytest.param(b"{not json", "pack_unreadable", None, id="not json"),
        pytest.param(b"[1, 2]", "pack_unreadable", None, id="not an object"),
        pytest.param(
            json.dumps({**ETH_BREAKOUT, "timeframe": "15m"}).encode(),
            "replay_refused",
            "unsupported_timeframe",
            id="timeframe",
        ),
        pytest.param(
            json.dumps({**ETH_BREAKOUT, "risk": {"max_account_pct": 0}}).encode(),
            "replay_refused",
            "invalid_pack",
            id="lint",
        ),
        pytest.param(
            json.dumps({**ETH_BREAKOUT, "markets": [{"venue": "kraken", "pair": "SUIUSD"}]}).encode(),
            "replay_refused",
            "pack_has_no_market",
            id="market",
        ),
    ],
)
def test_a_pack_the_backtest_cannot_run_is_a_typed_reason(home: Path, raw: bytes, code: str, refusal) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    _rewrite_pack(home, raw)

    body = _compare(home)

    _unavailable(body, code)
    assert body["unavailable"]["refusal_code"] == refusal


def test_a_missing_pack_file_is_a_typed_reason(home: Path) -> None:
    armed = _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    Path(armed.pack_path).unlink()

    _unavailable(_compare(home), "pack_unreadable")


# ---- 3: declared model differences --------------------------------------------------


def test_the_declared_model_differences_name_both_models_and_cite_the_code() -> None:
    ids = [d["id"] for d in MODEL_DIFFERENCES]
    assert ids == [
        "fill_timing",
        "price_rounding",
        "sizing",
        "stop_raise",
        "stop_on_forming_bar",
        "entry_on_stop_bar",
        "exit_or_stop",
        "missed_bars",
        "entry_gates",
        "indicator_history",
    ]
    for difference in MODEL_DIFFERENCES:
        assert set(difference) == {"id", "paper", "backtest", "paper_source", "backtest_source"}
        assert difference["paper"] and difference["backtest"]
        assert difference["paper_source"].startswith("src/krellbot/")
        assert difference["backtest_source"].startswith("src/krellbot/")
        root = Path(__file__).resolve().parent.parent
        for source in (difference["paper_source"], difference["backtest_source"]):
            assert (root / source.split(" ")[0]).is_file(), source


# ---- 6: the route -----------------------------------------------------------------------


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


def test_the_route_serves_the_comparison_behind_the_session_gate(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    path = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD"

    assert _get(app, path, session=None) == (403, {"detail": "session required"})
    assert _get(app, path, session="invented") == (403, {"detail": "session required"})
    assert _get(app, path, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})

    status, body = _get(app, path, session=session)
    assert status == 200
    # The route reads the stored research runs through the job manager.
    direct = project_replay_compare(
        home, venue="coinbase", pair="ETH-USD", read_runs=app.state.krellbot.jobs.run_evidence
    )
    assert body == json.loads(json.dumps(direct))
    assert body["status"] == "compared" and body["counts"]["match"] == 23


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("pair=ETH-USD", "invalid_venue"),
        ("venue=nowhere&pair=ETH-USD", "invalid_venue"),
        ("venue=..%2Fcoinbase&pair=ETH-USD", "invalid_venue"),
        ("venue=Coinbase&pair=ETH-USD", "invalid_venue"),
        ("venue=coinbase", "invalid_pair"),
        ("venue=coinbase&pair=", "invalid_pair"),
        ("venue=coinbase&pair=eth-usd", "invalid_pair"),
        ("venue=coinbase&pair=ETH%2FUSD", "invalid_pair"),
        ("venue=coinbase&pair=..%2F..%2Fconfig", "invalid_pair"),
    ],
)
def test_bad_input_is_a_400_in_the_house_shape(home: Path, query: str, code: str) -> None:
    app = _build_app(home)

    status, body = _get(app, f"/api/v1/paper/replay-compare?{query}", session=_session(app))

    assert status == 400
    assert set(body) == {"schema_version", "code", "message"}
    assert body["code"] == code


def test_a_market_with_no_paper_arm_is_a_404(home: Path) -> None:
    _arm_eth(home)
    app = _build_app(home)

    status, body = _get(app, "/api/v1/paper/replay-compare?venue=kraken&pair=SUIUSD", session=_session(app))

    assert status == 404
    assert body == {"schema_version": "1", "code": "no_paper_arm", "message": "No paper run is armed on this market."}


def test_reading_the_comparison_writes_nothing(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    assert (home / "ops.sqlite").is_file()
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)

    for query in (
        "venue=coinbase&pair=ETH-USD",
        "venue=coinbase&pair=BTC-USD",
        "venue=binance&pair=BTCUSDT",
        "venue=nowhere&pair=ETH-USD",
    ):
        _get(app, f"/api/v1/paper/replay-compare?{query}", session=session)
    project_replay_compare(home, venue="coinbase", pair="ETH-USD")

    assert _tree(home) == before


def test_two_reads_of_the_same_state_are_identical(home: Path) -> None:
    _eth_engine_run(home, paused=(17,))
    _store_dataset(home, J10_ROWS)

    first = json.dumps(_compare(home), sort_keys=True)
    time.sleep(1.1)

    assert json.dumps(_compare(home), sort_keys=True) == first


def test_the_comparison_is_labelled_paper_evidence_and_backtest_never_live_or_performance(home: Path) -> None:
    _eth_engine_run(home, paused=(17,))
    _store_dataset(home, J10_ROWS)

    body = _compare(home)

    assert body["mode"] == "paper"
    assert body["basis"] == "paper evidence and backtest"
    assert "not live results" in body["label"] and "not market performance" in body["label"]
    text = json.dumps(body).lower()
    for banned in ("win rate", "hit rate", "p&l", "equity", "profit"):
        assert banned not in text, banned
    assert any("modeled_px" in note for note in body["notes"])
