"""A raised paper stop moves the stop the wallet rests for the run.

Apply new stop used to write ``armed.stop`` in config, which no tick reads, and
compared the new price with that setting (the pack's 8 for an 8% stop, or 2
for an ATR multiple). So the wallet's stop never moved. The contract pinned
here:

  1. The current stop is the order the paper wallet rests for this run, under
     one of its journaled order coids (as Paper status reads a stopped run's
     stop). The raise moves only that order, through the venue's
     ``raise_stop``, quantized to the pair's price step. ``armed.stop`` keeps
     the pack's setting and config is not written.
  2. Checks run in order, and each refusal is a plain sentence that changes
     no byte of config or wallet: not armed or not paper; no position or no
     resting stop for this run; another run's stop checked first on the
     pair; not above the current stop; at or above the last closed bar's
     close when one is known. Without a known close, a stop above the price
     sells on the next check, as Paper status warns.
  3. The next tick never lowers it: a rule stop below it leaves it, and a bar
     through it fills at the raised stop's rules.
  4. Two runs on one pair: only this run's stop moves, and only when the
     venue checks it (it rests first on the pair). Without a coid, the venue
     still raises every stop on the pair, as the engine's tick does.
  5. ``krellbot stop`` and ``run.set_stop`` take the service path.
  6. Each attempt that reaches the checks leaves one ``paper_command``
     receipt in the journal.

The engine-path tests arm and tick J10's ETH breakout over its fixture
candles under an isolated home. No exchange, key or network is touched, and
the numbers are fixture data, not market performance.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot import run as kb_run
from krellbot.application.paper import PaperService
from krellbot.journal import classify_mode as journal_classify_mode
from krellbot.pack.model import Candle
from krellbot.run.lock import TickLock
from krellbot.venues.base import PairRules
from krellbot.venues.paper import PaperVenue
from tests.test_ns06_api import (
    TEST_PORT,
    _bootstrap_token,
    _build_app,
    _default_origin_header,
    _post_json,
    _session_from_cookies,
    asgi_call,
)
from tests.test_paper_stopped_run_leftovers import ETH_BREAKOUT, J10_ETH_CANDLES, _engine_tick, _seed_rules

pytestmark = pytest.mark.usefixtures("fresh_keyring")

MARKET = {"venue": "coinbase", "pair": "ETH-USD"}
HEADER, *ROWS = J10_ETH_CANDLES.read_text(encoding="utf-8").strip().split("\n")
# J10 ETH buys on bar 5 under this coid, and its protective stop rests under the same coid.
ETH_COID = "4debcc19bb593dac90"
ETH_HELD = "0.10696"
# A bar 9 in place of J10's: it trades down to 3240.00, through a stop raised to 3250.00
# but above the 3219.70 the pack's rule trails the stop to on bar 8.
DIP_BAR = "1772438400000,3404.78,3410.00,3240.00,3300.00,410"
# The service's clock for receipts. The engine ticks in these tests journal at the
# real time, and the journal keeps one file per month, so a receipt must share
# that clock (as it does in the product) to land after the ticks it follows.
CLOCK = int(time.time())

NO_STOP = "No resting stop to raise: this run holds nothing."
NOT_CHECKED_FIRST = (
    "Another run's stop on this market is checked first, so this raise wouldn't take effect. "
    "Stop that run, or raise its stop instead."
)
AT_PRICE = "A stop at or above the price would sell at once. To sell now, use Close position."
RECEIPT_FIELDS = {"command", "actor", "mode", "venue", "pair", "pack_id", "from", "to", "outcome", "code"}


# ---- helpers ---------------------------------------------------------------------


def _service(home: Path, **kwargs: object) -> PaperService:
    return PaperService(home=home, clock=lambda: CLOCK, **kwargs)


def _raise(home: Path, stop: str, *, pair: str = "ETH-USD", venue: str = "coinbase", **kwargs: object):
    return _service(home, **kwargs).raise_stop(venue=venue, pair=pair, new_stop=Decimal(stop), correlation_id="raise")


def _wallet(home: Path, venue: str = "coinbase") -> dict:
    return json.loads((home / "run" / f"paper-{venue}.json").read_text(encoding="utf-8"))


def _stops(home: Path, pair: str = "ETH-USD") -> list[tuple[str, str]]:
    return [
        (o["coid"], o["stop_price"])
        for o in _wallet(home)["open_orders"]
        if o.get("pair") == pair and o.get("stop_price") is not None
    ]


def _journal(home: Path) -> list[dict]:
    lines = [
        line
        for path in sorted((home / "journal").glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [json.loads(line) for line in lines]


def _journal_files(home: Path) -> dict[str, str]:
    """Each month file's text. A receipt lands in its own clock's month, which needn't be the ticks'."""
    return {path.name: path.read_text(encoding="utf-8") for path in (home / "journal").glob("*.jsonl")}


def _receipts(home: Path) -> list[dict]:
    return [r for r in _journal(home) if r.get("kind") == "paper_command"]


def _tree(home: Path) -> dict[str, str]:
    """Every file but the journal, by content. Lock files carry kernel locks and hold no bytes."""
    return {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(home.rglob("*"))
        if p.is_file() and "journal" not in p.relative_to(home).parts and p.suffix != ".lock"
    }


def _held_eth(home: Path) -> None:
    """J10's ETH breakout armed and ticked to bar 7: it holds 0.10696 with its stop at 3125.27."""
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    pack_path = home / "eth-breakout.json"
    pack_path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    armed = PaperService(home=home).arm(pack_path, venue="coinbase", mode="paper", paper_balance=Decimal(1000))
    assert armed.ok, (armed.code, armed.message)
    for bars in range(1, 8):
        _engine_tick(home, HEADER, ROWS[:bars])
    # Fixture data, as J10 saw it: bar 7 closed at 3286.35.
    assert _stops(home) == [(ETH_COID, "3125.27")]
    assert _wallet(home)["balances"]["ETH"] == ETH_HELD


