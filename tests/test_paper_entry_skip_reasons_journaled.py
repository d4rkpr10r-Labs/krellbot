"""A paper tick journals why an entry signal bought nothing: not enough cash, or under the pair's minimums.

``run.tick`` sizes a paper entry through two gates, in this order:

  1. ``cash_for_cap`` (the wallet's free quote cash x the arm's cap / 100) must
     reach the pair's ``costmin``. Below it the tick never sizes and journals
     ``entry_skipped: insufficient_cash`` with ``cash_for_cap``, ``costmin`` and
     ``arm_order_index`` (the run's 0-based place among the venue's arms in
     config order, the order the tick sizes them in: earlier runs spend first).
  2. The sized quantity must reach ``ordermin`` and quantity x close must reach
     ``costmin``. Otherwise it journals ``entry_skipped: minimum_not_met`` with
     the same keys plus ``ordermin``, ``sized_qty`` and ``sized_notional``.

The keys are added to the tick record the tick already writes for that bar,
only when an entry signal reached those gates and was refused there, and only
for a paper run. Nothing else changes: the differential below runs the same
fixture ticks with the skip journal switched off, and every journal line and
wallet byte is the same apart from these keys on skipped bars. The M30.5 size
preview's ``would_skip`` answers with the same codes from the same gates, and
Operations lists each skip as a warning, one alert per code and market, with a
count.

Candles and instrument rules are fixture data under an isolated home; no
exchange, key or network is touched, and nothing here is market performance.
"""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.live_grant import write_grant

from krellbot import notifications as kb_notifications
from krellbot import run as kb_run
from krellbot.application import alerts, live_gate
from krellbot.application import paper as paper_app
from krellbot.application.paper import PaperService
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.pack.model import Candle
from tests.test_entry_size_preview_matches_tick_sizing import (
    HOUR_MS,
    NOW_S,
    SOL_CASES,
    T0_MS,
    _arm,
    _armed_preview,
    _cache,
    _real_tick,
    _rules,
    _sol_like_rules,
    _tick_records,
    _wallet,
)
from tests.test_live_exit_residual_stays_owned import _KrakenLive

pytestmark = pytest.mark.usefixtures("fresh_keyring")

# Every key the skip journal may add to a tick record's detail.
SKIP_KEYS = ("entry_skipped", "cash_for_cap", "costmin", "ordermin", "sized_qty", "sized_notional", "arm_order_index")
# Closes of the multi-bar day below: entry, entry (held), exit, entry, exit.
DAY_CLOSES = ("149", "151.77", "152.5", "150", "153", "152")


def _now_after(bars: int) -> int:
    """One minute after the ``bars``-th fixture bar closed: every bar is closed, none forming."""

    return (T0_MS + bars * HOUR_MS) // 1000 + 60


def _record(home: Path, pack: str, *, bar_ts: int | None = None) -> dict:
    """The one tick record of ``pack`` (on ``bar_ts`` when given)."""

    (record,) = [r for r in _tick_records(home) if r["pack"] == pack and (bar_ts is None or r["bar_ts"] == bar_ts)]
    return record


def _skip_fields(detail: dict) -> dict:
    return {key: detail[key] for key in SKIP_KEYS if key in detail}


def _skip_alerts(home: Path, *, now: int) -> list[alerts.Alert]:
    return [a for a in alerts.collect(home, now=now) if a.kind == "entry_skipped"]


def _two_runs_cash_drained(home: Path) -> Path:
    """kraken, one 1000 USD wallet: SOLUSD at cap 90 first, then AVAXUSD at cap 10 (minimum notional 20).

    On the entry bar the first run buys 5.903 SOL at 151.84 (fee 3.58), so the
    wallet keeps 100.10848 USD and the second run's budget is 10% of that,
    10.010848, under AVAXUSD's 20 minimum.
    """

    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "AVAXUSD", min_notional="20")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="90", pack_id="first-run")
    _arm(home, "kraken", "AVAXUSD", balance="1000", cap="10", pack_id="second-run")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77")
    return _cache(home, "kraken", "SOLUSD", "149", "151.77")


# ---- the reason is journaled, with the figures the gate compared ----------------


