"""A shared-capital research job runs saved revisions on one ledger and records every refusal (M30.8).

A ``research.portfolio`` job runs 1 to 8 saved revisions, each over its own
dataset, against one Decimal cash balance in declared order, through the
M30.7 engine. An entry the shared cash cannot fund is a typed
``insufficient_cash`` refusal in the stored result. The result, the
declared order and a run id over that order and the starting capital live
in ``<home>/research-portfolios/<job_id>.json``, outside ``research-jobs/``;
the JobV1 key set and a single run's stored ``{legacy_receipt, trace}``
stay as they are. ``GET /api/v1/jobs/{id}/portfolio`` serves it behind the
read gate. Packs that cannot share one ledger (another venue or quote
asset, one market twice however it is spelled, another timeframe, a venue
outside the research whitelist, bars that differ inside the window) are
refused with 400 before a job exists. One pack alone gets its single
research backtest's fills and return, through the job path.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance. Expected figures
are worked out by hand from literal prices (the M30.7 arithmetic: buy at
``open * (1 + slip)``, a fee of ``notional * fee_bps / 10000``, an entry
budget of ``max_account_pct`` of the free cash, quantity rounded down to 8
decimals), never by the code under test.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pytest

import krellbot.backtest.receipt as receipt_module
from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import (
    MAX_QUEUED_JOBS,
    JobManager,
    canonical_receipt_bytes,
    compute_portfolio_run_id,
)
from krellbot.application import research_portfolio
from krellbot.application.research_portfolio import (
    MAX_PORTFOLIO_PACKS,
    market_identity,
    portfolio_request_refusal,
    read_market,
    run_message,
)
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.engine import NumericRangeExceeded
from krellbot.backtest.portfolio import PortfolioBacktester
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _get_job, _submit_job
from tests.test_research_coverage_manifest import (
    DETERMINISM_CSV,
    DETERMINISM_PACK,
    PINNED_ENGINE_VERSION,
    _assert_pinned_receipts,
    _lf_bytes,
)

H = 3_600_000
# 2023-11-14T22:00:00Z: a whole hour, so every bar below opens on the hour.
T0 = 1_699_999_200_000
LOT = Decimal("0.00000001")
JOBV1_KEYS = {
    "schema_version",
    "id",
    "kind",
    "state",
    "created_at",
    "started_at",
    "finished_at",
    "progress",
    "result_ref",
    "error",
    "correlation_id",
}
JOB_FILE_KEYS = {"job", "result", "run", "coverage"}
ROUTE_KEYS = {"schema_version", "job_id", "state", "label", "portfolio"}
DOCUMENT_KEYS = {
    "schema_version",
    "job_id",
    "basis",
    "labels",
    "status",
    "code",
    "message",
    "run_id",
    "run_inputs",
    "starting_capital",
    "from_ms",
    "to_ms",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "venue",
    "quote",
    "timeframe",
    "declared_order",
    "series",
    "result",
    "refusal_count",
    "pack_counts",
    "equity_summary",
}
# The route adds the cap it cut each list at.
ROUTE_DOCUMENT_KEYS = DOCUMENT_KEYS | {"list_cap"}
ROUTE_LIST_CAP = 500
ORDER_KEYS = {
    "index",
    "revision_id",
    "dataset_id",
    "pack_id",
    "pack_version",
    "pack_sha256",
    "venue",
    "pair",
    "market",
    "timeframe",
    "data_manifest_sha256",
    "bar_count",
}
SECRET = "SECRET-exception-text"


# ---------------------------------------------------------------------------
# Synthetic inputs
# ---------------------------------------------------------------------------


def _pack(
    pack_id: str,
    pair: str,
    *,
    venue: str = "kraken",
    pct: int = 100,
    stop: int = 50,
    timeframe: str = "1h",
    markets: list[dict] | None = None,
) -> dict:
    """sma2 crossover: an entry when close rises above its 2-bar mean, an exit when it falls below."""
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": f"Synthetic shared-capital pack {pack_id}",
        "author": "krellbot tests",
        "origin": "Synthetic regression data for the shared-capital research job; not market data.",
        "timeframe": timeframe,
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": pct, "stop": {"type": "pct", "pct": stop}},
        "markets": markets if markets is not None else [{"venue": venue, "pair": pair}],
    }


def _csv(home: Path, name: str, bars, *, start: int = T0, step: int = H) -> Path:
    """(open, high, low, close) per bar, ``step`` apart from ``start``; one value is all four."""
    lines = ["ts_ms,open,high,low,close,volume"]
    for i, bar in enumerate(bars):
        o, h, low, c = bar if len(bar) == 4 else bar * 4
        lines.append(f"{start + i * step},{o},{h},{low},{c},1")
    path = home / "inputs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _revision(home: Path, pack: dict) -> str:
    return StrategyDraftService(home=home).create(pack)["revision_id"]


# Both packs (max_account_pct 100) signal an entry at bar 2 and fill at bar
# 3's open: A at 100, B at 50. Fee 10 bps, no slippage. Capital 10010.0000015.
#
#   A first: 10010.0000015 / (100 * 1.001) = 100.0000000149... -> 100.00000001
#            spend 100.00000001 * 100 * 1.001 = 10010.000001001
#            cash left 0.000000499
#   B next:  budget 0.000000499; one lot costs 0.00000001 * 50 * 1.001
#            = 0.0000005005 > 0.000000499 -> insufficient_cash
#
# Declared the other way round, B buys 200.00000002 for the same spend and
# leaves the same 0.000000499, below A's lot of 0.00000001 * 100 * 1.001.
CAPITAL = "10010.0000015"
BARS_A = [("100",), ("100",), ("100", "110", "100", "110"), ("100", "112", "100", "112"), ("112",), ("112",)]
BARS_B = [("50",), ("50",), ("50", "55", "50", "55"), ("50", "56", "50", "56"), ("56",), ("56",)]
LEFTOVER = Decimal("0.000000499")
A_QTY = Decimal("100.00000001")
B_QTY = Decimal("200.00000002")
A_LOT_COST = LOT * Decimal(100) * Decimal("1.001")
B_LOT_COST = LOT * Decimal(50) * Decimal("1.001")
LAST_BAR = T0 + 5 * H


def test_the_unfunded_entry_arithmetic_matches_its_literals() -> None:
    capital = Decimal(CAPITAL)
    assert ((capital / Decimal("100.1")) // LOT) * LOT == A_QTY
    assert ((capital / Decimal("50.05")) // LOT) * LOT == B_QTY
    spend = A_QTY * 100 * Decimal("1.001")
    assert spend == B_QTY * 50 * Decimal("1.001") == Decimal("10010.000001001")
    assert capital - spend == LEFTOVER
    assert B_LOT_COST == Decimal("0.0000005005") > LEFTOVER
    assert A_LOT_COST == Decimal("0.000001001") > LEFTOVER


def _two_packs(home: Path) -> dict[str, dict]:
    return {
        "A": {
            "revision_id": _revision(home, _pack("pack-a", "AAAUSD")),
            "dataset_csv": str(_csv(home, "a.csv", BARS_A)),
        },
        "B": {
            "revision_id": _revision(home, _pack("pack-b", "BBBUSD")),
            "dataset_csv": str(_csv(home, "b.csv", BARS_B)),
        },
    }


def _portfolio(packs: list[dict], **overrides) -> dict:
    payload: dict = {
        "kind": "research.portfolio",
        "correlation_id": "portfolio",
        "packs": packs,
        "starting_capital": CAPITAL,
        "from_ms": T0,
        "to_ms": LAST_BAR,
        "fee_bps": 10,
        "slippage_bps": 0,
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def _headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={session}"),
    ]


def _get(app, path: str, csrf: str, session: str) -> tuple[int, dict | None]:
    status, _hdrs, body, _cookies = asgi_call(app, method="GET", path=path, headers=_headers(csrf, session))
    return status, (json.loads(body) if body else None)


def _wait(app, csrf: str, session: str, job_id: str, states: set[str], timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    snap: dict | None = None
    while time.monotonic() < deadline:
        _status, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in states:
            return snap
        time.sleep(0.005)
    raise AssertionError(f"job {job_id} never reached {states}: {snap}")


def _wait_terminal(app, csrf: str, session: str, job_id: str) -> dict:
    return _wait(app, csrf, session, job_id, {"succeeded", "failed", "cancelled", "interrupted"})


def _run(app, csrf: str, session: str, payload: dict, *, expect: str = "succeeded") -> str:
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == expect, final
    return job["id"]


def _body(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/portfolio", csrf, session)
    assert status == 200, body
    assert set(body) == ROUTE_KEYS
    assert set(body["portfolio"]) == ROUTE_DOCUMENT_KEYS
    return body


def _side_car(home: Path, job_id: str) -> dict:
    return json.loads((home / "research-portfolios" / f"{job_id}.json").read_text(encoding="utf-8"))


def _served(document: dict) -> dict:
    """The side-car as the route serves it: the per-bar curve stays on disk, each list is cut at 500."""

    served = {**document, "list_cap": ROUTE_LIST_CAP}
    result = document.get("result")
    if not isinstance(result, dict):
        return served
    cut = {key: value for key, value in result.items() if key != "equity_curve"}
    cut["packs"] = [
        {**pack, **{key: pack[key][:ROUTE_LIST_CAP] for key in ("attempts", "fills", "refusals")}}
        for pack in result["packs"]
    ]
    return {**served, "result": cut}


# Exponent spelling (``7E-8``, ``0E-17``): research's side-cars never write it, nor does a portfolio.
_EXPONENT = re.compile(r'"-?[0-9.]+E[+-]?[0-9]+"')


def _job_file(home: Path, job_id: str) -> dict:
    return json.loads((home / "research-jobs" / f"{job_id}.json").read_text(encoding="utf-8"))


def _list_jobs(app, csrf: str, session: str) -> list[dict]:
    status, body = _get(app, "/api/v1/jobs", csrf, session)
    assert status == 200, body
    return body["jobs"]


def _session(home: Path, **kwargs):
    app = _build_app(home, **kwargs)
    csrf, session = _bootstrap_session(app)
    return app, csrf, session


# ---------------------------------------------------------------------------
# 1. An unfunded entry is a typed refusal in the stored result
# ---------------------------------------------------------------------------


def test_an_unfunded_second_pack_is_a_typed_refusal_in_the_stored_result(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    job_id = _run(app, csrf, session, _portfolio([packs["A"], packs["B"]]))

    body = _body(app, csrf, session, job_id)
    assert body["job_id"] == job_id and body["state"] == "succeeded"
    document = body["portfolio"]
    # The route serves the side-car as written, outside research-jobs/, without the per-bar curve.
    stored = _side_car(home, job_id)
    assert document == _served(stored)
    assert "equity_curve" not in document["result"]
    assert [point["bar"] for point in stored["result"]["equity_curve"]] == [0, 1, 2, 3, 4, 5]
    assert document["series"] is None
    assert document["status"] == "scored" and document["code"] is None and document["message"] is None
    assert document["basis"] == "backtest" and document["labels"] == ["simulated"]
    assert document["refusal_count"] == 1

    result = document["result"]
    assert result["kind"] == "portfolio_backtest"
    assert [entry["pack_id"] for entry in result["declared_order"]] == ["pack-a", "pack-b"]
    first, second = result["packs"]
    [buy] = first["fills"]
    assert (buy["side"], Decimal(buy["qty"]), Decimal(buy["price"]), buy["ts_ms"]) == ("buy", A_QTY, 100, T0 + 3 * H)
    assert second["fills"] == []
    assert second["attempts"] == [
        {"bar": 3, "ts_ms": T0 + 3 * H, "intent": "entry", "outcome": "insufficient_cash"},
    ]
    [refusal] = second["refusals"]
    assert {key: refusal[key] for key in ("code", "pack_index", "pack_id", "pair", "bar", "ts_ms")} == {
        "code": "insufficient_cash",
        "pack_index": 1,
        "pack_id": "pack-b",
        "pair": "BBBUSD",
        "bar": 3,
        "ts_ms": T0 + 3 * H,
    }
    # Exact decimal text on the wire; the values are the hand-worked ones.
    assert Decimal(refusal["fill_price"]) == 50
    assert Decimal(refusal["available_cash"]) == LEFTOVER == Decimal(refusal["wanted_notional"])
    assert Decimal(refusal["cost_minimum"]) == B_LOT_COST
    # Exact plain decimal text for 0.000000499: never a float, never exponent form.
    assert (refusal["available_cash"], refusal["cost_minimum"]) == ("0.000000499", "0.0000005005")
    assert _EXPONENT.search(json.dumps(stored)) is None

    # Return against total starting capital: A's 100.00000001 at the last close, plus the cash left.
    final = LEFTOVER + A_QTY * 112
    assert Decimal(result["final_equity"]) == final
    assert Decimal(result["total_return_pct"]) == (final / Decimal(CAPITAL) - 1) * 100
    assert result["starting_capital"] == CAPITAL
    assert document["equity_summary"]["low"] == {"bar": 0, "ts_ms": T0, "equity": CAPITAL}
    assert Decimal(document["equity_summary"]["high"]["equity"]) == LEFTOVER + A_QTY * 112

    order = document["declared_order"]
    assert all(set(entry) == ORDER_KEYS for entry in order)
    assert [(entry["index"], entry["pack_id"], entry["venue"], entry["pair"], entry["market"]) for entry in order] == [
        (0, "pack-a", "kraken", "AAAUSD", "AAA/USD"),
        (1, "pack-b", "kraken", "BBBUSD", "BBB/USD"),
    ]
    assert [entry["revision_id"] for entry in order] == [packs["A"]["revision_id"], packs["B"]["revision_id"]]
    assert all(entry["bar_count"] == 6 and entry["dataset_id"] is None for entry in order)
    # A dataset path never leaves the machine through this route.
    assert str(home) not in json.dumps(body)


# ---------------------------------------------------------------------------
# 2. Declared order decides which entry is funded
# ---------------------------------------------------------------------------


def test_declared_order_decides_which_pack_is_funded(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    forward = _body(app, csrf, session, _run(app, csrf, session, _portfolio([packs["A"], packs["B"]])))["portfolio"]
    swapped = _body(app, csrf, session, _run(app, csrf, session, _portfolio([packs["B"], packs["A"]])))["portfolio"]

    assert [entry["pack_id"] for entry in swapped["declared_order"]] == ["pack-b", "pack-a"]
    b_first, a_second = swapped["result"]["packs"]
    [buy] = b_first["fills"]
    assert Decimal(buy["qty"]) == B_QTY and b_first["refusals"] == []
    [refusal] = a_second["refusals"]
    assert (refusal["pack_id"], refusal["pack_index"], refusal["bar"]) == ("pack-a", 1, 3)
    assert Decimal(refusal["fill_price"]) == 100
    assert Decimal(refusal["available_cash"]) == LEFTOVER
    assert Decimal(refusal["cost_minimum"]) == A_LOT_COST
    assert a_second["fills"] == []
    # The other order funded the other pack: the results swap, and so does the run id.
    assert [pack["refusals"] != [] for pack in forward["result"]["packs"]] == [False, True]
    # Each order holds the position of the pack it funded, and only that one.
    assert [Decimal(pack["final_qty"]) for pack in forward["result"]["packs"]] == [A_QTY, 0]
    assert [Decimal(pack["final_qty"]) for pack in swapped["result"]["packs"]] == [B_QTY, 0]
    assert forward["run_id"] != swapped["run_id"]


# ---------------------------------------------------------------------------
# 3. One pack alone is its single research backtest, through the job path
# ---------------------------------------------------------------------------


def _equivalence_inputs(home: Path) -> tuple[str, Path]:
    """The sma-cross fixture with a 3% stop, saved as a revision, over the 24-bar synthetic fixture."""

    pack = json.loads(_lf_bytes(DETERMINISM_PACK).decode("utf-8"))
    pack["risk"]["stop"]["pct"] = 3
    csv_path = home / "inputs" / "fixture.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.write_bytes(_lf_bytes(DETERMINISM_CSV))
    return _revision(home, pack), csv_path


@pytest.mark.parametrize("slippage_mult", [None, 1, 1.5])
def test_one_pack_alone_matches_its_single_research_backtest_through_the_job_path(home: Path, slippage_mult) -> None:
    revision_id, csv_path = _equivalence_inputs(home)
    stamps = [int(line.split(",")[0]) for line in csv_path.read_text(encoding="utf-8").splitlines()[1:]]
    costs: dict = {"fee_bps": 10, "slippage_bps": 20}
    if slippage_mult is not None:
        costs["slippage_mult"] = slippage_mult
    app, csrf, session = _session(home)
    single_id = _run(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "correlation_id": "single",
            "revision_id": revision_id,
            "dataset_csv": str(csv_path),
            "from_ms": stamps[0],
            "to_ms": stamps[-1],
            **costs,
        },
    )
    portfolio_id = _run(
        app,
        csrf,
        session,
        _portfolio(
            [{"revision_id": revision_id, "dataset_csv": str(csv_path)}],
            starting_capital="10000",
            from_ms=stamps[0],
            to_ms=stamps[-1],
            **costs,
        ),
    )
    receipt = _get(app, f"/api/v1/jobs/{single_id}/result", csrf, session)[1]["legacy_receipt"]
    single_fills = _get(app, f"/api/v1/jobs/{single_id}/fills", csrf, session)[1]["fills"]
    single_costs = _get(app, f"/api/v1/jobs/{single_id}/costs", csrf, session)[1]
    document = _body(app, csrf, session, portfolio_id)["portfolio"]
    result = document["result"]
    [alone] = result["packs"]

    # The same pack bytes (editor keys stripped) and the same dataset bytes.
    assert alone["pack_sha256"] == receipt["pack_sha256"] == document["declared_order"][0]["pack_sha256"]
    assert document["declared_order"][0]["data_manifest_sha256"] == receipt["data_manifest_sha256"]
    assert (document["fee_bps"], document["slippage_bps"]) == (receipt["fee_bps"], receipt["slippage_bps"])
    assert result["slippage_mult"] == str(Decimal(str(receipt["slippage_mult"])))

    # Every fill, priced to the same text, on the same bar.
    flat = [
        (int(ts), leg["side"], leg["price"], leg["qty"], leg["fee"], leg["is_stop"])
        for ts, legs in sorted(single_fills.items(), key=lambda item: int(item[0]))
        for leg in legs
    ]
    assert [(f["ts_ms"], f["side"], f["price"], f["qty"], f["fee"], f["is_stop"]) for f in alone["fills"]] == flat
    # Entries, signal exits and stops all occur, so the comparison covers each.
    assert {attempt["intent"] for attempt in alone["attempts"]} == {"entry", "exit", "stop"}
    assert alone["refusals"] == []
    assert alone["trade_count"] == receipt["metrics"]["trade_count"]
    assert single_costs["fill_count"] == len(alone["fills"])
    assert Decimal(single_costs["total_fees"]) == sum(Decimal(f["fee"]) for f in alone["fills"])
    # Return against total starting capital is the single run's exact net return.
    assert result["total_return_pct"] == single_costs["net_return_pct"]
    assert result["bar_count"] == len(stamps)


# ---------------------------------------------------------------------------
# 4. Packs that cannot share one ledger are refused before a job exists
# ---------------------------------------------------------------------------


def _assert_refused_before_any_job(app, csrf: str, session: str, home: Path, payload: dict, code: str) -> dict:
    status, body = _submit_job(app, csrf, session, payload)
    assert status == 400, body
    assert set(body) == {"schema_version", "code", "message"}
    assert body["schema_version"] == "1" and body["code"] == code, body
    assert _list_jobs(app, csrf, session) == []
    assert not (home / "research-portfolios").exists()
    assert not (home / "research-jobs").exists() or list((home / "research-jobs").iterdir()) == []
    assert str(home) not in body["message"]
    return body


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (("kraken", "BTC-USD"), ("kraken", "XXBTZUSD")),
        (("kraken", "XBTUSD"), ("kraken", "BTCUSD")),
        (("kraken", "XBT-USD"), ("kraken", "XXBTZUSD")),
        (("kraken", "SUIUSD"), ("kraken", "SUI-USD")),
        (("kraken", "XETHZUSD"), ("kraken", "ETH-USD")),
        (("coinbase", "BTC-USD"), ("coinbase", "BTCUSD")),
        # Kraken's own asset codes written beside a dash are the same assets.
        (("kraken", "ETH-ZUSD"), ("kraken", "ETH-USD")),
        (("kraken", "XXBT-USD"), ("kraken", "BTC-USD")),
        (("kraken", "XETH-ZUSD"), ("kraken", "ETHUSD")),
        (("kraken", "BTC-ZEUR"), ("kraken", "XBTEUR")),
        (("kraken", "AI16ZUSD"), ("kraken", "AI16Z-USD")),
        (("kraken", "DYDXXBT"), ("kraken", "DYDX-XBT")),
    ],
)
def test_one_market_spelled_two_ways_is_refused(home: Path, first, second) -> None:
    a = _revision(home, _pack("pack-a", first[1], venue=first[0]))
    b = _revision(home, _pack("pack-b", second[1], venue=second[0]))
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app,
        csrf,
        session,
        home,
        _portfolio([{"revision_id": a, "dataset_csv": data}, {"revision_id": b, "dataset_csv": data}]),
        "duplicate_pair",
    )
    assert body["message"].startswith("Pack 2 trades the same market as pack 1")


@pytest.mark.parametrize(
    ("second", "code", "words"),
    [
        (("coinbase", "ETH-USD"), "mixed_venues", "Pack 2 runs on coinbase and pack 1 on kraken."),
        (("kraken", "ETHEUR"), "mixed_quotes", "Pack 2 is quoted in EUR and pack 1 in USD."),
        (("kraken", "ETH-USDT"), "mixed_quotes", "Pack 2 is quoted in USDT and pack 1 in USD."),
        (("kraken", "ETHXBT"), "mixed_quotes", "Pack 2 is quoted in BTC and pack 1 in USD."),
    ],
)
def test_packs_on_another_venue_or_quote_asset_are_refused(home: Path, second, code: str, words: str) -> None:
    a = _revision(home, _pack("pack-a", "SUIUSD"))
    b = _revision(home, _pack("pack-b", second[1], venue=second[0]))
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app,
        csrf,
        session,
        home,
        _portfolio([{"revision_id": a, "dataset_csv": data}, {"revision_id": b, "dataset_csv": data}]),
        code,
    )
    assert body["message"].startswith(words)


def test_packs_on_another_timeframe_are_refused(home: Path) -> None:
    a = _revision(home, _pack("pack-a", "AAAUSD"))
    b = _revision(home, _pack("pack-b", "BBBUSD", timeframe="4h"))
    app, csrf, session = _session(home)
    packs = [
        {"revision_id": a, "dataset_csv": str(_csv(home, "a.csv", BARS_A))},
        {"revision_id": b, "dataset_csv": str(_csv(home, "b.csv", BARS_B, step=4 * H))},
    ]
    body = _assert_refused_before_any_job(app, csrf, session, home, _portfolio(packs), "mixed_timeframes")
    assert body["message"].startswith("Pack 2 runs on 4h bars and pack 1 on 1h.")


def test_more_packs_than_the_cap_are_refused_with_the_arithmetic(home: Path) -> None:
    app, csrf, session = _session(home)
    entry = {"revision_id": "a" * 64, "dataset_csv": "never-read.csv"}
    body = _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([entry] * (MAX_PORTFOLIO_PACKS + 1)), "portfolio_too_large"
    )
    assert body["message"] == "This portfolio lists 9 packs; at most 8 can share one ledger. Remove 1."


@pytest.mark.parametrize(
    ("capital", "code"),
    [
        ("1000000000.01", "starting_capital_out_of_range"),
        ("0", "starting_capital_out_of_range"),
        ("0.000", "starting_capital_out_of_range"),
        ("1E4", "invalid_portfolio"),
        # Leading zeros name the same capital as another text: refused, so the run id has one spelling.
        ("010000", "invalid_portfolio"),
        ("00.5", "invalid_portfolio"),
        ("-5", "invalid_portfolio"),
        ("NaN", "invalid_portfolio"),
        ("10,000", "invalid_portfolio"),
        ("1" * 41, "invalid_portfolio"),
        (10000, "invalid_portfolio"),
        (None, "invalid_portfolio"),
    ],
)
def test_starting_capital_outside_its_range_or_not_decimal_text_is_refused(home: Path, capital, code: str) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    payload = _portfolio([packs["A"], packs["B"]], starting_capital=capital)
    body = _assert_refused_before_any_job(app, csrf, session, home, payload, code)
    if code == "starting_capital_out_of_range":
        assert body["message"] == (
            f"Starting capital must be more than 0 and at most 1000000000; this request asks for {capital}."
        )


def test_a_venue_outside_the_research_whitelist_is_refused(home: Path) -> None:
    on_binance = _revision(home, _pack("pack-a", "BTCUSDT", venue="binance"))
    on_kraken = _revision(home, _pack("pack-b", "SUIUSD"))
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    # A pack whose only market is outside the whitelist.
    body = _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([{"revision_id": on_binance, "dataset_csv": data}]), "unknown_venue"
    )
    assert body["message"] == "Pack 1: its market's venue is not a research venue; use kraken or coinbase."
    # A request that names a venue outside it.
    body = _assert_refused_before_any_job(
        app,
        csrf,
        session,
        home,
        _portfolio([{"revision_id": on_kraken, "dataset_csv": data, "venue": "binance"}]),
        "unknown_venue",
    )
    assert body["message"] == "Pack 1 venue must be kraken or coinbase."


@pytest.mark.parametrize(
    ("b_bars", "b_start", "words", "series"),
    [
        # B starts one bar later: its first bar in the window is A's second.
        (
            BARS_B,
            T0 + H,
            "Bar 1 of pack 2 inside the window opens at another time than bar 1 of pack 1.",
            {"pack": 2, "bar": 1, "ts_ms": T0 + H, "expected_ts_ms": T0, "bars": 5, "expected_bars": 6},
        ),
        # B stops one bar early: fewer bars in the window.
        (
            BARS_B[:5],
            T0,
            "Pack 2 has 5 bars inside the window and pack 1 has 6.",
            {"pack": 2, "bar": 6, "ts_ms": None, "expected_ts_ms": LAST_BAR, "bars": 5, "expected_bars": 6},
        ),
    ],
)
def test_series_whose_bars_differ_inside_the_window_are_refused_never_trimmed(
    home: Path, b_bars, b_start: int, words: str, series: dict
) -> None:
    a = _revision(home, _pack("pack-a", "AAAUSD"))
    b = _revision(home, _pack("pack-b", "BBBUSD"))
    packs = [
        {"revision_id": a, "dataset_csv": str(_csv(home, "a.csv", BARS_A))},
        {"revision_id": b, "dataset_csv": str(_csv(home, "b.csv", b_bars, start=b_start))},
    ]
    app, csrf, session = _session(home)
    # The research-job refusal shape, exactly: the words name the bar numbers.
    body = _assert_refused_before_any_job(app, csrf, session, home, _portfolio(packs), "series_misaligned")
    assert body["message"].startswith(words)
    # The bars that differ go into a run's side-car, for the screen to show in local time.
    outcome = app.state.krellbot.jobs._run_portfolio({**_portfolio(packs), "id": "direct"}, None)
    assert outcome["code"] == "series_misaligned" and outcome["portfolio"]["series"] == series
    assert "never trims one pack's data" in body["message"]
    # Words carry bar numbers only, never a raw epoch time.
    assert str(T0) not in body["message"] and str(T0 + H) not in body["message"]
    # A window both series cover bar for bar runs.
    job_id = _run(app, csrf, session, _portfolio(packs, from_ms=T0 + H, to_ms=T0 + 4 * H))
    assert all(entry["bar_count"] == 4 for entry in _body(app, csrf, session, job_id)["portfolio"]["declared_order"])


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda p: p.pop("from_ms"), "invalid_portfolio"),
        (lambda p: p.update(from_ms=LAST_BAR + 1), "invalid_portfolio"),
        (lambda p: p.update(to_ms=2**53), "invalid_portfolio"),
        (lambda p: p.update(to_ms=True), "invalid_portfolio"),
        (lambda p: p.update(fee_bps=10_001), "invalid_portfolio"),
        (lambda p: p.update(slippage_bps=-1), "invalid_portfolio"),
        (lambda p: p.update(slippage_mult=float("nan")), "invalid_portfolio"),
        (lambda p: p.update(slippage_mult=True), "invalid_portfolio"),
        (lambda p: p.update(pack_path="packs/x.json"), "invalid_portfolio"),
        (lambda p: p.update(packs=[]), "invalid_portfolio"),
        (lambda p: p["packs"][0].update(revision_id="../../etc/passwd"), "invalid_portfolio"),
        # A saved revision's id, then a path: the whole id must be 64 hex characters.
        (lambda p: p["packs"][0].update(revision_id="a" * 64 + "/../passwd"), "invalid_portfolio"),
        (lambda p: p.update(slippage_mult=100.5), "invalid_portfolio"),
        (lambda p: p["packs"][0].update(dataset_id="ds-1"), "invalid_portfolio"),
        (lambda p: p["packs"][0].update(pair=""), "invalid_portfolio"),
        (lambda p: p["packs"][0].update(nodes=[]), "invalid_portfolio"),
        (lambda p: p["packs"][1].update(revision_id="f" * 64), "revision_not_found"),
    ],
)
def test_a_malformed_portfolio_request_is_refused_before_any_job(home: Path, mutate, code: str) -> None:
    packs = _two_packs(home)
    payload = _portfolio([dict(packs["A"]), dict(packs["B"])])
    mutate(payload)
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(app, csrf, session, home, payload, code)
    # Fixed words: never a value from the request.
    assert "passwd" not in body["message"] and "packs/x.json" not in body["message"]


def test_a_window_over_a_strategys_locked_holdout_is_refused(home: Path) -> None:
    packs = _two_packs(home)
    record_holdout_lock(
        home,
        HoldoutLockKey(strategy_id="pack-b", venue="kraken", pair="BBBUSD", tf="1h"),
        holdout_from_ms=T0 + 4 * H,
        holdout_to_ms=T0 + 5 * H,
        locked_at="2026-12-01T00:00:00Z",
        job_id="earlier",
        run_id=None,
    )
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([packs["A"], packs["B"]]), "holdout_overlap"
    )
    assert body["message"].startswith("Pack 2: ")
    # A window that stops before the locked bars runs.
    _run(app, csrf, session, _portfolio([packs["A"], packs["B"]], to_ms=T0 + 3 * H))


@pytest.mark.parametrize(
    "edit",
    [
        lambda pack: pack["risk"].update(max_account_pct=0),
        # Canvas state: research lints the raw pack, and the schema takes no editor key at the top level.
        lambda pack: pack.update(layout={"nodes": []}),
    ],
)
def test_a_pack_the_research_lint_refuses_is_refused_as_a_single_run_refuses_it(home: Path, edit) -> None:
    packs = _two_packs(home)
    bad = _pack("pack-c", "CCCUSD")
    edit(bad)
    payload = _portfolio([packs["A"], {"revision_id": _revision(home, bad), "dataset_csv": packs["B"]["dataset_csv"]}])
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(app, csrf, session, home, payload, "invalid_pack")
    assert body["message"] == "Pack 2: the pack did not pass validation."


@pytest.mark.parametrize(
    ("venue", "pair", "identity"),
    [
        ("kraken", "BTC/USD", ("BTC", "USD")),
        ("kraken", "XXBTZUSD", ("BTC", "USD")),
        ("kraken", "XBTUSD", ("BTC", "USD")),
        ("kraken", "BTCUSD", ("BTC", "USD")),
        ("kraken", "xbt-eur", ("BTC", "EUR")),
        ("kraken", "XETHXXBT", ("ETH", "BTC")),
        ("kraken", "XDG/USD", ("DOGE", "USD")),
        ("kraken", "SUIUSD", ("SUI", "USD")),
        ("kraken", "SOLUSDT", ("SOL", "USDT")),
        ("coinbase", "BTC-USD", ("BTC", "USD")),
        ("coinbase", "eth/usdc", ("ETH", "USDC")),
        ("coinbase", "SOLUSD", ("SOL", "USD")),
        ("kraken", "BTC", None),
        ("kraken", "", None),
        ("kraken", None, None),
        # A dash is where the quote starts: a stablecoin quote is never read as USD.
        ("kraken", "BTC-PYUSD", ("BTC", "PYUSD")),
        ("kraken", "BTC-TUSD", ("BTC", "TUSD")),
        ("kraken", "XRP-RLUSD", ("XRP", "RLUSD")),
        ("coinbase", "BTC-PYUSD", ("BTC", "PYUSD")),
        # Kraken's legacy asset codes beside a dash.
        ("kraken", "ETH-ZUSD", ("ETH", "USD")),
        ("kraken", "XXBT-USD", ("BTC", "USD")),
        ("kraken", "XETH-USD", ("ETH", "USD")),
        ("kraken", "BTC-ZEUR", ("BTC", "EUR")),
        ("kraken", "XXDG-ZUSD", ("DOGE", "USD")),
        # Bare symbols that read one way only.
        ("kraken", "DOTUSD", ("DOT", "USD")),
        ("kraken", "XTZUSD", ("XTZ", "USD")),
        ("kraken", "USDTZUSD", ("USDT", "USD")),
        ("kraken", "ETHZUSD", ("ETH", "USD")),
        ("kraken", "OPUSDT", ("OP", "USDT")),
        # A base that ends in Z or X before a fiat or crypto code is read plain: Kraken writes
        # a legacy quote code only after its legacy-era assets (XBTZUSD, ETHZUSD, USDTZUSD).
        ("kraken", "AI16ZUSD", ("AI16Z", "USD")),
        ("kraken", "AI16ZEUR", ("AI16Z", "EUR")),
        ("kraken", "DYDXXBT", ("DYDX", "BTC")),
        ("kraken", "DYDXETH", ("DYDX", "ETH")),
        ("kraken", "IMXXBT", ("IMX", "BTC")),
        ("kraken", "XBTZUSD", ("BTC", "USD")),
        ("kraken", "DOGEZUSD", ("DOGE", "USD")),
        # A legacy prefix doubled after another base reads two ways: refused, never guessed.
        ("kraken", "AI16ZZUSD", None),
        ("kraken", "DYDXXXBT", None),
        # Coinbase has no legacy codes: its letters are read as written.
        ("coinbase", "ETH-ZUSD", ("ETH", "ZUSD")),
        ("coinbase", "XETH-USD", ("XETH", "USD")),
        # Bare symbols that read two ways are refused, never guessed.
        ("kraken", "XRPRLUSD", None),
        ("kraken", "XBTPYUSD", None),
        ("kraken", "BTCTUSD", None),
        ("kraken", "SHIBUSD", None),
        ("coinbase", "BTCPYUSD", None),
    ],
)
def test_market_identity_resolves_a_venues_aliases(venue: str, pair, identity) -> None:
    assert market_identity(venue, pair) == identity


@pytest.mark.parametrize(
    ("venue", "pair", "code"),
    [
        ("kraken", "XRPRLUSD", "ambiguous_pair"),
        ("coinbase", "BTCPYUSD", "ambiguous_pair"),
        ("kraken", "BTC", "invalid_pair"),
        ("kraken", "BTC_USD", "invalid_pair"),
    ],
)
def test_a_pair_that_reads_two_ways_or_none_is_named_as_such(venue: str, pair: str, code: str) -> None:
    assert read_market(venue, pair) == code


# ---------------------------------------------------------------------------
# 5. Persistence: outside research-jobs/, pinned shapes unchanged, restart
# ---------------------------------------------------------------------------


def test_the_portfolio_lives_outside_research_jobs_and_the_job_record_keeps_its_shape(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    job_id = _run(app, csrf, session, _portfolio([packs["A"], packs["B"]]))

    # One job file, and no other *.json under research-jobs/.
    assert sorted(path.name for path in (home / "research-jobs").iterdir()) == [f"{job_id}.json"]
    assert sorted(path.name for path in (home / "research-portfolios").iterdir()) == [f"{job_id}.json"]
    stored = _job_file(home, job_id)
    assert set(stored) == JOB_FILE_KEYS
    assert set(stored["job"]) == JOBV1_KEYS
    # No single {legacy_receipt, trace} result: the portfolio is its side-car.
    assert stored["result"] is None and stored["coverage"] is None
    assert stored["job"]["kind"] == "research.portfolio"
    assert stored["job"]["result_ref"] == f"portfolio:portfolio:{job_id}"
    status, snap = _get_job(app, csrf, session, job_id)
    assert status == 200 and set(snap) == JOBV1_KEYS
    assert snap["progress"] == {"done": 4, "total": 4, "unit": "step"}
    status, body = _get(app, f"/api/v1/jobs/{job_id}/result", csrf, session)
    assert (status, body) == (404, {"code": "result_unavailable"})


def test_a_single_research_backtest_keeps_its_stored_body_and_pinned_receipts(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    _assert_pinned_receipts(home / "pins")
    revision_id, csv_path = _equivalence_inputs(home)
    app, csrf, session = _session(home)
    _run(
        app,
        csrf,
        session,
        _portfolio([{"revision_id": revision_id, "dataset_csv": str(csv_path)}], from_ms=0, to_ms=2**53 - 1),
    )
    job_id = _run(
        app,
        csrf,
        session,
        {"kind": "research.backtest", "revision_id": revision_id, "dataset_csv": str(csv_path), "fee_bps": 10},
    )
    stored = _job_file(home, job_id)
    assert set(stored) == JOB_FILE_KEYS and set(stored["result"]) == {"legacy_receipt", "trace"}
    assert _get(app, f"/api/v1/jobs/{job_id}/result", csrf, session)[1] == stored["result"]
    # A portfolio run beside it changes no single receipt.
    _assert_pinned_receipts(home / "pins-after")


def test_a_restart_restores_the_portfolio_job_and_its_result(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    job_id = _run(app, csrf, session, _portfolio([packs["A"], packs["B"]]))
    before = _body(app, csrf, session, job_id)

    restarted, csrf2, session2 = _session(home)
    status, snap = _get_job(restarted, csrf2, session2, job_id)
    assert status == 200 and snap["state"] == "succeeded" and set(snap) == JOBV1_KEYS
    assert _body(restarted, csrf2, session2, job_id) == before


def test_a_portfolio_a_restart_interrupts_keeps_no_result(home: Path, monkeypatch) -> None:
    packs = _two_packs(home)
    entered, release = threading.Event(), threading.Event()
    real = jobs_module.run_prepared

    def held(prepared):
        entered.set()
        assert release.wait(20)
        return real(prepared)

    monkeypatch.setattr(jobs_module, "run_prepared", held)
    app, csrf, session = _session(home)
    try:
        status, job = _submit_job(app, csrf, session, _portfolio([packs["A"], packs["B"]]))
        assert status == 200, job
        assert entered.wait(10)
        restarted, csrf2, session2 = _session(home)
        body = _body(restarted, csrf2, session2, job["id"])
        assert body["state"] == "interrupted"
        assert body["portfolio"]["status"] == "not_run" and body["portfolio"]["result"] is None
    finally:
        release.set()
        _wait_terminal(app, csrf, session, job["id"])


# ---------------------------------------------------------------------------
# 6. Cancel and progress (M29.4)
# ---------------------------------------------------------------------------


def test_a_cancel_during_the_run_keeps_no_result_and_progress_counts_each_step(home: Path, monkeypatch) -> None:
    packs = _two_packs(home)
    entered, release = threading.Event(), threading.Event()
    real = jobs_module.run_prepared

    def held(prepared):
        entered.set()
        assert release.wait(20)
        return real(prepared)

    monkeypatch.setattr(jobs_module, "run_prepared", held)
    app, csrf, session = _session(home)
    status, job = _submit_job(app, csrf, session, _portfolio([packs["A"], packs["B"]]))
    assert status == 200, job
    job_id = job["id"]
    try:
        assert entered.wait(10)
        # Both packs read and checked; the backtest is running, never cut short.
        assert _get_job(app, csrf, session, job_id)[1]["progress"] == {"done": 2, "total": 4, "unit": "step"}
        in_flight = _body(app, csrf, session, job_id)
        assert in_flight["state"] == "running" and in_flight["portfolio"]["status"] == "not_run"
        status, cancelling = _cancel_job(app, csrf, session, job_id)
        assert status == 200 and cancelling["state"] == "cancelling"
    finally:
        release.set()
    final = _wait_terminal(app, csrf, session, job_id)
    assert final["state"] == "cancelled" and final["error"] is None and final["result_ref"] is None
    body = _body(app, csrf, session, job_id)
    document = body["portfolio"]
    # The engine finished, but a cancelled portfolio stores no result.
    assert document["status"] == "cancelled" and document["result"] is None
    assert document == _served(_side_car(home, job_id))
    assert [entry["pack_id"] for entry in document["declared_order"]] == ["pack-a", "pack-b"]
    assert _job_file(home, job_id)["result"] is None


def test_a_scored_side_car_is_never_served_beside_a_state_that_is_not_succeeded(home: Path, monkeypatch) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    payload = _portfolio([packs["A"], packs["B"]])
    scored = _side_car(home, _run(app, csrf, session, payload))
    entered, release = threading.Event(), threading.Event()
    real = jobs_module.run_prepared

    def held(prepared):
        entered.set()
        assert release.wait(20)
        return real(prepared)

    monkeypatch.setattr(jobs_module, "run_prepared", held)
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200, job
    try:
        assert entered.wait(10)
        # A scored side-car read before the worker flips the job's state (the gap the worker's write leaves).
        path = home / "research-portfolios" / f"{job['id']}.json"
        path.write_text(json.dumps({**scored, "job_id": job["id"]}), encoding="utf-8")
        body = _body(app, csrf, session, job["id"])
        assert body["state"] == "running"
        assert body["portfolio"]["status"] == "not_run" and body["portfolio"]["result"] is None
        assert body["portfolio"]["equity_summary"] is None and body["portfolio"]["refusal_count"] is None
    finally:
        release.set()
    _wait_terminal(app, csrf, session, job["id"])


def test_a_portfolio_cancelled_while_queued_never_runs(home: Path, monkeypatch) -> None:
    packs = _two_packs(home)
    entered, release = threading.Event(), threading.Event()
    real = jobs_module.run_prepared
    runs: list[int] = []

    def held(prepared):
        runs.append(len(prepared.packs))
        entered.set()
        assert release.wait(20)
        return real(prepared)

    monkeypatch.setattr(jobs_module, "run_prepared", held)
    app, csrf, session = _session(home)
    first = _submit_job(app, csrf, session, _portfolio([packs["A"], packs["B"]]))[1]["id"]
    try:
        assert entered.wait(10)
        status, queued = _submit_job(app, csrf, session, _portfolio([packs["B"]]))
        assert status == 200 and queued["state"] == "queued"
        listed = _body(app, csrf, session, queued["id"])["portfolio"]
        assert listed["status"] == "not_run"
        assert [entry["revision_id"] for entry in listed["declared_order"]] == [packs["B"]["revision_id"]]
        status, cancelled = _cancel_job(app, csrf, session, queued["id"])
        assert status == 200 and cancelled["state"] == "cancelled"
    finally:
        release.set()
    _wait_terminal(app, csrf, session, first)
    assert runs == [2]
    body = _body(app, csrf, session, queued["id"])
    assert body["state"] == "cancelled" and body["portfolio"]["result"] is None


def test_the_queue_limit_holds_for_portfolios(home: Path, monkeypatch) -> None:
    packs = _two_packs(home)
    entered, release = threading.Event(), threading.Event()
    real = jobs_module.run_prepared

    def held(prepared):
        entered.set()
        assert release.wait(20)
        return real(prepared)

    monkeypatch.setattr(jobs_module, "run_prepared", held)
    app, csrf, session = _session(home)
    ids = [_submit_job(app, csrf, session, _portfolio([packs["A"]]))[1]["id"]]
    try:
        assert entered.wait(10)
        for _ in range(MAX_QUEUED_JOBS):
            ids.append(_submit_job(app, csrf, session, _portfolio([packs["A"]]))[1]["id"])
        status, body = _submit_job(app, csrf, session, _portfolio([packs["A"]]))
        assert status == 429 and body["code"] == "queue_full"
    finally:
        release.set()
    for job_id in ids:
        _wait_terminal(app, csrf, session, job_id)


def test_the_wall_time_limit_stops_a_portfolio_before_its_backtest(home: Path, monkeypatch) -> None:
    packs = _two_packs(home)
    ticks = iter([0.0, 10.0, jobs_module.SWEEP_WALL_TIME_LIMIT_S + 1.0])
    monkeypatch.setattr(jobs_module, "_sweep_clock", lambda: next(ticks, 10_000.0))
    calls: list[int] = []
    monkeypatch.setattr(jobs_module, "run_prepared", lambda prepared: calls.append(1))
    app, csrf, session = _session(home)
    job_id = _run(app, csrf, session, _portfolio([packs["A"], packs["B"]]), expect="failed")
    error = _get_job(app, csrf, session, job_id)[1]["error"]
    assert error == {
        "code": "portfolio_time_limit",
        "message": "The portfolio did not reach its backtest within 15 minutes, so it stopped. No result was kept.",
    }
    assert calls == []
    assert _body(app, csrf, session, job_id)["portfolio"]["status"] == "refused"


# ---------------------------------------------------------------------------
# 7. The route: gate, 404s, no exception text
# ---------------------------------------------------------------------------


def test_the_portfolio_route_is_gated_and_answers_404_in_the_house_shape(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    portfolio_id = _run(app, csrf, session, _portfolio([packs["A"]]))
    single_id = _run(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "pack_path": "",
            "revision_id": packs["A"]["revision_id"],
            "dataset_csv": packs["A"]["dataset_csv"],
            "fee_bps": 10,
        },
    )

    assert _get(app, "/api/v1/jobs/no-such-job/portfolio", csrf, session) == (
        404,
        {"code": "not_found", "message": "job not found"},
    )
    assert _get(app, f"/api/v1/jobs/{single_id}/portfolio", csrf, session) == (
        404,
        {"code": "not_a_portfolio", "message": "This job is not a portfolio."},
    )
    # A side-car that cannot be read is unavailable, never a guess.
    (home / "research-portfolios" / f"{portfolio_id}.json").write_text("{not json", encoding="utf-8")
    assert _get(app, f"/api/v1/jobs/{portfolio_id}/portfolio", csrf, session) == (
        404,
        {"code": "portfolio_unavailable", "message": "This portfolio has no record."},
    )
    # No session, no read.
    status, _hdrs, body, _cookies = asgi_call(
        app, method="GET", path=f"/api/v1/jobs/{portfolio_id}/portfolio", headers=[("Host", f"127.0.0.1:{TEST_PORT}")]
    )
    assert status == 403 and json.loads(body) == {"detail": "session required"}
    # A non-loopback origin is refused too.
    status, _hdrs, _body_bytes, _cookies = asgi_call(
        app,
        method="GET",
        path=f"/api/v1/jobs/{portfolio_id}/portfolio",
        headers=[("Origin", "http://evil.example"), *_headers(csrf, session)[2:], ("Host", f"127.0.0.1:{TEST_PORT}")],
    )
    assert status == 403


@pytest.mark.parametrize(
    ("raised", "code"),
    [
        (AssertionError(f"cash negative at t=3: -2E-13 {SECRET}"), "numeric_out_of_range"),
        # Any other assertion is one of the engine's own invariants, never a numeric refusal.
        (AssertionError(f"buy of quantity 0 at t=3 {SECRET}"), "engine_failed"),
        (AssertionError(), "engine_failed"),
        (NumericRangeExceeded(f"equity exceeded 1E+20 {SECRET}"), "numeric_out_of_range"),
        (InvalidOperation(SECRET), "numeric_out_of_range"),
        (ValueError(f"power_mean p must be non-zero {SECRET}"), "pack_evaluation_failed"),
        (RuntimeError(SECRET), "job_failed"),
    ],
)
def test_engine_errors_fail_the_job_with_a_fixed_code_and_no_exception_text(
    home: Path, monkeypatch, raised: Exception, code: str
) -> None:
    packs = _two_packs(home)

    def failing(self):
        raise raised

    monkeypatch.setattr(PortfolioBacktester, "run", failing)
    app, csrf, session = _session(home)
    job_id = _run(app, csrf, session, _portfolio([packs["A"], packs["B"]]), expect="failed")
    error = _get_job(app, csrf, session, job_id)[1]["error"]
    words = "job failed" if code == "job_failed" else run_message(code)
    assert error == {"code": code, "message": words}
    body = _body(app, csrf, session, job_id)
    document = body["portfolio"]
    assert (document["status"], document["code"], document["message"], document["result"]) == (
        "refused",
        code,
        words,
        None,
    )
    # The declared order stays on record: as the run resolved it, or as asked when the runner raised.
    if code == "job_failed":
        assert [entry["revision_id"] for entry in document["declared_order"]] == [
            packs["A"]["revision_id"],
            packs["B"]["revision_id"],
        ]
    else:
        assert [entry["pack_id"] for entry in document["declared_order"]] == ["pack-a", "pack-b"]
        assert document["run_id"] == compute_portfolio_run_id(document["run_inputs"])
    for text in (
        json.dumps(body),
        json.dumps(_get_job(app, csrf, session, job_id)[1]),
        (home / "research-jobs" / f"{job_id}.json").read_text(encoding="utf-8"),
        (home / "research-portfolios" / f"{job_id}.json").read_text(encoding="utf-8"),
    ):
        assert SECRET not in text and "cash negative" not in text and "power_mean" not in text


def test_a_refusal_at_run_time_names_the_pack_in_fixed_words(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    payload = _portfolio([packs["A"], packs["B"]])
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200
    _wait_terminal(app, csrf, session, job["id"])
    # The dataset changes after submit: the runner reads it again and refuses.
    Path(packs["B"]["dataset_csv"]).write_text("ts_ms,open,high,low,close,volume\n", encoding="utf-8")
    manager = JobManager(home=home)
    outcome = manager._run_portfolio({**payload, "id": "direct"}, None)
    assert outcome["ok"] is False and outcome["code"] == "empty_dataset"
    assert outcome["message"] == "Pack 2: no bars of its dataset fall inside the window."
    assert [entry["pack_id"] for entry in outcome["portfolio"]["declared_order"]] == ["pack-a", "pack-b"]
    assert str(home) not in json.dumps(outcome)


# ---------------------------------------------------------------------------
# 8. The run id covers the order and the capital
# ---------------------------------------------------------------------------


def test_the_run_id_covers_pack_order_starting_capital_and_costs(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)

    def run_id(payload: dict) -> dict:
        document = _body(app, csrf, session, _run(app, csrf, session, payload))["portfolio"]
        # sha256 over the canonical JSON of exactly the inputs the side-car names.
        assert document["run_id"] == hashlib.sha256(canonical_receipt_bytes(document["run_inputs"])).hexdigest()
        assert document["run_id"] == compute_portfolio_run_id(document["run_inputs"])
        return document

    forward = run_id(_portfolio([packs["A"], packs["B"]]))
    again = run_id(_portfolio([packs["A"], packs["B"]]))
    swapped = run_id(_portfolio([packs["B"], packs["A"]]))
    richer = run_id(_portfolio([packs["A"], packs["B"]], starting_capital="20000"))
    padded = run_id(_portfolio([packs["A"], packs["B"]], starting_capital=CAPITAL + "00"))
    dearer = run_id(_portfolio([packs["A"], packs["B"]], fee_bps=11))

    assert forward["run_id"] == again["run_id"]
    # Trailing zeros name the same capital, so the same run, echoed in one spelling.
    assert padded["run_id"] == forward["run_id"] and padded["run_inputs"] == forward["run_inputs"]
    assert padded["starting_capital"] == CAPITAL == padded["result"]["starting_capital"]
    assert len({forward["run_id"], swapped["run_id"], richer["run_id"], dearer["run_id"]}) == 4
    inputs = forward["run_inputs"]
    assert set(inputs) == {
        "kind",
        "engine_version",
        "packs",
        "starting_capital",
        "fee_bps",
        "slippage_bps",
        "slippage_mult",
        "from_ms",
        "to_ms",
    }
    assert inputs["starting_capital"] == CAPITAL
    assert [pack["pack_sha256"] for pack in inputs["packs"]] == [
        entry["pack_sha256"] for entry in forward["declared_order"]
    ]
    assert [pack["pack_sha256"] for pack in swapped["run_inputs"]["packs"]] == list(
        reversed([pack["pack_sha256"] for pack in inputs["packs"]])
    )
    assert {pack["data_manifest_sha256"] for pack in inputs["packs"]} == {
        hashlib.sha256(Path(packs[name]["dataset_csv"]).read_bytes()).hexdigest() for name in ("A", "B")
    }
    assert (inputs["fee_bps"], inputs["slippage_bps"], inputs["slippage_mult"]) == (10, 0, 1.0)
    assert (inputs["from_ms"], inputs["to_ms"]) == (T0, LAST_BAR)


# ---------------------------------------------------------------------------
# 9. Labels and evidence
# ---------------------------------------------------------------------------


def test_a_portfolio_is_a_development_run_and_never_pack_evidence(home: Path) -> None:
    from tests.test_pack_evidence_binding import PACK_ID, _evidence, _fixture_pack, _install_pack

    pack = _fixture_pack()
    _install_pack(home, pack)
    revision_id = _revision(home, pack)
    csv_path = home / "inputs" / "fixture.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.write_bytes(_lf_bytes(DETERMINISM_CSV))
    app, csrf, session = _session(home)
    job_id = _run(
        app,
        csrf,
        session,
        _portfolio(
            [{"revision_id": revision_id, "dataset_csv": str(csv_path)}],
            starting_capital="10000",
            from_ms=0,
            to_ms=2**53 - 1,
        ),
    )

    assert _get(app, f"/api/v1/jobs/{job_id}/label", csrf, session)[1]["label"] == "development"
    assert _body(app, csrf, session, job_id)["label"] == "development"
    manager = app.state.krellbot.jobs
    assert manager.run_evidence() == []
    record = _evidence(app, _headers(csrf, session))
    assert record["pack_id"] == PACK_ID and record["verification"] == "bound"
    assert record["results"]["historical"]["runs"] == []
    assert record["validation"]["status"] == "no_results"

    # Positive control: a single research run of the same bytes is evidence.
    _run(
        app,
        csrf,
        session,
        {"kind": "research.backtest", "revision_id": revision_id, "dataset_csv": str(csv_path), "fee_bps": 10},
    )
    assert len(manager.run_evidence()) == 1
    assert len(_evidence(app, _headers(csrf, session))["results"]["historical"]["runs"]) == 1


# ---------------------------------------------------------------------------
# 10. The request shape, without IO
# ---------------------------------------------------------------------------


def test_the_shape_check_reads_no_file_and_never_echoes_the_request(home: Path, monkeypatch) -> None:
    def no_io(*_args, **_kwargs):
        raise AssertionError("the shape check must not read a file")

    monkeypatch.setattr(Path, "read_bytes", no_io)
    monkeypatch.setattr(Path, "read_text", no_io)
    ok = _portfolio([{"revision_id": "a" * 64, "dataset_csv": "x.csv"}])
    assert portfolio_request_refusal(ok) is None
    # The cap is inclusive: eight packs share one ledger, nine do not.
    eight = _portfolio([{"revision_id": "a" * 64, "dataset_id": f"ds-{n}"} for n in range(MAX_PORTFOLIO_PACKS)])
    assert portfolio_request_refusal(eight) is None
    assert portfolio_request_refusal({**eight, "packs": [*eight["packs"], eight["packs"][0]]})["code"] == (
        "portfolio_too_large"
    )
    # The capital bounds are inclusive at the top and exclusive at zero.
    assert portfolio_request_refusal({**ok, "starting_capital": "1000000000"}) is None
    assert portfolio_request_refusal({**ok, "starting_capital": "0.00000001"}) is None
    # The multiplier cap is inclusive.
    assert portfolio_request_refusal({**ok, "slippage_mult": 100}) is None
    assert portfolio_request_refusal({**ok, "slippage_mult": 100.0}) is None
    assert portfolio_request_refusal({**ok, "slippage_mult": 101})["code"] == "invalid_portfolio"
    assert portfolio_request_refusal({**ok, "id": "job"})["code"] == "invalid_portfolio"
    refused = portfolio_request_refusal({**ok, "packs": [{"revision_id": "<script>", "dataset_csv": "x.csv"}]})
    assert refused == {"code": "invalid_portfolio", "message": "Pack 1 needs the revision_id of a saved revision."}
    assert research_portfolio.MAX_STARTING_CAPITAL == Decimal(1_000_000_000)


# ---------------------------------------------------------------------------
# 11. Stablecoin quotes, market choice, defaults and the window's edges
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "code", "words"),
    [
        (
            ("kraken", "BTC-PYUSD"),
            ("kraken", "ETH-USD"),
            "mixed_quotes",
            "Pack 2 is quoted in USD and pack 1 in PYUSD.",
        ),
        (("kraken", "BTC-TUSD"), ("kraken", "BTC-USD"), "mixed_quotes", "Pack 2 is quoted in USD and pack 1 in TUSD."),
        (
            ("kraken", "XRP-RLUSD"),
            ("kraken", "XRP-USD"),
            "mixed_quotes",
            "Pack 2 is quoted in USD and pack 1 in RLUSD.",
        ),
        (
            ("kraken", "XRPRLUSD"),
            ("kraken", "XRPUSD"),
            "ambiguous_pair",
            (
                "Pack 1: its pair XRPRLUSD has no dash and reads as XRPRL in USD, or XRP in RLUSD. "
                "Write it with a dash: XRPRL-USD or XRP-RLUSD."
            ),
        ),
        (
            ("coinbase", "BTCPYUSD"),
            ("coinbase", "ETH-USD"),
            "ambiguous_pair",
            (
                "Pack 1: its pair BTCPYUSD has no dash and reads as BTCPY in USD, or BTC in PYUSD. "
                "Write it with a dash: BTCPY-USD or BTC-PYUSD."
            ),
        ),
        # Controls: already refused before the fix.
        (("coinbase", "BTC-PYUSD"), ("coinbase", "ETH-USD"), "mixed_quotes", "Pack 2 is quoted in USD and pack 1"),
        (("kraken", "ETH-USDT"), ("kraken", "ETH-USD"), "mixed_quotes", "Pack 2 is quoted in USD and pack 1 in USDT."),
    ],
)
def test_a_usd_stablecoin_quote_never_shares_a_usd_ledger(home: Path, first, second, code: str, words: str) -> None:
    a = _revision(home, _pack("pack-a", first[1], venue=first[0]))
    b = _revision(home, _pack("pack-b", second[1], venue=second[0]))
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app,
        csrf,
        session,
        home,
        _portfolio([{"revision_id": a, "dataset_csv": data}, {"revision_id": b, "dataset_csv": data}]),
        code,
    )
    assert body["message"].startswith(words)


def test_a_gap_before_the_window_is_refused_as_a_single_run_refuses_it(home: Path) -> None:
    packs = _two_packs(home)
    # One bar ten hours before the window: more than 1% of the dataset's bars missing.
    gapped = _csv(home, "b-gapped.csv", [("50",)], start=T0 - 10 * H)
    gapped.write_text(
        gapped.read_text(encoding="utf-8") + "".join(Path(packs["B"]["dataset_csv"]).read_text().splitlines(True)[1:]),
        encoding="utf-8",
    )
    app, csrf, session = _session(home)
    payload = _portfolio([packs["A"], {**packs["B"], "dataset_csv": str(gapped)}])
    body = _assert_refused_before_any_job(app, csrf, session, home, payload, "gapped_data")
    assert body["message"] == "Pack 2: its dataset has gaps."
    # The single research run of the same pack on the same dataset refuses it too.
    single = _run(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "revision_id": packs["B"]["revision_id"],
            "dataset_csv": str(gapped),
            "from_ms": T0,
            "to_ms": LAST_BAR,
        },
        expect="failed",
    )
    assert _get_job(app, csrf, session, single)[1]["error"]["code"] == "gapped_data"


def test_a_price_cell_that_is_not_a_number_is_an_unreadable_dataset(home: Path) -> None:
    packs = _two_packs(home)
    broken = Path(packs["B"]["dataset_csv"])
    broken.write_text(broken.read_text(encoding="utf-8").replace(f"{T0 + 2 * H},50,", f"{T0 + 2 * H},abc,"))
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([packs["A"], packs["B"]]), "invalid_dataset"
    )
    assert body["message"] == "Pack 2: its dataset could not be found or read."


def test_bars_shifted_inside_the_window_are_refused_even_at_equal_length(home: Path) -> None:
    packs = _two_packs(home)
    shifted = Path(packs["B"]["dataset_csv"])
    # Bar 4 one millisecond late: the same six bars, one of them at another time.
    shifted.write_text(shifted.read_text(encoding="utf-8").replace(f"{T0 + 3 * H},", f"{T0 + 3 * H + 1},"))
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([packs["A"], packs["B"]]), "series_misaligned"
    )
    assert body["message"].startswith("Bar 4 of pack 2 inside the window opens at another time than bar 4 of pack 1.")
    outcome = app.state.krellbot.jobs._run_portfolio({**_portfolio([packs["A"], packs["B"]]), "id": "direct"}, None)
    assert outcome["portfolio"]["series"] == {
        "pack": 2,
        "bar": 4,
        "ts_ms": T0 + 3 * H + 1,
        "expected_ts_ms": T0 + 3 * H,
        "bars": 6,
        "expected_bars": 6,
    }


def test_a_misaligned_window_found_at_run_time_keeps_its_bars_in_the_side_car(home: Path) -> None:
    packs = _two_packs(home)
    app, _csrf, _session_cookie = _session(home)
    payload = _portfolio([packs["A"], packs["B"]])
    manager = app.state.krellbot.jobs
    assert manager.portfolio_submit_refusal(payload) is None
    # The dataset changes after the submit check: the runner reads it again.
    shifted = Path(packs["B"]["dataset_csv"])
    shifted.write_text(shifted.read_text(encoding="utf-8").replace(f"{T0 + 3 * H},", f"{T0 + 3 * H + 1},"))
    outcome = manager._run_portfolio({**payload, "id": "direct"}, None)
    assert outcome["ok"] is False and outcome["code"] == "series_misaligned"
    assert str(T0) not in outcome["message"]
    assert outcome["portfolio"]["series"]["ts_ms"] == T0 + 3 * H + 1


@pytest.mark.parametrize(
    ("chosen", "pair"),
    [
        ({"venue": "kraken", "pair": "CCCUSD"}, "CCCUSD"),
        ({"pair": "CCCUSD"}, "CCCUSD"),
        ({"venue": "kraken"}, "AAAUSD"),
    ],
)
def test_a_pack_with_several_markets_runs_the_one_the_request_picks(home: Path, chosen: dict, pair: str) -> None:
    two_markets = _pack(
        "pack-a", "AAAUSD", markets=[{"venue": "kraken", "pair": "AAAUSD"}, {"venue": "kraken", "pair": "CCCUSD"}]
    )
    revision = _revision(home, two_markets)
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    job_id = _run(app, csrf, session, _portfolio([{"revision_id": revision, "dataset_csv": data, **chosen}]))
    document = _body(app, csrf, session, job_id)["portfolio"]
    assert document["declared_order"][0]["pair"] == pair
    assert document["result"]["packs"][0]["pair"] == pair


@pytest.mark.parametrize(
    ("chosen", "code"),
    [({}, "pack_has_several_markets"), ({"venue": "kraken", "pair": "DDDUSD"}, "pack_has_no_market")],
)
def test_a_pack_with_several_markets_needs_one_it_has(home: Path, chosen: dict, code: str) -> None:
    two_markets = _pack(
        "pack-a", "AAAUSD", markets=[{"venue": "kraken", "pair": "AAAUSD"}, {"venue": "kraken", "pair": "CCCUSD"}]
    )
    revision = _revision(home, two_markets)
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([{"revision_id": revision, "dataset_csv": data, **chosen}]), code
    )


@pytest.mark.parametrize(("venue", "pair", "fee"), [("kraken", "AAAUSD", 40), ("coinbase", "AAA-USD", 120)])
def test_unset_costs_default_as_a_single_research_run_defaults_them(
    home: Path, venue: str, pair: str, fee: int
) -> None:
    revision = _revision(home, _pack("pack-a", pair, venue=venue))
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    payload = _portfolio([{"revision_id": revision, "dataset_csv": data}])
    for key in ("fee_bps", "slippage_bps"):
        payload.pop(key)
    document = _body(app, csrf, session, _run(app, csrf, session, payload))["portfolio"]
    single = _run(
        app,
        csrf,
        session,
        {"kind": "research.backtest", "revision_id": revision, "dataset_csv": data, "from_ms": T0, "to_ms": LAST_BAR},
    )
    receipt = _get(app, f"/api/v1/jobs/{single}/result", csrf, session)[1]["legacy_receipt"]
    assert (document["fee_bps"], document["slippage_bps"], document["slippage_mult"]) == (fee, 5, 1.0)
    assert (receipt["fee_bps"], receipt["slippage_bps"], receipt["slippage_mult"]) == (fee, 5, 1.0)
    assert document["run_inputs"]["fee_bps"] == fee and document["run_inputs"]["slippage_bps"] == 5
    assert document["result"]["slippage_mult"] == "1.0"


@pytest.mark.parametrize(
    ("locked_from", "locked_to"),
    [(T0, T0), (T0, T0 + H), (T0 + 2 * H, T0 + 2 * H), (LAST_BAR, LAST_BAR)],
)
def test_a_holdout_lock_anywhere_in_the_window_is_refused(home: Path, locked_from: int, locked_to: int) -> None:
    packs = _two_packs(home)
    record_holdout_lock(
        home,
        HoldoutLockKey(strategy_id="pack-a", venue="kraken", pair="AAAUSD", tf="1h"),
        holdout_from_ms=locked_from,
        holdout_to_ms=locked_to,
        locked_at="2026-12-01T00:00:00Z",
        job_id="earlier",
        run_id=None,
    )
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([packs["A"], packs["B"]]), "holdout_overlap"
    )
    assert body["message"].startswith("Pack 1: ")


def test_one_pack_alone_spells_every_figure_as_its_single_run_does(home: Path) -> None:
    """Values that the engine would write in exponent form read as plain decimals, as the single run's side-cars."""

    revision = _revision(home, _pack("pack-a", "AAAUSD", stop=3))
    # Sub-cent prices and a tiny capital: quantities and fees far below 1e-6.
    bars = [
        ("0.0001",),
        ("0.0001",),
        ("0.0001", "0.00011", "0.0001", "0.00011"),
        ("0.0001",),
        ("0.00009",),
        ("0.00009",),
    ]
    data = str(_csv(home, "tiny.csv", bars))
    costs = {"fee_bps": 10, "slippage_bps": 20}
    app, csrf, session = _session(home)
    single = _run(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "revision_id": revision,
            "dataset_csv": data,
            "starting_cash": "0.0000001",
            "from_ms": T0,
            "to_ms": LAST_BAR,
            **costs,
        },
    )
    portfolio = _run(
        app,
        csrf,
        session,
        _portfolio([{"revision_id": revision, "dataset_csv": data}], starting_capital="0.0000001", **costs),
    )
    fills = _get(app, f"/api/v1/jobs/{single}/fills", csrf, session)[1]["fills"]
    net = _get(app, f"/api/v1/jobs/{single}/costs", csrf, session)[1]["net_return_pct"]
    stored = _side_car(home, portfolio)
    [alone] = stored["result"]["packs"]
    flat = [
        (int(ts), leg["side"], leg["price"], leg["qty"], leg["fee"], leg["is_stop"])
        for ts, legs in sorted(fills.items(), key=lambda item: int(item[0]))
        for leg in legs
    ]
    assert flat, "the fixture must fill"
    assert [(f["ts_ms"], f["side"], f["price"], f["qty"], f["fee"], f["is_stop"]) for f in alone["fills"]] == flat
    assert stored["result"]["total_return_pct"] == net
    assert _EXPONENT.search(json.dumps(stored)) is None