def _armed_record(pack_id: str, *, mode: str = "paper", pair: str = "ETH-USD") -> kb_config.ArmedPack:
    return kb_config.ArmedPack(
        pack_path=f"{pack_id}.json",
        pack_sha256="0" * 64,
        pack_id=pack_id,
        pack_version="1.0.0",
        venue="coinbase",
        pair=pair,
        cap=Decimal(33),
        stop=Decimal(2),
        mode=mode,
        starting_cash=Decimal(1000) if mode == "paper" else None,
        requires_license=False,
        armed_at_ts=0,
    )


def _tick(pack: str, owned: str, coid: str, *, ts: int) -> dict:
    detail = {"pair": "ETH-USD", "mode": "paper", "owned_qty_after": owned, "entry_qty": owned, "entry_coid": coid}
    return {"ts": ts, "kind": "tick", "venue": "coinbase", "pack": pack, "bar_ts": 0, "detail": detail}


def _two_runs_on_eth(home: Path, orders: list[tuple[str, str]]) -> None:
    """Run A bought 0.1 under coid-a and was stopped; run B bought 0.2 under coid-b and is armed."""
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    kb_config.save_config(home, kb_config.Config(armed=[_armed_record("run-b")]))
    journal = home / "journal"
    journal.mkdir(parents=True, exist_ok=True)
    ticks = [_tick("run-a", "0.1", "coid-a", ts=1_772_470_800), _tick("run-b", "0.2", "coid-b", ts=1_772_474_400)]
    (journal / "2026-03.jsonl").write_text("".join(json.dumps(t) + "\n" for t in ticks), encoding="utf-8")
    qty = {"coid-a": "0.1", "coid-b": "0.2"}  # each run's stop covers what it bought
    wallet = {
        "venue": "coinbase",
        "balances": {"USD": "500", "ETH": "0.3"},
        "open_orders": [
            {
                "coid": coid,
                "pair": "ETH-USD",
                "side": "sell",
                "qty": qty.get(coid, "0.1"),
                "stop_price": stop,
                "ts_ms": 1,
            }
            for coid, stop in orders
        ],
        "recent_fills": [],
        "seeded": True,
        "last_applied_ts": 1_772_474_400_000,
        "last_applied_ts_by_pair": {"ETH-USD": 1_772_474_400_000},
    }
    (home / "run" / "paper-coinbase.json").write_text(json.dumps(wallet, sort_keys=True), encoding="utf-8")