def test_a_run_whose_budget_an_earlier_run_spent_journals_insufficient_cash(home: Path, monkeypatch) -> None:
    csv = _two_runs_cash_drained(home)

    calls = _real_tick(home, "kraken", csv, monkeypatch)

    # Only the first run was sized: the second's budget never reached sizing.
    assert [format(call[0], "f") for call in calls] == ["900"]
    first = _record(home, "first-run")["detail"]
    second = _record(home, "second-run")["detail"]
    assert _skip_fields(first) == {}
    assert (first["entry_qty"], first["reason"]) == ("5.903", "entry")
    assert _skip_fields(second) == {
        "entry_skipped": "insufficient_cash",
        "cash_for_cap": "10.010848",
        "costmin": "20",
        "arm_order_index": 1,
    }
    assert (second["reason"], second["entry_qty"], second["owned_qty_after"]) == ("entry", "0", "0")
    # The budget is the cash the first run left, times the second run's cap.
    left = Decimal(_wallet(home, "kraken")["balances"]["USD"])
    assert left == Decimal("100.10848")
    assert Decimal(second["cash_for_cap"]) == left * Decimal(10) / Decimal(100)
    assert [f["pair"] for f in _wallet(home, "kraken")["recent_fills"]] == ["SOLUSD"]


@pytest.mark.parametrize(
    ("min_quantity", "min_notional"),
    [
        pytest.param("1", "1", id="qty-below-min-quantity"),
        pytest.param("0.656", "1", id="qty-one-lot-below-min-quantity"),
        pytest.param("0.01", "99.40936", id="notional-just-below-min-notional"),
        pytest.param("0.01", "100", id="budget-exactly-at-min-notional"),
    ],
)
def test_a_sized_entry_under_the_pairs_minimums_journals_minimum_not_met(
    home: Path, monkeypatch, min_quantity: str, min_notional: str
) -> None:
    """SOLUSD, 1000 USD at cap 10: the tick sizes 0.655 SOL from a 100 budget, 0.655 x 151.77 = 99.40935."""

    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity=min_quantity,
        min_notional=min_notional,
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    ((budget, close, _rules_used, _fee, qty),) = _real_tick(home, "kraken", csv, monkeypatch)

    detail = _record(home, "size-preview")["detail"]
    assert _skip_fields(detail) == {
        "entry_skipped": "minimum_not_met",
        "cash_for_cap": "100",
        "costmin": min_notional,
        "ordermin": min_quantity,
        "sized_qty": "0.655",
        "sized_notional": "99.40935",
        "arm_order_index": 0,
    }
    # The journaled figures are the tick's own sizing inputs and result, not a recomputation.
    assert (Decimal(detail["cash_for_cap"]), Decimal(detail["sized_qty"])) == (budget, qty)
    assert Decimal(detail["sized_notional"]) == qty * close
    assert (detail["entry_qty"], detail["owned_qty_after"]) == ("0", "0")
    assert _wallet(home, "kraken")["recent_fills"] == []


@pytest.mark.parametrize(
    ("min_quantity", "min_notional"),
    [
        pytest.param("0.655", "1", id="qty-exactly-at-min-quantity"),
        pytest.param("0.01", "99.40935", id="notional-exactly-at-min-notional"),
    ],
)
def test_an_entry_exactly_at_the_minimums_buys_and_journals_no_skip(
    home: Path, monkeypatch, min_quantity: str, min_notional: str
) -> None:
    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity=min_quantity,
        min_notional=min_notional,
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    _real_tick(home, "kraken", csv, monkeypatch)

    detail = _record(home, "size-preview")["detail"]
    assert _skip_fields(detail) == {}
    assert detail["entry_qty"] == "0.655"


