"""The paper fills export: one documented row per fill, with the ledger's fee and pack.

``POST /api/v1/paper/fills/export`` (``project_paper_fills_export``) returns
every paper fill as rows of exact strings in the column order
``docs/export-schema.md`` documents, plus a starting cash row per paper
wallet. The browser writes the CSV file through the rehearsal export's
formula guard.

The contract pinned here:

  1. The columns, their order, their number types and every code equal the
     schema document, both ways.
  2. The rows match real ``PaperVenue`` fills: two runs on one venue, their
     stop fills, an outside fill and an older fill with no recorded fee.
  3. Each row's fee and pack are what the M30.1 P&L ledger used.
  4. The starting cash row follows the ledger's trusted-funder rule: the
     amount when it is known, else empty with the reason.
  5. Formats: exact Decimal text with no exponent or sign, ISO UTC with a
     ``Z``, a stable order; text reaches the browser's guard as stored.
  6. Nothing beyond the columns: no export-secret field, no balance, and a
     secret is refused exactly as the home export refuses it.
  7. The gate is the home export's: session, CSRF, origin and host.
  8. An empty home, an unreadable wallet, skipped records and unreadable
     order records are each said, never hidden.

Prices are fixture data. Nothing here is market performance.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime
import json
import re
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from krellbot import journal as kb_journal
from krellbot.application import paper as kb_paper
from krellbot.application.paper import (
    PAPER_FILLS_EXPORT_COLUMNS,
    PAPER_FILLS_EXPORT_NUMERIC_COLUMNS,
    PaperService,
    project_paper_fills_export,
    project_paper_pnl_ledger,
)
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_paper_pnl_reconciles_with_balance import (
    T_FILL,
    _arm_sui,
    _engine_run,
    _journal,
    _rewrite_wallet,
    _set_arm_times,
    _SuiDesk,
    _tick,
    _tree,
    _wallet_file,
    _with_garbage_order_records,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

DOC = Path(__file__).resolve().parents[1] / "docs" / "export-schema.md"
EXPORT = "/api/v1/paper/fills/export"
HOME_EXPORT = "/api/v1/home/export"
ETH, BTC = "j10-eth-breakout", "btc-breakout"
# A plain, non-negative decimal: what every number cell must be when it is not empty.
PLAIN_NUMBER = re.compile(r"(?:\d+(?:\.\d+)?)?")
BODY_KEYS = {
    "schema_version",
    "export_schema",
    "mode",
    "presentation",
    "disclaimer",
    "columns",
    "rows",
    "fills",
    "skipped_fills",
}


# ---- helpers ---------------------------------------------------------------------


def _doc_section(heading: str) -> str:
    """The text of the paper fills CSV section's ``### <heading>`` part of the schema document."""
    doc = DOC.read_text(encoding="utf-8")
    csv = doc.split("\n## Paper fills CSV\n", 1)[1].split("\n## ", 1)[0]
    return csv.split(f"\n### {heading}\n", 1)[1].split("\n### ", 1)[0]


def _doc_columns() -> list[tuple[int, str, str]]:
    """``(number, column, type)`` for every row of the document's Columns table."""
    rows = re.findall(r"^\| (\d+) \| `([a-z_]+)` \| (\w+) \|", _doc_section("Columns"), re.MULTILINE)
    return [(int(number), name, kind) for number, name, kind in rows]


def _doc_codes() -> set[tuple[str, str]]:
    """``(column, code)`` for every row of the document's Codes table."""
    return set(re.findall(r"^\| `([a-z_]+)` \| `([a-z_]+)` \| .+ \|$", _doc_section("Codes"), re.MULTILINE))


def _rows(body: dict) -> list[dict[str, str]]:
    assert body["columns"] == list(PAPER_FILLS_EXPORT_COLUMNS)
    for row in body["rows"]:
        assert len(row) == len(PAPER_FILLS_EXPORT_COLUMNS) and all(isinstance(cell, str) for cell in row)
    return [dict(zip(body["columns"], row, strict=True)) for row in body["rows"]]


def _of(body: dict, row_type: str) -> list[dict[str, str]]:
    return [row for row in _rows(body) if row["row_type"] == row_type]


def _assert_numbers_plain(body: dict) -> None:
    for row in _rows(body):
        for column in PAPER_FILLS_EXPORT_NUMERIC_COLUMNS:
            assert PLAIN_NUMBER.fullmatch(row[column]), (column, row[column])


def _iso(ts_ms: int) -> str:
    moment = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(milliseconds=ts_ms)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts_ms % 1000:03d}Z"


def _wallet(home: Path, venue: str = "coinbase") -> dict:
    return json.loads(_wallet_file(home, venue).read_text(encoding="utf-8"))