# ---- 1: the wallet's stop moves, config does not --------------------------------


def test_a_raise_moves_the_runs_resting_stop_in_the_wallet(home: Path) -> None:
    _held_eth(home)
    config_before = (home / "config.json").read_bytes()

    result = _raise(home, "3250")

    assert (result.ok, result.code, result.effect) == (True, "stop_raised", "changed")
    assert result.message == "Stop raised to 3250.00 (was 3125.27)"
    # Only the stop price moved: same order, same quantity, quantized to the pair's 0.01 step.
    (order,) = _wallet(home)["open_orders"]
    assert (order["coid"], order["qty"], order["stop_price"]) == (ETH_COID, ETH_HELD, "3250.00")
    # Config keeps the pack's stop setting (an ATR multiple of 2): no config byte changes.
    assert (home / "config.json").read_bytes() == config_before
    assert result.revision_before == result.revision_after
    (armed,) = kb_config.load_config(home).armed
    assert armed.stop == Decimal(2)


def test_the_screens_command_moves_the_wallets_stop_and_paper_details_reads_it_back(home: Path) -> None:
    _held_eth(home)
    token = _bootstrap_token(home)
    app = _build_app(home, bootstrap_token=token)
    _status, _h, body, cookies = _post_json(
        app, "/api/v1/session/bootstrap", {"token": token}, headers=_default_origin_header()
    )
    cookie = ("Cookie", f"krellbot_session={_session_from_cookies(cookies)}")
    headers = [*_default_origin_header(), ("X-Krellbot-CSRF", json.loads(body)["csrf_token"]), cookie]
    command = {"schema_version": "1", "command": "paper.raise_stop", "payload": {**MARKET, "new_stop": "3250"}}

    status, _h, raw, _c = _post_json(app, "/api/v1/commands", command, headers=headers)

    assert status == 200
    answer = json.loads(raw)
    assert (answer["ok"], answer["code"]) == (True, "stop_raised")
    assert answer["message"] == "Stop raised to 3250.00 (was 3125.27)"
    # Paper status's follow-up read shows the stop the wallet now rests.
    status, _h, raw, _c = asgi_call(
        app,
        method="GET",
        path="/api/v1/paper/details?venue=coinbase&pair=ETH-USD",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_default_origin_header(), cookie],
    )
    assert status == 200
    assert Decimal(json.loads(raw)["resting_stop"]) == Decimal("3250.00")


def test_a_raise_rounds_down_to_the_pairs_price_step_as_the_venue_places_stops(home: Path) -> None:
    _held_eth(home)

    result = _raise(home, "3250.019")

    assert result.message == "Stop raised to 3250.01 (was 3125.27)"
    assert _stops(home) == [(ETH_COID, "3250.01")]


# ---- 3: the next tick never lowers it, and a bar through it fills at its rules ----


def test_the_next_tick_never_lowers_a_raised_stop(home: Path, tmp_path_factory, monkeypatch) -> None:
    _held_eth(home)
    # The same run without the raise: bar 8's rule trails the stop to 3219.70.
    control = tmp_path_factory.mktemp("control")
    shutil.copytree(home, control, dirs_exist_ok=True)
    monkeypatch.setenv("KRELLBOT_HOME", str(control))
    _engine_tick(control, HEADER, ROWS[:8])
    assert _stops(control) == [(ETH_COID, "3219.70")]
    monkeypatch.setenv("KRELLBOT_HOME", str(home))

    assert _raise(home, "3250").ok
    _engine_tick(home, HEADER, ROWS[:8])

    # The rule's 3219.70 is lower, so the tick leaves the raised stop where it is.
    assert _stops(home) == [(ETH_COID, "3250.00")]
    last = [r for r in _journal(home) if r["kind"] == "tick"][-1]
    assert (last["bar_ts"], last["detail"]["reason"], last["detail"]["owned_qty_after"]) == (
        1_772_434_800_000,
        "entry",
        ETH_HELD,
    )