def test_a_nearly_empty_wallet_journals_plain_decimal_strings_never_exponents_or_floats(
    home: Path, monkeypatch
) -> None:
    """0.00000001 USD x 10 / 100 is ``1E-9`` to ``str``; the journal keeps the plain exact form."""

    _sol_like_rules(home, "kraken", "SOLUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    wallet = {
        "venue": "kraken",
        "balances": {"USD": "0.00000001", "SOL": "0"},
        "open_orders": [],
        "recent_fills": [],
        "seeded": True,
    }
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet), encoding="utf-8")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    assert _real_tick(home, "kraken", csv, monkeypatch) == []

    detail = _record(home, "size-preview")["detail"]
    assert _skip_fields(detail) == {
        "entry_skipped": "insufficient_cash",
        "cash_for_cap": "0.000000001",
        "costmin": "1",
        "arm_order_index": 0,
    }
    for key in ("cash_for_cap", "costmin"):
        assert isinstance(detail[key], str) and "E" not in detail[key].upper()
    assert type(detail["arm_order_index"]) is int
    # The raw journal line carries the figures as JSON strings, never as JSON numbers.
    (line,) = [ln for ln in _journal_lines(home) if '"entry_skipped"' in ln]
    assert '"cash_for_cap":"0.000000001","costmin":"1"' in line


# ---- no skip is journaled unless an entry signal reached the sizing gates ---------


def test_a_bar_without_an_entry_signal_journals_no_skip(home: Path, monkeypatch) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD", min_notional="100000")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    csv = _cache(home, "kraken", "SOLUSD", "151.77", "149")  # a fall: the exit rule, no entry

    assert _real_tick(home, "kraken", csv, monkeypatch) == []

    detail = _record(home, "size-preview")["detail"]
    assert detail["reason"] == "exit"
    assert _skip_fields(detail) == {}
    assert _skip_alerts(home, now=NOW_S) == []


def test_a_run_that_holds_a_position_journals_no_skip_on_its_next_entry_signal(home: Path, monkeypatch) -> None:
    """At cap 100 the first buy leaves 0.10144 USD: a flat run would be refused for cash on the next bar."""

    _sol_like_rules(home, "kraken", "SOLUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="100")
    _real_tick(home, "kraken", _cache(home, "kraken", "SOLUSD", "149", "151.77"), monkeypatch)
    assert _wallet(home, "kraken")["balances"]["USD"] == "0.10144"

    later = _now_after(3)
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77", "152.5")  # the entry rule again
    assert _real_tick(home, "kraken", csv, monkeypatch, now=later) == []

    detail = _record(home, "size-preview", bar_ts=T0_MS + 2 * HOUR_MS)["detail"]
    assert detail["reason"] == "entry"
    assert Decimal(detail["owned_qty_after"]) > 0
    assert _skip_fields(detail) == {}
    assert _skip_alerts(home, now=later) == []


def _hold(home: Path, how: str) -> None:
    if how == "paused":
        assert PaperService(home=home).pause_entries(venue="kraken", pair="SOLUSD").ok
    elif how == "closed_by_operator":
        config = load_config(home)
        config.armed[0] = dataclasses.replace(config.armed[0], closed_by_operator_at=NOW_S - 100)
        save_config(home, config)
    elif how == "kill_switch":
        live_gate.engage_kill(home, reason="entry skip test hold", now=NOW_S - 100)
    else:
        raise AssertionError(how)


@pytest.mark.parametrize("how", ["paused", "closed_by_operator", "kill_switch"])
def test_a_run_whose_new_buys_are_held_journals_no_skip(home: Path, monkeypatch, how: str) -> None:
    """The budget (100) is under the minimum (100.01): unheld, this bar would be ``insufficient_cash``."""

    _sol_like_rules(home, "kraken", "SOLUSD", min_notional="100.01")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    _hold(home, how)
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    assert _real_tick(home, "kraken", csv, monkeypatch) == []

    detail = _record(home, "size-preview")["detail"]
    assert (detail["reason"], detail["entries_paused"]) == ("entry", True)
    assert detail["kill_switch"] is (how == "kill_switch")
    assert _skip_fields(detail) == {}
    assert _skip_alerts(home, now=NOW_S) == []


def test_a_pair_without_usable_rules_journals_its_metadata_refusal_and_no_skip(home: Path, monkeypatch) -> None:
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")  # no rules record for SOLUSD
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    assert _real_tick(home, "kraken", csv, monkeypatch) == []

    detail = _record(home, "size-preview")["detail"]
    assert detail["metadata_refusal"] == "metadata_unavailable"
    assert _skip_fields(detail) == {}


# ---- live: the reason is not journaled; the live record and sends are unchanged ---


@pytest.mark.parametrize(
    ("starting_cash", "gate"),
    [
        pytest.param("0.4", "insufficient_cash", id="reserved-cash-under-costmin"),
        pytest.param("0.5", "minimum_not_met", id="sized-notional-under-costmin"),
    ],
)
def test_a_live_entry_the_sizing_gates_refuse_journals_no_skip(
    home: Path, monkeypatch, live_capable_release, starting_cash: str, gate: str
) -> None:
    """Live runs on a fake Kraken transport with the release gate patched in-process.

    Kraken SUIUSD: ordermin 0.01, costmin 0.5. A live arm sizes from its
    reserved cash (cap 100): 0.4 never reaches costmin; 0.5 sizes 0.04147 SUI,
    0.04147 x 12 = 0.49764, under it. The live tick sends nothing either way,
    and its record carries none of the skip keys.
    """

    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    live = _KrakenLive(home)
    write_grant(home, venue=live.venue, pair=live.pair)
    pack_path = home / "live-skip.json"
    pack_path.write_text(json.dumps(_crossing_pack(live.venue, live.pair)), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id="live-skip",
        pack_version="1.0.0",
        venue=live.venue,
        pair=live.pair,
        cap=Decimal(100),
        stop=Decimal(50),
        mode="live",
        starting_cash=Decimal(starting_cash),
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))
    sized: list[Decimal] = []
    real_sizing = kb_run._fundable_entry_qty

    def spy(budget, *, close_price, rules, fee_bps):
        qty = real_sizing(budget, close_price=close_price, rules=rules, fee_bps=fee_bps)
        sized.append(qty)
        return qty

    monkeypatch.setattr(kb_run, "_fundable_entry_qty", spy)
    bars = [_crossing_bar(0, "10"), _crossing_bar(1, "12")]

    rc = kb_run.tick(
        venue=live.venue, venue_obj=live.make_venue(), reader=lambda *_: bars, home=home, clock=lambda: NOW_S
    )

    assert rc == 0
    # The gate this case reaches: 0.4 is never sized; 0.5 sizes a quantity whose notional is under 0.5.
    assert sized == ([] if gate == "insufficient_cash" else [Decimal("0.04147")])
    assert live.buys() == []
    detail = _record(home, "live-skip")["detail"]
    assert (detail["mode"], detail["reason"], detail["entry_qty"]) == ("live", "entry", "0")
    assert _skip_fields(detail) == {}