def _two_runs_an_outside_fill_and_an_older_fill(home: Path) -> dict:
    """The engine's two runs on one Coinbase wallet, then an outside buy and the oldest fill made older.

    Both fee asset cases are built here, whether or not the engine records one:
    every engine fill records ``fee_asset`` USD, as fills written since M30.2
    do, but the oldest, written before the wallet recorded fees or fee assets,
    and the outside buy, which records none. Returns the wallet as the engine
    wrote it, before the change.
    """
    wallet = _engine_run(home, btc_too=True)

    def change(state: dict) -> None:
        for fill in state["recent_fills"]:
            fill["fee_asset"] = "USD"
        # Written before the wallet recorded fees or fee assets.
        state["recent_fills"][0].pop("fee")
        state["recent_fills"][0].pop("fee_asset")
        newest = max(fill["ts_ms"] for fill in state["recent_fills"])
        state["recent_fills"].append(
            {
                "id": "manual-1",
                "coid": "manual-1",
                "pair": "ETH-USD",
                "side": "buy",
                "qty": "0.50000",
                "price": "1900.00",
                "fee": "0",
                "ts_ms": newest + 1000,
            }
        )
        state["balances"]["ETH"] = str(Decimal(state["balances"]["ETH"]) + Decimal("0.5"))
        state["balances"]["USD"] = str(Decimal(state["balances"]["USD"]) - Decimal(950))

    _rewrite_wallet(home, "coinbase", change)
    return wallet


def _session(app) -> tuple[str, str]:
    csrf = _bootstrap_and_get_csrf(app, "boot-test-token")
    return next(iter(app.state.krellbot.sessions)), csrf