def test_a_bar_through_the_raised_stop_sells_at_the_raised_stops_rules(home: Path) -> None:
    _held_eth(home)
    assert _raise(home, "3250").ok
    _engine_tick(home, HEADER, ROWS[:8])

    wallet = _engine_tick(home, HEADER, [*ROWS[:8], DIP_BAR])

    # The dip's low 3240.00 crosses 3250.00: it fills at min(stop, open) x (1 - 5 bps), rounded down to 0.01.
    assert _stops(home) == []
    fill = wallet["recent_fills"][-1]
    assert {k: fill[k] for k in ("side", "kind", "qty", "price", "order_coid", "stop_price")} == {
        "side": "sell",
        "kind": "stop",
        "qty": ETH_HELD,
        "price": "3248.37",
        "order_coid": ETH_COID,
        "stop_price": "3250.00",
    }
    assert wallet["balances"]["ETH"] == "0.00000"
    last = [r for r in _journal(home) if r["kind"] == "tick"][-1]
    assert (last["detail"]["stop_qty"], last["detail"]["stop_fill_ids"], last["detail"]["owned_qty_after"]) == (
        ETH_HELD,
        [fill["id"]],
        "0",
    )


# ---- 2: each refusal is plain words and changes no byte -------------------------


def _assert_refused_without_a_byte_change(home: Path, result, code: str, message: str, *, to: str) -> None:
    assert (result.ok, result.code, result.effect, result.message) == (False, code, "refused", message)
    assert result.revision_before == result.revision_after
    (receipt,) = _receipts(home)
    assert (receipt["detail"]["outcome"], receipt["detail"]["code"], receipt["detail"]["to"]) == ("refused", code, to)


@pytest.mark.parametrize(
    ("stop", "last_close", "code", "message", "to"),
    [
        ("3125.27", None, "invalid_stop", "The new stop must be above the current stop, 3125.27.", "3125.27"),
        ("3125.279", None, "invalid_stop", "The new stop must be above the current stop, 3125.27.", "3125.27"),
        ("3000", None, "invalid_stop", "The new stop must be above the current stop, 3125.27.", "3000.00"),
        ("3286.35", "3286.35", "invalid_stop", AT_PRICE, "3286.35"),
        ("3290", "3286.35", "invalid_stop", AT_PRICE, "3290.00"),
        ("NaN", None, "invalid_stop", "new stop must be finite", "NaN"),
        ("0", None, "invalid_stop", "The new stop must be above 0.", "0"),
        ("-5", None, "invalid_stop", "The new stop must be above 0.", "-5"),
        ("1E+30", None, "invalid_stop", "The new stop is too large.", "1" + "0" * 30),
    ],
)
def test_a_refused_raise_is_plain_and_changes_no_byte(
    home: Path, stop: str, last_close: str | None, code: str, message: str, to: str
) -> None:
    _held_eth(home)
    before = _tree(home)
    journal_before = _journal(home)
    files_before = _journal_files(home)

    closes = {"last_close": lambda venue, pair: Decimal(last_close)} if last_close is not None else {}
    result = _raise(home, stop, **closes)

    _assert_refused_without_a_byte_change(home, result, code, message, to=to)
    assert _tree(home) == before
    # Every journal line already written stays byte for byte; the refusal only appends its receipt.
    # The receipt's fixed clock and the ticks' wall clock can name different month files.
    files_after = _journal_files(home)
    assert all(files_after[name].startswith(text) for name, text in files_before.items())
    assert len(_journal(home)) == len(journal_before) + 1
    assert _stops(home) == [(ETH_COID, "3125.27")]


def test_a_stop_just_under_the_last_close_is_raised(home: Path) -> None:
    _held_eth(home)

    result = _raise(home, "3286.34", last_close=lambda venue, pair: Decimal("3286.35"))

    assert result.ok, result.message
    assert _stops(home) == [(ETH_COID, "3286.34")]