def _crossing_pack(venue: str, pair: str) -> dict:
    """Enters when the close crosses above 11."""

    return {
        "schema_version": 1,
        "id": "live-skip",
        "version": "1.0.0",
        "label": "Live skip",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {},
        "entry": ["close", "crosses_above", 11],
        "exit": ["close", "crosses_below", 9],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": venue, "pair": pair}],
    }


def _crossing_bar(index: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=T0_MS + index * HOUR_MS, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


# ---- the preview's would_skip is what the tick journals ---------------------------


@pytest.mark.parametrize(("min_quantity", "min_notional", "would_skip"), SOL_CASES)
def test_the_preview_would_skip_is_the_code_the_tick_journals_on_the_same_bar(
    home: Path, monkeypatch, min_quantity: str, min_notional: str, would_skip: str | None
) -> None:
    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity=min_quantity,
        min_notional=min_notional,
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    preview = _armed_preview(home, "kraken", "SOLUSD")
    _real_tick(home, "kraken", csv, monkeypatch)
    detail = _record(home, "size-preview")["detail"]

    assert preview["would_skip"] == would_skip
    assert detail.get("entry_skipped") == preview["would_skip"]
    _assert_figures_agree(preview, detail)


def test_the_preview_of_a_later_run_agrees_with_the_tick_once_earlier_runs_have_bought(home: Path, monkeypatch) -> None:
    csv = _two_runs_cash_drained(home)
    first = _armed_preview(home, "kraken", "SOLUSD")
    second = _armed_preview(home, "kraken", "AVAXUSD")
    # Alone, the second run would buy from 10% of the whole wallet; after the first buys, it can't.
    assert (second["would_skip"], second["budget"]) == (None, "100")
    after = second["if_earlier_runs_buy"]

    _real_tick(home, "kraken", csv, monkeypatch)

    assert _record(home, "first-run")["detail"].get("entry_skipped") == first["would_skip"] is None
    detail = _record(home, "second-run")["detail"]
    assert detail.get("entry_skipped") == after["would_skip"] == "insufficient_cash"
    assert (detail["cash_for_cap"], detail["costmin"]) == (after["budget"], second["min_notional"])


@pytest.mark.parametrize("how", ["no_rules", "holding"])
def test_where_the_preview_has_no_would_skip_the_tick_journals_none(home: Path, monkeypatch, how: str) -> None:
    if how == "holding":
        _sol_like_rules(home, "kraken", "SOLUSD")
        _arm(home, "kraken", "SOLUSD", balance="1000", cap="100")
        _real_tick(home, "kraken", _cache(home, "kraken", "SOLUSD", "149", "151.77"), monkeypatch)
        csv, now, bar = _cache(home, "kraken", "SOLUSD", "149", "151.77", "152.5"), _now_after(3), 2
    else:
        _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
        csv, now, bar = _cache(home, "kraken", "SOLUSD", "149", "151.77"), NOW_S, 1

    preview = _armed_preview(home, "kraken", "SOLUSD", now=now)
    _real_tick(home, "kraken", csv, monkeypatch, now=now)

    assert preview["state"] == how
    assert preview["would_skip"] is None
    assert "entry_skipped" not in _record(home, "size-preview", bar_ts=T0_MS + bar * HOUR_MS)["detail"]


def test_the_tick_and_the_preview_use_the_same_codes() -> None:
    assert kb_run.ENTRY_SKIPPED_INSUFFICIENT_CASH == paper_app.SIZE_SKIP_INSUFFICIENT_CASH == "insufficient_cash"
    assert kb_run.ENTRY_SKIPPED_MINIMUM_NOT_MET == paper_app.SIZE_SKIP_MINIMUM_NOT_MET == "minimum_not_met"
    assert kb_run.ENTRY_SKIPPED_KEY == alerts.ENTRY_SKIPPED_KEY == "entry_skipped"


def _assert_figures_agree(preview: dict, detail: dict) -> None:
    """A journaled skip carries the preview's own figures, digit for digit."""

    if preview["would_skip"] is None:
        assert _skip_fields(detail) == {}
        return
    assert (detail["cash_for_cap"], detail["costmin"]) == (preview["budget"], preview["min_notional"])
    if preview["would_skip"] == "minimum_not_met":
        assert (detail["sized_qty"], detail["sized_notional"], detail["ordermin"]) == (
            preview["qty"],
            preview["notional"],
            preview["min_quantity"],
        )
    else:
        assert {"sized_qty", "sized_notional", "ordermin"}.isdisjoint(detail)


# ---- a day of ticks: the differential, replay, and the Operations alert ------------


def _day(home: Path, monkeypatch, *, bars: int = len(DAY_CLOSES)) -> list[int]:
    """Three paper runs on one kraken wallet over ``DAY_CLOSES``; returns each tick's time.

    SOLUSD (cap 80) buys on each entry bar and sells on each exit bar.
    AVAXUSD (cap 10, minimum notional 30) is left too little cash on every
    entry bar: ``insufficient_cash``. DOTUSD (cap 10, minimum quantity 1000)
    sizes far under its minimum quantity: ``minimum_not_met``. Exit bars
    journal no skip, and neither does SOLUSD's bar while it holds.
    """

    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "AVAXUSD", min_notional="30")
    _rules(
        home,
        "kraken",
        "DOTUSD",
        min_quantity="1000",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="80", pack_id="a-run")
    _arm(home, "kraken", "AVAXUSD", balance="1000", cap="10", pack_id="b-run")
    _arm(home, "kraken", "DOTUSD", balance="1000", cap="10", pack_id="c-run")
    times = []
    for n in range(2, bars + 1):
        for pair in ("AVAXUSD", "DOTUSD"):
            _cache(home, "kraken", pair, *DAY_CLOSES[:n])
        csv = _cache(home, "kraken", "SOLUSD", *DAY_CLOSES[:n])
        _real_tick(home, "kraken", csv, monkeypatch, now=_now_after(n))
        times.append(_now_after(n))
    return times