# ---------------------------------------------------------------------------
# 12. Round two: ambiguous words, capital spelling, price cells, route caps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "words"),
    [
        (
            "AI16ZUSD",
            "AI16ZZUSD",
            (
                "Pack 2: its pair AI16ZZUSD has no dash and reads as AI16ZZ in USD, or AI16Z in ZUSD. "
                "Write it with a dash: AI16ZZ-USD or AI16Z-ZUSD."
            ),
        ),
        (
            "DYDXXBT",
            "DYDXXXBT",
            (
                "Pack 2: its pair DYDXXXBT has no dash and reads as DYDXX in XBT, or DYDX in XXBT. "
                "Write it with a dash: DYDXX-XBT or DYDX-XXBT."
            ),
        ),
        (
            "ETHUSD",
            "SHIBUSD",
            (
                "Pack 2: its pair SHIBUSD has no dash and reads as SHIB in USD, or SHI in BUSD. "
                "Write it with a dash: SHIB-USD or SHI-BUSD."
            ),
        ),
    ],
)
def test_a_symbol_that_reads_two_ways_is_named_with_its_dashed_spellings(
    home: Path, first: str, second: str, words: str
) -> None:
    a = _revision(home, _pack("pack-a", first))
    b = _revision(home, _pack("pack-b", second))
    data = str(_csv(home, "a.csv", BARS_A))
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app,
        csrf,
        session,
        home,
        _portfolio([{"revision_id": a, "dataset_csv": data}, {"revision_id": b, "dataset_csv": data}]),
        "ambiguous_pair",
    )
    assert body["message"] == words