def test_the_price_check_reads_the_close_for_this_runs_market(home: Path) -> None:
    _held_eth(home)
    asked: list[tuple[str, str]] = []

    def last_close(venue: str, pair: str) -> Decimal:
        asked.append((venue, pair))
        return Decimal("3286.35")

    assert not _raise(home, "3300", last_close=last_close).ok
    assert asked == [("coinbase", "ETH-USD")]


def test_without_a_known_close_a_stop_above_the_price_sells_on_the_next_check(home: Path) -> None:
    # What Paper status warns about. Nothing local records a close, so the check above can't run in
    # the workstation yet: a stop raised over bar 7's 3286.35 close is applied, and bar 8 fills it at
    # once at min(stop, open) x (1 - 5 bps), rounded down: min(3400.00, 3289.64) x 0.9995 = 3287.99.
    _held_eth(home)
    assert _raise(home, "3400").message == "Stop raised to 3400.00 (was 3125.27)"

    wallet = _engine_tick(home, HEADER, ROWS[:8])

    fill = next(f for f in wallet["recent_fills"] if f.get("kind") == "stop")
    assert (fill["price"], fill["stop_price"], fill["order_coid"], fill["qty"]) == (
        "3287.99",
        "3400.00",
        ETH_COID,
        ETH_HELD,
    )


def test_a_run_never_ticked_has_no_resting_stop_to_raise(home: Path) -> None:
    pack_path = home / "eth-breakout.json"
    pack_path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    assert PaperService(home=home).arm(pack_path, venue="coinbase", mode="paper", paper_balance=Decimal(1000)).ok
    before = _tree(home)

    result = _raise(home, "120")

    _assert_refused_without_a_byte_change(home, result, "no_resting_stop", NO_STOP, to="120")
    assert _tree(home) == before
    assert not (home / "run" / "paper-coinbase.json").exists()


def test_a_flat_run_has_no_resting_stop_to_raise(home: Path) -> None:
    _held_eth(home)
    # Bars 8 to 11: the stop trails up, then the crash fills it. The run is flat.
    for bars in range(8, 12):
        _engine_tick(home, HEADER, ROWS[:bars])
    assert _stops(home) == []
    before = _tree(home)

    result = _raise(home, "3100")

    _assert_refused_without_a_byte_change(home, result, "no_resting_stop", NO_STOP, to="3100")
    assert _tree(home) == before


def test_a_position_without_its_resting_stop_has_none_to_raise(home: Path) -> None:
    _held_eth(home)
    path = home / "run" / "paper-coinbase.json"
    wallet = _wallet(home)
    wallet["open_orders"] = []
    path.write_text(json.dumps(wallet, sort_keys=True), encoding="utf-8")
    before = _tree(home)

    result = _raise(home, "3250")

    _assert_refused_without_a_byte_change(home, result, "no_resting_stop", NO_STOP, to="3250")
    assert _tree(home) == before


def test_a_market_not_armed_is_refused_without_a_byte_change(home: Path) -> None:
    _held_eth(home)
    before = _tree(home)

    result = _raise(home, "3250", pair="BTC-USD")

    _assert_refused_without_a_byte_change(home, result, "not_armed", "not armed: coinbase BTC-USD", to="3250")
    assert _receipts(home)[0]["detail"]["pack_id"] is None
    assert _tree(home) == before


@pytest.mark.parametrize(
    ("pair", "recorded"),
    [("X" * 500, "X" * 64), (["ETH-USD"], None), (7, None)],
    ids=["long_text", "a_list", "a_number"],
)
def test_a_receipt_keeps_the_requested_pair_only_as_short_text(home: Path, pair: object, recorded: str | None) -> None:
    result = _service(home).raise_stop(venue="coinbase", pair=pair, new_stop=Decimal(3250))

    assert result.code == "not_armed"
    (receipt,) = _receipts(home)
    assert receipt["detail"]["pair"] == recorded