def _journal_lines(home: Path) -> list[str]:
    lines: list[str] = []
    for path in sorted((home / "journal").glob("*.jsonl")):
        lines.extend(path.read_text(encoding="utf-8").splitlines())
    return lines


def _wallet_bytes(home: Path) -> bytes:
    return (home / "run" / "paper-kraken.json").read_bytes()


def _run_day_in(path: Path, monkeypatch, *, skip_journal: bool) -> None:
    """The day in its own home; ``skip_journal=False`` is the tick with the M30.6 keys switched off."""

    path.mkdir()
    with monkeypatch.context() as m:
        m.setenv("KRELLBOT_HOME", str(path))
        if not skip_journal:
            m.setattr(kb_run, "_entry_skipped", lambda *_args, **_kwargs: {})
        _day(path, m)


def test_the_day_journals_each_skip_on_its_own_bar_with_the_runs_arm_order(home: Path, monkeypatch) -> None:
    _day(home, monkeypatch)

    skips = [(r["pack"], r["bar_ts"], _skip_fields(r["detail"])) for r in _tick_records(home)]
    by_bar = {}
    for pack, bar_ts, fields in skips:
        by_bar.setdefault((bar_ts - T0_MS) // HOUR_MS, {})[pack] = fields.get("entry_skipped")
    # Entry bars 1, 2 and 4; bar 2 holds SOL. Exit bars 3 and 5 journal no skip.
    assert by_bar == {
        1: {"a-run": None, "b-run": "insufficient_cash", "c-run": "minimum_not_met"},
        2: {"a-run": None, "b-run": "insufficient_cash", "c-run": "minimum_not_met"},
        3: {"a-run": None, "b-run": None, "c-run": None},
        4: {"a-run": None, "b-run": "insufficient_cash", "c-run": "minimum_not_met"},
        5: {"a-run": None, "b-run": None, "c-run": None},
    }
    assert {f["arm_order_index"] for p, _b, f in skips if p == "b-run" and f} == {1}
    assert {f["arm_order_index"] for p, _b, f in skips if p == "c-run" and f} == {2}
    # The first skip, digit for digit: SOL bought 5.247 at 151.84 (fee 3.18), leaving 200.11552 USD.
    first_b = _record(home, "b-run", bar_ts=T0_MS + HOUR_MS)["detail"]
    assert _skip_fields(first_b) == {
        "entry_skipped": "insufficient_cash",
        "cash_for_cap": "20.011552",
        "costmin": "30",
        "arm_order_index": 1,
    }
    first_c = _record(home, "c-run", bar_ts=T0_MS + HOUR_MS)["detail"]
    assert _skip_fields(first_c) == {
        "entry_skipped": "minimum_not_met",
        "cash_for_cap": "20.011552",
        "costmin": "1",
        "ordermin": "1000",
        "sized_qty": "0.131",
        "sized_notional": "19.88187",
        "arm_order_index": 2,
    }


def test_the_skip_keys_are_the_only_bytes_the_skip_journal_adds_to_journals_and_wallets(
    tmp_path: Path, monkeypatch
) -> None:
    """The differential: the same ticks with the skip journal on and off.

    Off is the tick before M30.6 (``_entry_skipped`` answers nothing, so no
    key is added). Every journal line of a bar without a skip, and every wallet
    byte, is identical. A skipped bar's line is the same line with the skip
    keys appended to its detail, in the same key order.
    """

    _run_day_in(tmp_path / "with", monkeypatch, skip_journal=True)
    _run_day_in(tmp_path / "without", monkeypatch, skip_journal=False)
    with_lines = _journal_lines(tmp_path / "with")
    without_lines = _journal_lines(tmp_path / "without")

    assert _wallet_bytes(tmp_path / "with") == _wallet_bytes(tmp_path / "without")
    assert len(with_lines) == len(without_lines) == 15
    skipped = 0
    for with_line, without_line in zip(with_lines, without_lines, strict=True):
        record = json.loads(with_line)
        fields = _skip_fields(record["detail"])
        if not fields:
            assert with_line == without_line
            continue
        skipped += 1
        assert "entry_skipped" not in without_line
        for key in fields:
            del record["detail"][key]
        assert json.dumps(record, separators=(",", ":"), ensure_ascii=False) == without_line
        # The keys come last, so the line before them is the old line's own prefix.
        assert with_line.startswith(without_line[: -len("}}")])
    assert skipped == 6


def test_the_same_ticks_replayed_journal_identical_bytes(tmp_path: Path, monkeypatch) -> None:
    _run_day_in(tmp_path / "first", monkeypatch, skip_journal=True)
    _run_day_in(tmp_path / "second", monkeypatch, skip_journal=True)

    first = _journal_lines(tmp_path / "first")
    assert first == _journal_lines(tmp_path / "second")
    assert sum('"entry_skipped"' in line for line in first) == 6
    assert _wallet_bytes(tmp_path / "first") == _wallet_bytes(tmp_path / "second")


def test_operations_lists_one_warning_per_code_and_market_counting_each_skipped_bar(home: Path, monkeypatch) -> None:
    times = _day(home, monkeypatch)
    now = times[-1]

    shown = {(a.code, a.pair): a for a in _skip_alerts(home, now=now)}

    assert set(shown) == {("insufficient_cash", "AVAXUSD"), ("minimum_not_met", "DOTUSD")}
    for alert in shown.values():
        # Entry bars 1, 2 and 4 were skipped: ticks 0, 1 and 3 of the day.
        assert (alert.severity, alert.venue, alert.count) == ("warning", "kraken", 3)
        assert (alert.first_ts, alert.last_ts, alert.acknowledged) == (times[0], times[3], False)
    # The same bucket as the other tick refusals: the id is the (kind, code, venue, pair) one.
    assert shown[("insufficient_cash", "AVAXUSD")].id == alerts._alert_id(
        "entry_skipped", "insufficient_cash", "kraken", "AVAXUSD"
    )


def test_a_skip_alert_notifies_once_and_an_ack_holds_until_a_later_skip(home: Path, monkeypatch) -> None:
    """M28.1: one notification per occurrence ``(alert_id, first_ts)``; the ack holds until a new skip."""

    kb_notifications.update_settings(home, {"desktop_enabled": True})
    fake = kb_notifications.FakeNotifier()

    def poll(now: int) -> list[alerts.Alert]:
        collected = alerts.collect(home, now=now)
        kb_notifications.maybe_notify(home, collected, notifier=fake, now=now)
        return [a for a in collected if a.kind == "entry_skipped"]

    def sent() -> list[str]:
        return [row["alert_id"] for row in fake.sent if row["title"] == "Krellbot warning: entry_skipped"]

    def tick_through(bars: int) -> int:
        for pair in ("AVAXUSD", "DOTUSD"):
            _cache(home, "kraken", pair, *DAY_CLOSES[:bars])
        _real_tick(
            home, "kraken", _cache(home, "kraken", "SOLUSD", *DAY_CLOSES[:bars]), monkeypatch, now=_now_after(bars)
        )
        return _now_after(bars)

    times = _day(home, monkeypatch, bars=2)  # one entry bar: one skip each for AVAXUSD and DOTUSD
    first = poll(times[-1])
    assert len(first) == 2
    assert sorted(sent()) == sorted(a.id for a in first)

    # The next entry bar skips again: the same occurrence, so nothing is sent again.
    now = tick_through(3)
    assert {a.count for a in poll(now)} == {2}
    assert len(sent()) == 2

    # Acknowledged, it stays acknowledged while no bar skips (an exit bar).
    avax = next(a for a in poll(now) if a.pair == "AVAXUSD")
    alerts.acknowledge(home, avax.id, now=now + 1)
    now = tick_through(4)
    assert next(a for a in poll(now) if a.pair == "AVAXUSD").acknowledged is True
    assert len(sent()) == 2

    # A later skip is a new event: the alert opens again and notifies once more.
    now = tick_through(5)
    reopened = next(a for a in poll(now) if a.pair == "AVAXUSD")
    assert (reopened.acknowledged, reopened.count, reopened.first_ts) == (False, 3, times[0])
    assert sent()[2:] == [avax.id]