def _post(
    app,
    path: str,
    *,
    session: str | None,
    csrf: str | None,
    origin: str | None = f"http://127.0.0.1:{TEST_PORT}",
    host: str = f"127.0.0.1:{TEST_PORT}",
    body: bytes = b"{}",
    method: str = "POST",
) -> tuple[int, dict[str, str], bytes]:
    headers = [("Host", host), ("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    if origin is not None:
        headers.append(("Origin", origin))
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    if csrf is not None:
        headers.append(("X-Krellbot-CSRF", csrf))
    status, flat, raw, _cookies = asgi_call(app, method=method, path=path, headers=headers, body=body)
    return status, {key.lower(): value for key, value in flat}, raw


# ---- 1: the document is the schema ----------------------------------------------


def test_the_columns_their_order_and_number_types_are_the_documented_ones(home: Path) -> None:
    documented = _doc_columns()

    assert [number for number, _name, _kind in documented] == list(range(1, len(documented) + 1))
    assert [name for _number, name, _kind in documented] == list(PAPER_FILLS_EXPORT_COLUMNS)
    assert {name for _number, name, kind in documented if kind == "number"} == PAPER_FILLS_EXPORT_NUMERIC_COLUMNS
    assert {kind for _number, _name, kind in documented} == {"text", "number"}
    # The spec's columns, each one there: nothing renamed away.
    for column in (
        "venue",
        "pair",
        "base_asset",
        "quote_asset",
        "side",
        "qty",
        "price",
        "fee",
        "fee_source",
        "fee_asset",
        "ts_ms",
        "time_utc",
        "fill_id",
        "order_coid",
        "pack_id",
        "mode",
    ):
        assert column in PAPER_FILLS_EXPORT_COLUMNS, column
    # And the route sends exactly those columns.
    _engine_run(home)
    assert project_paper_fills_export(home)["columns"] == [name for _n, name, _k in documented]


def test_every_code_the_export_writes_is_documented_and_every_documented_code_is_written(home: Path) -> None:
    written = {
        ("row_type", "starting_cash"),
        ("row_type", "notice"),
        ("row_type", "fill"),
        ("kind", "market"),
        ("kind", "stop"),
        ("fee_source", "recorded"),
        ("fee_source", "derived_taker_bps"),
        ("fee_asset_source", "recorded"),
        ("fee_asset_source", "derived_quote"),
        ("attribution", "run"),
        ("attribution", "not_linked"),
        ("attribution", "linked_to_two_runs"),
        ("attribution", "order_records_unreadable"),
        ("note", "fee_step_unknown"),
        ("note", "fee_unknown"),
        ("note", "funded_before_arm"),
        ("note", "funder_stopped"),
        ("note", "no_paper_arm"),
        ("note", "arm_details_missing"),
        ("note", "no_paper_wallet"),
        ("note", "wallet_unreadable"),
        ("note", "fill_records_skipped"),
    }

    assert _doc_codes() == written
    # The fee sources the module maps the ledger's onto are the documented ones.
    assert set(kb_paper._EXPORT_FEE_SOURCES.values()) == {code for column, code in written if column == "fee_source"}
    # The format rules the browser and the tests rely on are stated.
    text = _doc_section("File format")
    for rule in ("RFC 4180", "CRLF", "`=`, `+`, `-`, `@`", "never an exponent", "never a sign", "`Z`"):
        assert rule in text, rule
    assert "No tax figures" in DOC.read_text(encoding="utf-8")


# ---- 2: rows match real PaperVenue fills -------------------------------------------


def test_each_fill_row_is_the_wallets_fill_exactly_as_the_paper_venue_recorded_it(home: Path) -> None:
    engine = _two_runs_an_outside_fill_and_an_older_fill(home)
    stored = _wallet(home)["recent_fills"]

    body = project_paper_fills_export(home)

    assert set(body) == BODY_KEYS
    assert (body["mode"], body["presentation"], body["export_schema"]) == ("paper", "simulated", "1")
    assert "not live" in body["disclaimer"]
    fills = _of(body, "fill")
    assert body["fills"] == len(fills) == len(stored) == 11 and body["skipped_fills"] == 0
    by_id = {row["fill_id"]: row for row in fills}
    assert len(by_id) == len(fills)
    for index, item in enumerate(stored):
        row = by_id[item["id"]]
        base, quote = item["pair"].split("-")
        assert (row["venue"], row["pair"], row["base_asset"], row["quote_asset"]) == (
            "coinbase",
            item["pair"],
            base,
            quote,
        )
        assert (row["side"], row["kind"]) == (item["side"], item.get("kind", "market"))
        # The wallet's own strings, digit for digit.
        assert (row["qty"], row["price"]) == (item["qty"], item["price"])
        assert (row["ts_ms"], row["time_utc"]) == (str(item["ts_ms"]), _iso(item["ts_ms"]))
        assert row["order_coid"] == item.get("order_coid", "")
        # Recorded when the fill recorded it, else the quote, labelled derived.
        source = "recorded" if "fee_asset" in item else "derived_quote"
        assert (row["fee_asset"], row["fee_asset_source"], row["mode"]) == ("USD", source, "paper")
        if "fee" in item:
            assert (row["fee"], row["fee_source"], row["note"]) == (item["fee"], "recorded", "")
        else:
            # The older fill: the venue's 120 bps rounded down to the cent, which is what it charged.
            assert index == 0
            assert row["fee_source"] == "derived_taker_bps" and row["note"] == ""
            assert Decimal(row["fee"]) == Decimal(engine["recent_fills"][0]["fee"])
            assert Decimal(row["fee"]) == (Decimal(item["qty"]) * Decimal(item["price"]) * 120 / 10_000).quantize(
                Decimal("0.01"), rounding="ROUND_DOWN"
            )
        if item["id"] == "manual-1":
            assert (row["pack_id"], row["attribution"]) == ("", "not_linked")
        else:
            assert row["pack_id"] == (ETH if item["pair"] == "ETH-USD" else BTC)
            assert row["attribution"] == "run"
    assert sorted(row["fee_asset_source"] for row in fills) == ["derived_quote"] * 2 + ["recorded"] * 9
    # Both runs' stop fills, each with the stop that fired and its own run.
    stops = [row for row in fills if row["kind"] == "stop"]
    assert sorted(row["pack_id"] for row in stops) == [BTC, ETH]
    assert all(row["order_coid"] and row["side"] == "sell" for row in stops)
    # Ordered by time, then fill id.
    assert [(int(r["ts_ms"]), r["fill_id"]) for r in fills] == sorted((int(r["ts_ms"]), r["fill_id"]) for r in fills)
    _assert_numbers_plain(body)


def test_fills_at_the_same_millisecond_are_ordered_by_fill_id_and_seed_rows_by_venue(home: Path) -> None:
    _engine_run(home)

    def same_time(state: dict) -> None:
        fills = state["recent_fills"]
        for fill, fill_id in zip(fills, ("e", "c", "a", "d", "b"), strict=True):
            fill["id"] = fill_id
            fill["ts_ms"] = 5_000
        fills.append({**fills[0], "id": "z", "ts_ms": 4_999})

    _rewrite_wallet(home, "coinbase", same_time)
    # A second wallet on a venue that sorts first.
    kraken = _wallet(home)
    kraken["recent_fills"] = [{**kraken["recent_fills"][0], "pair": "SUIUSD", "id": "a", "ts_ms": 5_000}]
    _wallet_file(home, "kraken").write_text(json.dumps(kraken), encoding="utf-8")

    rows = _rows(project_paper_fills_export(home))

    assert [(r["row_type"], r["venue"]) for r in rows[:2]] == [
        ("starting_cash", "coinbase"),
        ("starting_cash", "kraken"),
    ]
    assert [(r["ts_ms"], r["fill_id"], r["venue"]) for r in rows[2:]] == [
        ("4999", "z", "coinbase"),
        ("5000", "a", "coinbase"),
        ("5000", "a", "kraken"),
        ("5000", "b", "coinbase"),
        ("5000", "c", "coinbase"),
        ("5000", "d", "coinbase"),
        ("5000", "e", "coinbase"),
    ]


# ---- 3: the export and the ledger agree ----------------------------------------------


def test_each_rows_fee_and_pack_are_exactly_what_the_pnl_ledger_used(home: Path, monkeypatch) -> None:
    _two_runs_an_outside_fill_and_an_older_fill(home)
    used: dict[str, tuple[str, Decimal | None, str]] = {}
    real_take = kb_paper._PnlRun.take

    def take(run, fill) -> None:
        used[fill.fill_id] = (run.pack_id, fill.fee, fill.fee_source)
        real_take(run, fill)

    monkeypatch.setattr(kb_paper._PnlRun, "take", take)
    ledger = project_paper_pnl_ledger(home, venue="coinbase")
    monkeypatch.undo()

    body = project_paper_fills_export(home)

    assert ledger is not None and ledger["status"] == "matches"
    fills = _of(body, "fill")
    for row in fills:
        if row["fill_id"] in used:
            pack_id, fee, source = used[row["fill_id"]]
            assert (row["pack_id"], row["attribution"]) == (pack_id, "run")
            assert fee is not None and Decimal(row["fee"]) == fee
            assert row["fee_source"] == {"recorded": "recorded", "derived": "derived_taker_bps"}[source]
        else:
            assert (row["pack_id"], row["attribution"]) == ("", "not_linked")
    assert sum(1 for row in fills if row["pack_id"] == "") == ledger["wallet"]["unlinked_fills"] == 1
    # Per run, the rows add up to the ledger's own totals.
    for run in ledger["runs"]:
        own = [row for row in fills if row["pack_id"] == run["pack_id"]]
        buys, sells = [r for r in own if r["side"] == "buy"], [r for r in own if r["side"] == "sell"]
        assert (len(own), len(buys), len(sells)) == (run["fills"], run["buys"], run["sells"])
        assert sum(1 for r in own if r["kind"] == "stop") == run["stop_fills"]
        assert sum(Decimal(r["qty"]) for r in buys) == Decimal(run["bought_qty"])
        assert sum(Decimal(r["qty"]) for r in sells) == Decimal(run["sold_qty"])
        assert sum(Decimal(r["fee"]) for r in buys) == Decimal(run["fees_on_buys"])
        assert sum(Decimal(r["fee"]) for r in sells) == Decimal(run["fees_on_sells"])
    # The starting cash row is the ledger's.
    (seed,) = _of(body, "starting_cash")
    assert Decimal(seed["amount"]) == Decimal(ledger["wallet"]["starting_cash"])
    assert (seed["pack_id"], seed["pair"]) == (
        ledger["wallet"]["funded_by"]["pack_id"],
        ledger["wallet"]["funded_by"]["pair"],
    )
    assert seed["quote_asset"] == ledger["wallet"]["starting_cash_quote"]


def test_a_fee_derived_without_a_price_step_is_the_ledgers_unrounded_fee_to_the_last_digit(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(33), Decimal("1.5"), pair="SUIUSD")
    # Longer than Decimal's default 28 digits: the ledger works at 60, and so must the export.
    qty, price = "123456.789012345678901234567", "2.00105"

    def unknown_pair(state: dict) -> None:
        (fill,) = state["recent_fills"]
        # An older fill: no fee or fee asset recorded.
        fill.pop("fee")
        fill.pop("fee_asset", None)
        fill.update({"pair": "ABCUSD", "qty": qty, "price": price})
        state["balances"].pop("SUI")

    _rewrite_wallet(home, "kraken", unknown_pair)
    ledger = project_paper_pnl_ledger(home, venue="kraken")

    (row,) = _of(project_paper_fills_export(home), "fill")

    with localcontext() as ctx:
        ctx.prec = 80
        exact = Decimal(qty) * Decimal(price) * Decimal(40) / Decimal(10_000)
    assert row["fee"] == format(exact, "f") == "988.1728306126172830612617211814"
    # At Decimal's default 28 digits it would end ...7212: a different fee from the ledger's.
    with localcontext() as ctx:
        ctx.prec = 28
        assert row["fee"] != format(Decimal(qty) * Decimal(price) * Decimal(40) / Decimal(10_000), "f")
    assert (row["fee_source"], row["note"]) == ("derived_taker_bps", "fee_step_unknown")
    assert (row["pack_id"], row["attribution"]) == ("", "not_linked")
    assert ledger is not None
    usd = next(r for r in ledger["wallet"]["rows"] if r["asset"] == "USD")
    with localcontext() as ctx:
        ctx.prec = 80
        assert Decimal(usd["unlinked_cash_flow"]) == -(Decimal(qty) * Decimal(price)) - Decimal(row["fee"])


# ---- 4: the starting cash row ----------------------------------------------------


def test_the_starting_cash_row_names_the_run_that_funded_the_wallet_and_its_cash(home: Path) -> None:
    _engine_run(home, btc_too=True)

    (seed,) = _of(project_paper_fills_export(home), "starting_cash")

    assert seed == {
        **dict.fromkeys(PAPER_FILLS_EXPORT_COLUMNS, ""),
        "row_type": "starting_cash",
        "venue": "coinbase",
        "pair": "ETH-USD",
        "quote_asset": "USD",
        "pack_id": ETH,
        "mode": "paper",
        "amount": "1000",
    }


def test_starting_cash_that_isnt_known_is_an_empty_amount_with_the_reason_never_a_guess(home: Path) -> None:
    _engine_run(home, btc_too=True)
    _set_arm_times(home, {ETH: -1, BTC: 0})
    stopped = PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD", correlation_id="stop")
    assert stopped.ok, stopped.message
    ledger = project_paper_pnl_ledger(home, venue="coinbase")

    body = project_paper_fills_export(home)

    (seed,) = _of(body, "starting_cash")
    assert ledger is not None and ledger["wallet"]["starting_cash"] is None
    # BTC is first now, but its 500 never funded the wallet: not 500, not 1000, but unknown and why.
    assert (seed["amount"], seed["note"], seed["pack_id"], seed["pair"]) == ("", "funder_stopped", "", "")
    assert seed["note"] == ledger["wallet"]["starting_cash_reason"]
    # The stopped run's fills keep its pack.
    assert {row["pack_id"] for row in _of(body, "fill")} == {ETH, BTC}


def test_a_wallet_with_no_paper_run_armed_says_so_on_its_starting_cash_row(home: Path) -> None:
    _engine_run(home)
    assert PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD", correlation_id="stop").ok

    (seed,) = _of(project_paper_fills_export(home), "starting_cash")

    assert (seed["venue"], seed["quote_asset"], seed["amount"], seed["note"]) == ("coinbase", "USD", "", "no_paper_arm")


# ---- 5: formats and the formula guard's input ------------------------------------------


def test_numbers_are_exact_plain_decimals_never_floats_exponents_or_signs(home: Path) -> None:
    _engine_run(home)

    def odd_numbers(state: dict) -> None:
        first, second, third = state["recent_fills"][:3]
        first.update({"qty": "1E-8", "price": "2.50000000", "fee": "-0"})
        second.update({"qty": "1E+2", "price": "0.123456789012345678901234567890"})
        # A JSON number the wallet holds as a number, not a string.
        third["fee"] = 0.1

    _rewrite_wallet(home, "coinbase", odd_numbers)
    stored = _wallet(home)["recent_fills"]

    body = project_paper_fills_export(home)

    by_id = {row["fill_id"]: row for row in _of(body, "fill")}
    first, second, third = (by_id[item["id"]] for item in stored[:3])
    assert (first["qty"], first["price"], first["fee"]) == ("0.00000001", "2.50000000", "0")
    assert (second["qty"], second["price"]) == ("100", "0.123456789012345678901234567890")
    assert third["fee"] == "0.1"
    _assert_numbers_plain(body)


def test_times_are_iso_utc_with_a_z_and_a_time_no_date_can_hold_is_left_empty(home: Path) -> None:
    _engine_run(home)

    def stamps(state: dict) -> None:
        for fill, ts_ms in zip(state["recent_fills"][:3], (0, 1_772_409_600_123, 10**18), strict=True):
            fill["ts_ms"] = ts_ms

    _rewrite_wallet(home, "coinbase", stamps)

    fills = _of(project_paper_fills_export(home), "fill")

    assert [(r["ts_ms"], r["time_utc"]) for r in fills if r["ts_ms"] in ("0", "1772409600123", str(10**18))] == [
        ("0", "1970-01-01T00:00:00.000Z"),
        ("1772409600123", "2026-03-02T00:00:00.123Z"),
        (str(10**18), ""),
    ]


def test_text_cells_reach_the_browsers_formula_guard_exactly_as_stored(home: Path) -> None:
    """The browser guards text (the rehearsal export's guard); the server never pre-mangles it."""
    _engine_run(home)
    hostile = ['=HYPERLINK("x")', "+1+1", "-2-2", "@SUM(A1)", 'a,b"c\r\nd']

    def inject(state: dict) -> None:
        for fill, coid in zip(state["recent_fills"], hostile, strict=True):
            fill["id"] = coid
            fill["fee_asset"] = coid

    _rewrite_wallet(home, "coinbase", inject)

    fills = _of(project_paper_fills_export(home), "fill")

    assert sorted(row["fill_id"] for row in fills) == sorted(hostile)
    assert all(row["fee_asset"] == row["fill_id"] and row["fee_asset_source"] == "recorded" for row in fills)
    # Not the quote, so their fees can't be counted: unknown, never a guess.
    assert all((row["fee"], row["fee_source"], row["note"]) == ("", "", "fee_unknown") for row in fills)
    # Number cells never start with a formula character, so the guard never touches them.
    for row in fills:
        for column in PAPER_FILLS_EXPORT_NUMERIC_COLUMNS:
            assert not row[column].startswith(("=", "+", "-", "@", "\t", "\r")), (column, row[column])


def test_a_recorded_fee_asset_is_used_as_recorded_and_a_fee_in_another_asset_is_unknown(
    home: Path, monkeypatch
) -> None:
    _engine_run(home)

    def assets(state: dict) -> None:
        fills = state["recent_fills"]
        for fill in fills:
            fill.pop("fee_asset", None)  # an older wallet: no fee asset recorded
        fills[1]["fee_asset"] = "USD"  # recorded, the quote: its fee counts
        fills[2]["fee_asset"] = "USDC"  # recorded in another asset: its fee can't be counted in USD
        fills[3]["fee_asset"] = "   "  # only spaces: not the quote either
        fills[4]["fee_asset"] = ""  # empty: read as none recorded, as the ledger reads it (M30.2)

    _rewrite_wallet(home, "coinbase", assets)
    stored = _wallet(home)["recent_fills"]
    took: dict[str, Decimal | None] = {}
    real_take = kb_paper._PnlRun.take

    def take(run, fill) -> None:
        took[fill.fill_id] = fill.fee
        real_take(run, fill)

    monkeypatch.setattr(kb_paper._PnlRun, "take", take)
    project_paper_pnl_ledger(home, venue="coinbase")
    monkeypatch.undo()

    by_id = {row["fill_id"]: row for row in _of(project_paper_fills_export(home), "fill")}

    def cells(index: int) -> tuple[str, ...]:
        row = by_id[stored[index]["id"]]
        return (row["fee_asset"], row["fee_asset_source"], row["fee"], row["fee_source"], row["note"])

    for index in (0, 4):
        assert cells(index) == ("USD", "derived_quote", stored[index]["fee"], "recorded", "")
    assert cells(1) == ("USD", "recorded", stored[1]["fee"], "recorded", "")
    assert cells(2) == ("USDC", "recorded", "", "", "fee_unknown")
    assert cells(3) == ("   ", "recorded", "", "", "fee_unknown")
    # The ledger counted the quote fees the export shows; once it reads fee assets (M30.2), it agrees on the rest.
    for index in (0, 1, 4):
        assert took[stored[index]["id"]] == Decimal(stored[index]["fee"])
    if "fee_asset" in {field.name for field in dataclasses.fields(kb_paper._PnlFill)}:
        assert took[stored[2]["id"]] is None and took[stored[3]["id"]] is None


def test_a_fills_quote_asset_is_its_own_pairs_never_the_wallets_seed_quote(home: Path) -> None:
    _engine_run(home)

    def tether_pair(state: dict) -> None:
        newest = max(fill["ts_ms"] for fill in state["recent_fills"])
        state["recent_fills"].append(
            {
                "id": "outside-btc-usdt",
                "coid": "outside-btc-usdt",
                "pair": "BTC-USDT",
                "side": "buy",
                "qty": "0.01000",
                "price": "60000.00",
                "fee": "0",
                "ts_ms": newest + 1000,
            }
        )

    _rewrite_wallet(home, "coinbase", tether_pair)

    body = project_paper_fills_export(home)

    (seed,) = _of(body, "starting_cash")
    (row,) = [r for r in _of(body, "fill") if r["fill_id"] == "outside-btc-usdt"]
    # The Coinbase wallet was funded in USD; this fill's pair is quoted in USDT, and so is its fee.
    assert seed["quote_asset"] == "USD"
    assert (row["base_asset"], row["quote_asset"], row["fee_asset"], row["fee_asset_source"]) == (
        "BTC",
        "USDT",
        "USDT",
        "derived_quote",
    )


def test_an_exit_on_any_venue_links_to_its_run_through_that_venues_own_order_records(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    desk.close_at("2.5000")
    desk.venue.place_exit("X1", Decimal(100), pair="SUIUSD")
    # The tick journals the entry; the exit links only through the Kraken exit intent it committed to the Outbox.
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))
    store = OperationalStore(home / "ops.sqlite")
    intent = json.dumps({"kind": "exit", "pack_id": "hand-sui", "pair": "SUIUSD"}, sort_keys=True)
    with contextlib.closing(store.connect()):
        assert Outbox(store).dispatch("X1", intent, lambda _coid, _body: None, mode="paper", venue="kraken") == "sent"
    ledger = project_paper_pnl_ledger(home, venue="kraken")

    fills = _of(project_paper_fills_export(home), "fill")

    assert [(r["fill_id"], r["side"], r["pack_id"], r["attribution"]) for r in fills] == [
        ("E1", "buy", "hand-sui", "run"),
        ("X1", "sell", "hand-sui", "run"),
    ]
    assert ledger is not None and ledger["wallet"]["unlinked_fills"] == 0


def test_kraken_btc_shows_the_base_asset_paper_runs_shows(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(33), Decimal("1.5"), pair="SUIUSD")
    _rewrite_wallet(home, "kraken", lambda state: state["recent_fills"][0].update({"pair": "XXBTZUSD"}))

    (row,) = _of(project_paper_fills_export(home), "fill")

    assert (row["pair"], row["base_asset"], row["quote_asset"], row["fee_asset"]) == ("XXBTZUSD", "BTC", "USD", "USD")


# ---- 6: nothing beyond the columns ---------------------------------------------


def test_no_export_secret_field_and_no_balance_ever_reaches_the_export(home: Path) -> None:
    _engine_run(home)
    planted = {"key": "PLANTED-KEY-1", "secret": "PLANTED-SECRET-2", "license": "PLANTED-LICENSE-3"}

    def plant(state: dict) -> None:
        for fill in state["recent_fills"]:
            fill.update(planted)
            fill["balance"] = "777777.777"
            fill["detail"] = {"secret": "PLANTED-NESTED-4"}
        state["balances"]["DOGE"] = "424242.4242"

    _rewrite_wallet(home, "coinbase", plant)
    wallet = _wallet(home)

    body = project_paper_fills_export(home)

    # The fields the journal and web exports drop (journal._EXPORT_SECRET_FIELDS) are never a column.
    assert set(kb_journal._EXPORT_SECRET_FIELDS) == {"key", "secret", "license", "balance", "cash_for_cap"}
    assert not set(body["columns"]) & set(kb_journal._EXPORT_SECRET_FIELDS)
    text = json.dumps(body)
    for leak in [*planted.values(), "PLANTED-NESTED-4", "777777.777", "424242.4242"]:
        assert leak not in text, leak
    # The wallet's cash is never a cell either (a coin balance can equal an open buy's own quantity).
    cells = {cell for row in body["rows"] for cell in row}
    assert wallet["balances"]["USD"] not in cells


@pytest.mark.parametrize(
    "secret",
    ["kb_live_" + "A1b2C3d4E5f6G7h8I9j0K1", "-----BEGIN RSA PRIVATE KEY-----"],
    ids=["license-token", "private-key"],
)
def test_a_secret_in_a_fill_is_refused_exactly_as_the_home_export_refuses_it(home: Path, secret: str) -> None:
    _engine_run(home)
    _rewrite_wallet(home, "coinbase", lambda state: state["recent_fills"][0].update({"id": secret}))
    app = _build_app(home)
    session, csrf = _session(app)

    status, headers, raw = _post(app, EXPORT, session=session, csrf=csrf)
    home_status, _home_headers, home_raw = _post(app, HOME_EXPORT, session=session, csrf=csrf)

    assert (status, home_status) == (400, 400)
    body = json.loads(raw)
    assert body == {
        "schema_version": "1",
        "ok": False,
        "code": "secret_detected",
        "message": "paper fills export refused",
    }
    assert json.loads(home_raw)["code"] == "secret_detected"
    assert headers["cache-control"] == "no-store"
    assert secret.encode() not in raw


TOKEN = "kb_live_" + "Q1w2E3r4T5y6U7i8O9p0A1"


def _plant_token(home: Path, where: str) -> None:
    """Put a license token into one exported field of an engine run: the pack, the pair, the fee asset or the stop's order id."""
    if where == "pack_id":
        # An outside buy that a run named by the token journaled as its entry.
        def outside(state: dict) -> None:
            newest = max(fill["ts_ms"] for fill in state["recent_fills"])
            state["recent_fills"].append(
                {
                    "id": "outside-1",
                    "coid": "outside-1",
                    "pair": "ETH-USD",
                    "side": "buy",
                    "qty": "0.5",
                    "price": "1900",
                    "fee": "0",
                    "ts_ms": newest + 1000,
                }
            )

        _rewrite_wallet(home, "coinbase", outside)
        newest_s = max(fill["ts_ms"] for fill in _wallet(home)["recent_fills"]) // 1000
        _journal(home, _tick(newest_s + 1, pack=TOKEN, pair="ETH-USD", venue="coinbase", entry_coid="outside-1"))
        return
    field, index, value = {
        "pair": ("pair", 0, TOKEN + "-USD"),
        "fee_asset": ("fee_asset", 0, TOKEN),
        "order_coid": ("order_coid", 1, TOKEN),
    }[where]
    _rewrite_wallet(home, "coinbase", lambda state: state["recent_fills"][index].update({field: value}))


@pytest.mark.parametrize("where", ["pack_id", "pair", "fee_asset", "order_coid"])
def test_a_secret_in_any_exported_cell_is_refused_not_only_in_a_fill_id(home: Path, where: str) -> None:
    _engine_run(home)
    _plant_token(home, where)
    assert TOKEN in json.dumps(project_paper_fills_export(home)["rows"])
    app = _build_app(home)
    session, csrf = _session(app)

    status, _headers, raw = _post(app, EXPORT, session=session, csrf=csrf)
    home_status, _home_headers, home_raw = _post(app, HOME_EXPORT, session=session, csrf=csrf)

    assert (status, json.loads(raw)["code"]) == (400, "secret_detected")
    assert (home_status, json.loads(home_raw)["code"]) == (400, "secret_detected")
    assert TOKEN.encode() not in raw


# ---- 7: the gate is the home export's ----------------------------------------------


@pytest.mark.parametrize(
    "case",
    [
        "no-session",
        "invented-session",
        "no-csrf",
        "wrong-csrf",
        "no-origin",
        "foreign-origin",
        "foreign-host",
        "get",
    ],
)
def test_the_export_is_gated_exactly_like_the_home_export(home: Path, case: str) -> None:
    _engine_run(home)
    app = _build_app(home)
    session, csrf = _session(app)
    request: dict = {"session": session, "csrf": csrf}
    request.update(
        {
            "no-session": {"session": None},
            "invented-session": {"session": "invented"},
            "no-csrf": {"csrf": None},
            "wrong-csrf": {"csrf": "not-the-token"},
            "no-origin": {"origin": None},
            "foreign-origin": {"origin": "http://evil.example"},
            "foreign-host": {"host": "evil.example"},
            "get": {"method": "GET"},
        }[case]
    )
    before = _tree(home)

    status, _headers, raw = _post(app, EXPORT, **request)
    home_status, _home_headers, home_raw = _post(app, HOME_EXPORT, **request)

    assert status in (403, 405)
    assert (status, json.loads(raw)) == (home_status, json.loads(home_raw))
    if status == 403:
        assert set(json.loads(raw)) == {"detail"}
    assert _tree(home) == before


def test_with_the_gate_passed_the_route_serves_the_export_and_writes_nothing(home: Path) -> None:
    _two_runs_an_outside_fill_and_an_older_fill(home)
    app = _build_app(home)
    session, csrf = _session(app)
    before = _tree(home)

    status, headers, raw = _post(app, EXPORT, session=session, csrf=csrf)
    # The body is never read: a filter or a path in it changes nothing.
    again = _post(app, EXPORT, session=session, csrf=csrf, body=b'{"venue": "../../etc", "pair": "x"}')

    assert status == 200 and headers["cache-control"] == "no-store"
    assert headers["content-type"].startswith("application/json")
    body = json.loads(raw)
    assert body == project_paper_fills_export(home)
    assert again[0] == 200 and json.loads(again[2]) == body
    assert _tree(home) == before


def test_the_export_is_read_in_a_worker_thread_off_the_event_loop(home: Path, monkeypatch) -> None:
    _engine_run(home)
    app = _build_app(home)
    session, csrf = _session(app)
    ran: list[str] = []
    real = asyncio.to_thread

    async def to_thread(func, /, *args, **kwargs):
        ran.append(getattr(func, "__name__", ""))
        return await real(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", to_thread)

    status, _headers, _raw = _post(app, EXPORT, session=session, csrf=csrf)

    assert status == 200 and ran == ["project_paper_fills_export"]


def test_a_failed_read_is_a_500_in_the_home_exports_shape_with_no_exception_text(home: Path, monkeypatch) -> None:
    _engine_run(home)
    app = _build_app(home)
    session, csrf = _session(app)

    def broken(_home: Path) -> dict:
        raise OSError(f"disk on fire at {home}")

    monkeypatch.setattr(kb_paper, "project_paper_fills_export", broken)

    status, _headers, raw = _post(app, EXPORT, session=session, csrf=csrf)

    assert status == 500
    assert json.loads(raw) == {
        "schema_version": "1",
        "ok": False,
        "code": "export_failed",
        "message": "paper fills export failed",
    }
    assert b"fire" not in raw and str(home).encode() not in raw


# ---- 8: what can't be read is said ---------------------------------------------


def test_an_empty_home_exports_one_starting_cash_row_saying_there_is_no_paper_wallet(home: Path) -> None:
    body = project_paper_fills_export(home)

    assert (body["fills"], body["skipped_fills"]) == (0, 0)
    assert _rows(body) == [
        {
            **dict.fromkeys(PAPER_FILLS_EXPORT_COLUMNS, ""),
            "row_type": "starting_cash",
            "mode": "paper",
            "note": "no_paper_wallet",
        }
    ]
    # Armed but never ticked: still no wallet, so the same.
    _arm_sui(home)
    assert project_paper_fills_export(home) == body


def test_an_unreadable_wallet_and_skipped_records_are_notices_never_silently_missing(home: Path) -> None:
    _engine_run(home)
    _rewrite_wallet(
        home, "coinbase", lambda state: state["recent_fills"].insert(1, {"pair": "ETH-USD", "side": "hold"})
    )

    body = project_paper_fills_export(home)

    assert (body["fills"], body["skipped_fills"]) == (5, 1)
    (notice,) = _of(body, "notice")
    assert (notice["venue"], notice["note"], notice["mode"]) == ("coinbase", "fill_records_skipped", "paper")
    assert [row["row_type"] for row in _rows(body)][:2] == ["starting_cash", "notice"]

    _wallet_file(home, "coinbase").write_text("{not json", encoding="utf-8")
    body = project_paper_fills_export(home)

    assert body["fills"] == 0 and not _of(body, "fill")
    (notice,) = _of(body, "notice")
    assert notice["note"] == "wallet_unreadable"
    assert len(_of(body, "starting_cash")) == 1


def test_with_the_order_records_unreadable_an_unlinked_sale_says_so_and_the_ledger_agrees(home: Path) -> None:
    _engine_run(home)
    corrupt = _with_garbage_order_records(home)
    ledger = project_paper_pnl_ledger(corrupt, venue="coinbase")

    fills = _of(project_paper_fills_export(corrupt), "fill")

    assert ledger is not None and "order_records_unreadable" in ledger["notes"]
    unlinked = [row for row in fills if row["pack_id"] == ""]
    # The signal exit links through the Outbox only: never guessed to be the run's.
    assert [(row["side"], row["kind"], row["attribution"]) for row in unlinked] == [
        ("sell", "market", "order_records_unreadable")
    ]
    assert len(unlinked) == ledger["wallet"]["unlinked_fills"]
    # Entries and the stop link through the journal, so they keep their run.
    assert {row["attribution"] for row in fills if row["pack_id"]} == {"run"}


def test_a_fill_two_runs_journals_link_is_given_to_neither(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"), _tick(T_FILL, pack="other", entry_coid="E1"))
    ledger = project_paper_pnl_ledger(home, venue="kraken")

    (row,) = _of(project_paper_fills_export(home), "fill")

    assert ledger is not None and "fill_linked_to_two_runs" in ledger["notes"]
    assert (row["pack_id"], row["attribution"]) == ("", "linked_to_two_runs")