def test_a_live_record_is_refused_first_and_no_wallet_is_read(home: Path, monkeypatch) -> None:
    kb_config.save_config(home, kb_config.Config(armed=[_armed_record("live-eth", mode="live")]))
    before = _tree(home)

    def never(*_args, **_kwargs):
        raise AssertionError("a live record's wallet is never read")

    monkeypatch.setattr("krellbot.application.paper._read_paper_wallet", never)
    result = _raise(home, "3250")

    _assert_refused_without_a_byte_change(
        home,
        result,
        "stored_mode_not_paper",
        "stored mode is 'live'; paper service only mutates paper targets",
        to="3250",
    )
    assert _tree(home) == before
    assert not (home / "run").exists()
    # The refusal's receipt names the stored mode, so paper journal views never list it as paper.
    (receipt,) = _receipts(home)
    assert receipt["detail"]["mode"] == "live"
    assert journal_classify_mode(receipt) == "live"


@pytest.mark.parametrize("venue", ["../x", "kraken/../../etc", "coinbase/../coinbase"])
def test_a_path_like_venue_is_refused_and_touches_no_file(home: Path, venue: str) -> None:
    _held_eth(home)
    before = _tree(home)
    journal_before = _journal(home)

    result = _raise(home, "3250", venue=venue)

    assert (result.ok, result.code, result.effect) == (False, "unknown_venue", "refused")
    assert _tree(home) == before
    assert _journal(home) == journal_before
    assert sorted(p.name for p in home.parent.iterdir() if p.name in {"x", "etc"}) == []


def test_a_stored_venue_that_is_not_a_wallet_name_never_names_a_path(home: Path, monkeypatch) -> None:
    # A config edited by hand could carry any venue text; even one the venue list
    # accepted never reaches a file or lock name unless it is a plain wallet name.
    monkeypatch.setattr("krellbot.application.paper.kb_secrets.VENUES", ("coinbase", "../evil"))
    record = _armed_record("evil-run")
    record.venue = "../evil"
    kb_config.save_config(home, kb_config.Config(armed=[record]))
    before = _tree(home)

    result = _raise(home, "3250", venue="../evil")

    assert (result.ok, result.code) == (False, "unknown_venue")
    assert _tree(home) == before
    assert not (home / "run").exists()
    assert not (home / "evil.lock").exists()
    assert _receipts(home) == []


def test_a_running_tick_refuses_the_raise_without_a_byte_change(home: Path) -> None:
    _held_eth(home)
    before = _tree(home)
    lock = TickLock(home, "coinbase")
    assert lock.acquire()
    try:
        result = _raise(home, "3250")
    finally:
        lock.release()

    _assert_refused_without_a_byte_change(
        home,
        result,
        "tick_running",
        "A check is running for this market right now. Try again in a moment.",
        to="3250",
    )
    assert _tree(home) == before


def test_a_raise_the_wallet_did_not_take_is_not_reported_as_raised(home: Path, monkeypatch) -> None:
    _held_eth(home)
    monkeypatch.setattr(PaperVenue, "raise_stop", lambda self, pair, new_stop, coid=None: None)

    result = _raise(home, "3250")

    assert (result.ok, result.code) == (False, "stop_not_applied")
    assert result.message == "The stop didn't move. It is still 3125.27."
    assert _stops(home) == [(ETH_COID, "3125.27")]
    assert _receipts(home)[0]["detail"]["outcome"] == "refused"


# ---- 4: two runs on one pair -------------------------------------------------------


def test_a_raise_behind_another_runs_stop_on_the_pair_is_refused(home: Path) -> None:
    # A's stop rests first. The paper venue checks only the first stop on a pair, so a raised
    # B stop would never fire: a bar through it would sell nothing. The raise says so instead.
    _two_runs_on_eth(home, [("coid-a", "1500.00"), ("coid-b", "1700.00")])
    before = _tree(home)

    result = _raise(home, "1750")

    _assert_refused_without_a_byte_change(home, result, "stop_not_applied", NOT_CHECKED_FIRST, to="1750")
    assert _receipts(home)[0]["detail"]["from"] == "1700.00"
    assert _tree(home) == before
    assert _stops(home) == [("coid-a", "1500.00"), ("coid-b", "1700.00")]