@pytest.mark.parametrize(("capital", "canonical"), [("10000.0", "10000"), ("10000.00", "10000"), ("2500.50", "2500.5")])
def test_trailing_zeros_name_one_capital_and_one_run(home: Path, capital: str, canonical: str) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    plain = _body(app, csrf, session, _run(app, csrf, session, _portfolio([packs["A"]], starting_capital=canonical)))
    padded = _body(app, csrf, session, _run(app, csrf, session, _portfolio([packs["A"]], starting_capital=capital)))
    assert padded["portfolio"]["run_id"] == plain["portfolio"]["run_id"]
    assert padded["portfolio"]["run_inputs"]["starting_capital"] == canonical
    assert padded["portfolio"]["starting_capital"] == canonical
    # The engine ran with the canonical text: every figure, echo included, is the same text.
    assert padded["portfolio"]["result"] == plain["portfolio"]["result"]


@pytest.mark.parametrize("cell", ["NaN", "Infinity", "-5", "0", "0.0"])
def test_a_price_that_is_not_a_number_above_zero_is_refused_at_submit(home: Path, cell: str) -> None:
    packs = _two_packs(home)
    broken = Path(packs["B"]["dataset_csv"])
    broken.write_text(broken.read_text(encoding="utf-8").replace(f"{T0 + 4 * H},56,", f"{T0 + 4 * H},{cell},"))
    app, csrf, session = _session(home)
    body = _assert_refused_before_any_job(
        app, csrf, session, home, _portfolio([packs["A"], packs["B"]]), "invalid_dataset"
    )
    assert body["message"] == "Pack 2: its dataset has a price that is not a number above zero."