def test_this_runs_stop_resting_first_is_raised_and_a_bar_through_it_sells_at_its_rules(home: Path) -> None:
    _two_runs_on_eth(home, [("coid-b", "1700.00"), ("coid-a", "1500.00")])

    # Checked against B's own stop, not A's lower one.
    refused = _raise(home, "1600")
    assert refused.message == "The new stop must be above the current stop, 1700.00."

    result = _raise(home, "1750")

    assert result.message == "Stop raised to 1750.00 (was 1700.00)"
    assert _stops(home) == [("coid-b", "1750.00"), ("coid-a", "1500.00")]

    # The next closed bar trades down to 1720.00: through B's 1750.00, above A's 1500.00.
    bar = Candle(
        ts_ms=1_772_478_000_000,
        open=Decimal("1800.00"),
        high=Decimal("1805.00"),
        low=Decimal("1720.00"),
        close=Decimal("1730.00"),
        volume=Decimal(300),
    )
    _venue(home, candles=[bar]).snapshot()

    # B's stop fills B's quantity at min(stop, open) x (1 - 5 bps), rounded down to 0.01.
    fill = _wallet(home)["recent_fills"][-1]
    assert {k: fill[k] for k in ("side", "kind", "qty", "price", "order_coid", "stop_price")} == {
        "side": "sell",
        "kind": "stop",
        "qty": "0.20000",
        "price": "1749.12",
        "order_coid": "coid-b",
        "stop_price": "1750.00",
    }


def test_another_runs_stop_is_never_this_runs_to_raise(home: Path) -> None:
    _two_runs_on_eth(home, [("coid-a", "1500.00"), ("someone-else", "1600.00")])
    wallet_before = (home / "run" / "paper-coinbase.json").read_bytes()

    result = _raise(home, "1750")

    assert (result.code, result.message) == ("no_resting_stop", NO_STOP)
    assert (home / "run" / "paper-coinbase.json").read_bytes() == wallet_before


def _venue(home: Path, candles: list[Candle] | None = None) -> PaperVenue:
    rules = PairRules(ordermin=Decimal("0.00001"), costmin=Decimal(1), lot_decimals=5, price_decimals=2)
    bars = list(candles or [])
    return PaperVenue("coinbase", rules_provider=lambda _pair: rules, candle_reader=lambda *_: bars, home=home)


def test_the_venue_raises_only_the_named_order(home: Path) -> None:
    _two_runs_on_eth(home, [("coid-a", "1500.00"), ("coid-b", "1700.00")])

    _venue(home).raise_stop("ETH-USD", Decimal(1800), coid="coid-b")
    assert _stops(home) == [("coid-a", "1500.00"), ("coid-b", "1800.00")]

    # A coid that rests no stop on the pair moves nothing.
    _venue(home).raise_stop("ETH-USD", Decimal(1900), coid="coid-c")
    assert _stops(home) == [("coid-a", "1500.00"), ("coid-b", "1800.00")]


def test_without_a_coid_the_venue_raises_every_stop_on_the_pair_as_the_tick_does(home: Path) -> None:
    _two_runs_on_eth(home, [("coid-a", "1500.00"), ("coid-b", "1700.00")])

    _venue(home).raise_stop("ETH-USD", Decimal(1650))

    # Raise-only, as before: the stop below 1650 moves up, the one above stays.
    assert _stops(home) == [("coid-a", "1650.00"), ("coid-b", "1700.00")]


# ---- 5: the CLI and run.set_stop take the service path ----------------------------


def _copy(home: Path, tmp_path_factory, name: str) -> Path:
    copy = tmp_path_factory.mktemp(name)
    shutil.copytree(home, copy, dirs_exist_ok=True)
    return copy


@pytest.mark.parametrize(
    ("stop", "message", "ok"),
    [
        ("3250", "Stop raised to 3250.00 (was 3125.27)", True),
        ("3100", "The new stop must be above the current stop, 3125.27.", False),
    ],
)
def test_the_cli_and_run_set_stop_take_the_service_path(
    home: Path, tmp_path_factory, monkeypatch, capsys, stop: str, message: str, ok: bool
) -> None:
    from krellbot.cli import cmd_stop

    _held_eth(home)
    config_before = (home / "config.json").read_bytes()
    via_cli, via_run = _copy(home, tmp_path_factory, "cli"), _copy(home, tmp_path_factory, "run")
    capsys.readouterr()

    service = _raise(home, stop)
    monkeypatch.setenv("KRELLBOT_HOME", str(via_cli))
    cli_rc = cmd_stop(["--venue", "coinbase", "--pair", "ETH-USD", "--price", stop])
    cli_out = capsys.readouterr().out
    run_rc = kb_run.set_stop(venue="coinbase", pair="ETH-USD", new_stop=Decimal(stop), home=via_run)
    run_out = capsys.readouterr().out

    assert (service.ok, service.message) == (ok, message)
    assert cli_out == run_out == message + "\n"
    assert cli_rc == run_rc == (0 if ok else 1)
    wallet = (home / "run" / "paper-coinbase.json").read_bytes()
    for other in (via_cli, via_run):
        assert (other / "run" / "paper-coinbase.json").read_bytes() == wallet
        # Neither writes armed.stop: config is the same bytes as before.
        assert (other / "config.json").read_bytes() == config_before
        (receipt,) = _receipts(other)
        assert receipt["detail"] == _receipts(home)[0]["detail"]


def test_the_cli_and_run_set_stop_refuse_a_run_with_nothing_to_raise_alike(home: Path, monkeypatch, capsys) -> None:
    from krellbot.cli import cmd_stop

    pack_path = home / "eth-breakout.json"
    pack_path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    assert PaperService(home=home).arm(pack_path, venue="coinbase", mode="paper", paper_balance=Decimal(1000)).ok
    config_before = (home / "config.json").read_bytes()
    capsys.readouterr()

    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    cli_rc = cmd_stop(["--venue", "coinbase", "--pair", "ETH-USD", "--price", "120"])
    cli_out = capsys.readouterr().out
    run_rc = kb_run.set_stop(venue="coinbase", pair="ETH-USD", new_stop=Decimal(120), home=home)
    run_out = capsys.readouterr().out

    assert cli_out == run_out == NO_STOP + "\n"
    assert cli_rc == run_rc == 1
    assert (home / "config.json").read_bytes() == config_before


# ---- 6: one receipt per attempt ------------------------------------------------------


def test_each_attempt_leaves_one_receipt(home: Path) -> None:
    _held_eth(home)

    attempts = [
        _raise(home, "3000"),
        _raise(home, "3250"),
        _raise(home, "3250"),
        _raise(home, "3300", last_close=lambda venue, pair: Decimal("3286.35")),
        _raise(home, "3250", pair="BTC-USD"),
    ]

    assert [a.code for a in attempts] == ["invalid_stop", "stop_raised", "invalid_stop", "invalid_stop", "not_armed"]
    receipts = _receipts(home)
    assert len(receipts) == len(attempts)
    for receipt in receipts:
        assert (receipt["ts"], receipt["kind"], receipt["venue"], receipt["bar_ts"]) == (
            CLOCK,
            "paper_command",
            "coinbase",
            0,
        )
        assert set(receipt["detail"]) == RECEIPT_FIELDS
    applied = receipts[1]
    assert applied["pack"] == "j10-eth-breakout"
    assert applied["detail"] == {
        "command": "raise_stop",
        "actor": "person",
        "mode": "paper",
        "venue": "coinbase",
        "pair": "ETH-USD",
        "pack_id": "j10-eth-breakout",
        "from": "3125.27",
        "to": "3250.00",
        "outcome": "applied",
        "code": "stop_raised",
    }
    assert [(r["detail"]["from"], r["detail"]["to"], r["detail"]["outcome"]) for r in receipts] == [
        ("3125.27", "3000.00", "refused"),
        ("3125.27", "3250.00", "applied"),
        ("3250.00", "3250.00", "refused"),
        ("3250.00", "3300.00", "refused"),
        (None, "3250", "refused"),
    ]


def test_a_receipt_never_changes_what_the_next_tick_does(home: Path) -> None:
    _held_eth(home)
    assert not _raise(home, "3000").ok

    _engine_tick(home, HEADER, ROWS[:8])

    # The refused attempt left only its receipt; bar 8 trails the stop as it would have.
    assert _stops(home) == [(ETH_COID, "3219.70")]