def test_each_pack_is_counted_in_full_beside_its_lists(home: Path) -> None:
    packs = _two_packs(home)
    app, csrf, session = _session(home)
    document = _body(app, csrf, session, _run(app, csrf, session, _portfolio([packs["A"], packs["B"]])))["portfolio"]
    assert document["list_cap"] == ROUTE_LIST_CAP
    # Pack A filled its one entry at bar 3; pack B's entry there was not funded.
    assert document["pack_counts"] == [
        {"index": 0, "attempts": 1, "entries_filled": 1, "entries_not_funded": 0, "exits": 0, "stops": 0, "fills": 1},
        {"index": 1, "attempts": 1, "entries_filled": 0, "entries_not_funded": 1, "exits": 0, "stops": 0, "fills": 0},
    ]


def test_the_route_cuts_each_list_at_its_cap_and_the_side_car_keeps_them_all(home: Path) -> None:
    from krellbot.application.research_portfolio import route_document

    attempt = {"bar": 0, "ts_ms": T0, "intent": "entry", "outcome": "insufficient_cash"}
    pack = {"index": 0, "attempts": [attempt] * 600, "fills": [{"bar": 0}] * 501, "refusals": [{"bar": 0}] * 499}
    document = {"result": {"packs": [pack], "equity_curve": [{"bar": 0}] * 3}, "pack_counts": [{"attempts": 600}]}
    served = route_document(document)
    [cut] = served["result"]["packs"]
    assert (len(cut["attempts"]), len(cut["fills"]), len(cut["refusals"])) == (500, 500, 499)
    assert "equity_curve" not in served["result"] and served["list_cap"] == 500
    assert served["pack_counts"] == [{"attempts": 600}]
    # The document it was given is untouched: the side-car keeps every entry and the curve.
    assert len(document["result"]["packs"][0]["attempts"]) == 600 and len(document["result"]["equity_curve"]) == 3
