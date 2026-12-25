"""A journal line that cannot be read never makes a fill or an order count twice.

While a line cannot be read, a writer that would journal a quantity the line
may already hold waits: the tick's stop debits on paper, a scheduled fill's
lost receipt, the reconcile of an intent or of a repaired stop, and an
operator resolve. What waits is journaled once the line can be read again,
or is gone, so the run then owns what it would own had the line never been
damaged. A plan's profit sale waits while a receipt of its arm waits: its
own receipt would replace that one in the wallet. A live venue lists a fill
only for a while, so live stop debits go on as before: a debit held there
could be lost, and a run must never own more than it bought.

Only a readable record written after the line and before the order shows
that the line holds none of the order's records: the tick's own record of
the order, or a tick's decision of an earlier bar. A reconcile shows
nothing: when a run stops between placing an order and journaling it, the
order's first record is a reconcile, which may be the unreadable line. Nor
does a Close, a tick that decided no bar, or a record of the order's own
bar, which a tick writes again when it decides that bar while the bar's
record cannot be read. A record that names the order before the line shows
that the order came first, whatever follows the line.

A path under ``journal/`` that is a directory, or that is gone by the time it
is opened, holds no record and is skipped: it is not lost evidence. A file
that exists but cannot be opened stays one unreadable record at its place.

No test reaches a network: the venues are fakes or the offline paper wallet,
and ``KRELLBOT_HOME`` is the test's own directory.
"""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import cli as kb_cli
from krellbot import journal, run
from krellbot.application.paper import project_capital_commitments
from krellbot.execution.obligations import Obligation, read_obligations
from krellbot.execution.recurring import TAKE_PROFIT
from krellbot.run.reconcile import OwnershipIdentity, project_ownership, stop_fill_explained
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.venues.base import Fill, OrderOutcome
from tests.test_ns14_reservations import _candle
from tests.test_recurring_spot_orders import IDENTITY, arm, fixture, plan, step
from tests.test_scaled_spot_orders import ladder
from tests.test_strategy_ownership_is_scoped_to_venue import ENTRY_BARS, EXIT_BARS, PAIR, _tick
from tests.test_unreadable_journal_line_keeps_the_tick_running import ARM, _armed, _line

H = 3_600_000
B = 10 * H
AFTER = [*ENTRY_BARS, _candle(10_800_000, "12")]


def _later(bars: list, n: int) -> list:
    """``bars`` and ``n`` more flat hourly candles: a tick on each new bar records nothing but itself."""
    last = bars[-1].ts_ms
    return [*bars, *(_candle(last + i * H, "12") for i in range(1, n + 1))]


def _sell(fill_id: str, order_coid: str, qty: Decimal | str = "1") -> Fill:
    """A sell the venue lists under the order that executed it."""
    return Fill(
        id=fill_id,
        coid=fill_id,
        pair=PAIR,
        side="sell",
        qty=Decimal(qty),
        price=Decimal(6),
        ts_ms=1,
        order_coid=order_coid,
    )


def _stop_sells(fake, fill_id: str, qty: Decimal, order_coid: str) -> None:
    """The arm's resting stop sells ``qty``."""
    fake._fills.append(_sell(fill_id, order_coid, qty))
    fake._balances["BTC"] -= qty


def _debits(home, fill_id: str) -> list[dict]:
    """Readable records that take ``fill_id`` off the journal."""
    return [
        r for r in journal.read_records_lenient(home) if fill_id in ((r.get("detail") or {}).get("stop_fill_ids") or [])
    ]


def _damage(home, needle: bytes) -> tuple:
    """Put one byte that is not UTF-8 into the one journal line holding ``needle``."""
    for path in sorted((home / "journal").glob("*.jsonl")):
        lines = path.read_bytes().split(b"\n")
        hits = [i for i, line in enumerate(lines) if needle in line]
        if hits:
            (index,) = hits
            good = lines[index]
            bad = good.replace(b'"pair"', b'"p\xffir"', 1)
            assert bad != good
            lines[index] = bad
            path.write_bytes(b"\n".join(lines))
            return path, good, bad
    raise AssertionError(f"no journal line holds {needle!r}")


def _repair(damage: tuple) -> None:
    path, good, bad = damage
    path.write_bytes(path.read_bytes().replace(bad, good, 1))


def _remove(damage: tuple) -> None:
    path, _good, bad = damage
    path.write_bytes(path.read_bytes().replace(bad + b"\n", b"", 1))


def _journal_file(home, *lines: bytes):
    directory = home / "journal"
    directory.mkdir(exist_ok=True)
    path = directory / "2026-12.jsonl"
    path.write_bytes(b"".join(lines))
    return path


def _bad(line: bytes) -> bytes:
    return line.replace(b'"pair"', b'"p\xffir"', 1)


def _appender(path):
    def append(record: dict):
        with path.open("ab") as stream:
            stream.write(json.dumps(record, ensure_ascii=False).encode() + b"\n")
        return path

    return append


def _intent(kind: str, coid: str, *, observed: bool, bar: int = B) -> Obligation:
    return Obligation(
        coid=coid,
        venue=ARM.venue,
        mode=ARM.mode,
        kind=kind,
        pair=PAIR,
        qty=Decimal(4),
        pack_id=ARM.pack_id,
        pack_version="1.0.0",
        bar_ts=bar,
        last_observation="reconcile_filled" if observed else None,
        observed_status="partial" if observed else None,
        observed_qty=Decimal(1) if observed else None,
    )


def _total(home, coid: str, field: str) -> Decimal:
    return sum(
        (
            Decimal(r["detail"][field])
            for r in journal.read_records_lenient(home)
            if (r.get("detail") or {}).get("resolved_coid") == coid
        ),
        Decimal(0),
    )


# ---- end to end: an offline paper plan through the real tick -------------------


def _lenient_cli(monkeypatch) -> None:
    # The CLI's own pre-read decodes the journal strictly, so an unreadable
    # line stops its tick before the engine runs (PARKING). The engine's
    # handling of that line is what these tests run.
    monkeypatch.setattr(kb_cli, "_read_journal_records", lambda h: list(journal.read_records_lenient(h)))


def _tick_at(home, monkeypatch, *closes: str, later: int = 0) -> None:
    """The tick ``step`` runs over the same bars, ``later`` seconds after it, without its strict read."""
    candles = fixture._cache(home, "kraken", "SUIUSD", "10", *closes)
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + (len(closes) - 1) * 3600 + later)


def _plan_lines(home) -> list[tuple]:
    """``(path, line index)`` of each readable tick record of the plan, in journal order."""
    found = []
    for path in sorted((home / "journal").glob("*.jsonl")):
        for index, line in enumerate(path.read_bytes().split(b"\n")):
            try:
                record = json.loads(line) if line.strip() else {}
            except ValueError:
                continue
            if record.get("kind") == "tick" and record.get("pack") == IDENTITY.pack_id:
                found.append((path, index))
    return found


def _damage_plan_record(home, position: int) -> tuple:
    """Put a byte that is not UTF-8 into the plan's tick record at ``position``."""
    path, index = _plan_lines(home)[position]
    lines = path.read_bytes().split(b"\n")
    good = lines[index]
    lines[index] = bad = _bad(good)
    assert bad != good
    path.write_bytes(b"\n".join(lines))
    return path, good, bad


def _lose_last_plan_record(home) -> dict:
    """Take out the plan's last tick record, as when its tick stops before the write ends."""
    path, index = _plan_lines(home)[-1]
    lines = path.read_bytes().split(b"\n")
    lost = json.loads(lines.pop(index))
    path.write_bytes(b"\n".join(lines))
    return lost


def _plan_records(home) -> list[dict]:
    return [
        r for r in journal.read_records_lenient(home) if r.get("kind") == "tick" and r.get("pack") == IDENTITY.pack_id
    ]


def _wallet_sui(home) -> Decimal:
    return Decimal(fixture._wallet(home, "kraken")["balances"].get("SUI", "0"))


def _plan_owns(home) -> Decimal:
    return project_ownership(home, IDENTITY).attributable_qty


@pytest.mark.usefixtures("fresh_keyring")
@pytest.mark.parametrize("remedy", [_repair, _remove], ids=["repaired", "removed"])
def test_a_scheduled_buy_whose_record_is_unreadable_when_its_bar_is_decided_again_counts_once(
    home, monkeypatch, remedy
):
    _lenient_cli(monkeypatch)
    arm(home, plan())
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    bought = _plan_owns(home)
    assert bought == _wallet_sui(home) > 0
    damage = _damage_plan_record(home, -1)  # the buying tick's own record

    _tick_at(home, monkeypatch, "10", later=60)  # the same bar, decided again
    again = _plan_records(home)[-1]["detail"]
    assert (again["entry_qty"], again.get("entry_coid")) == ("0", "")

    remedy(damage)
    _tick_at(home, monkeypatch, "10", "10")  # the next bar
    assert _plan_owns(home) == bought == _wallet_sui(home)


@pytest.mark.usefixtures("fresh_keyring")
@pytest.mark.parametrize("remedy", [_repair, _remove], ids=["repaired", "removed"])
def test_a_profit_sale_whose_record_is_unreadable_when_its_bar_is_decided_again_counts_once(home, monkeypatch, remedy):
    _lenient_cli(monkeypatch)
    arm(home, ladder())
    step(home, monkeypatch, "10")
    step(home, monkeypatch, "10", "9.8")
    step(home, monkeypatch, "10", "9.8", "10.3")
    assert step(home, monkeypatch, "10", "9.8", "10.3", "10.5")["ladder"]["targets_filled"] == [1]
    held = _plan_owns(home)
    assert held == _wallet_sui(home) > 0
    damage = _damage_plan_record(home, -1)  # the selling tick's own record

    _tick_at(home, monkeypatch, "10", "9.8", "10.3", "10.5", later=60)  # the same bar, decided again
    assert _plan_records(home)[-1]["detail"]["exit_qty"] == "0"

    remedy(damage)
    _tick_at(home, monkeypatch, "10", "9.8", "10.3", "10.5", "10.5")  # the next bar
    assert _plan_owns(home) == held == _wallet_sui(home)


@pytest.mark.usefixtures("fresh_keyring")
@pytest.mark.parametrize("remedy", [_repair, _remove], ids=["repaired", "removed"])
def test_a_profit_sale_waits_while_a_receipt_of_its_arm_waits_for_an_unreadable_line(home, monkeypatch, remedy):
    # Two ticks stop before their own records: the second buy's, then the
    # first profit sale's. The next tick journals the second buy from its
    # receipt, so the journal records units after the line below, but only by
    # a reconcile: nothing readable shows that the sale came after that line.
    # The first buy is the smaller, so while the line cannot be read the arm
    # owns all its stop covers, and its second target can sell.
    _lenient_cli(monkeypatch)
    pack = ladder()
    first_buy, second_buy = pack["execution"]["entries"]
    first_buy["weight_bps"], second_buy["weight_bps"] = 2000, 8000
    arm(home, pack)
    step(home, monkeypatch, "10")
    step(home, monkeypatch, "10", "9.8")
    _lose_last_plan_record(home)
    _tick_at(home, monkeypatch, "10", "9.8", "10.5")
    lost = _lose_last_plan_record(home)["detail"]
    sale = lost["installment"]
    assert sale["ladder"]["targets_filled"] == [1]
    held = _wallet_sui(home)
    # Another strategy's record, written between the first buy's record and
    # the reconcile, can no longer be read.
    path, first = _plan_lines(home)[0]
    lines = path.read_bytes().split(b"\n")
    good = json.dumps(
        {
            "kind": "tick",
            "pack": "another-strategy",
            "venue": "kraken",
            "bar_ts": B,
            "detail": {"mode": "paper", "pair": "SUIUSD", "reason": "flat"},
        }
    ).encode()
    lines.insert(first + 1, _bad(good))
    path.write_bytes(b"\n".join(lines))

    _tick_at(home, monkeypatch, "10", "9.8", "10.5", "11")  # the second target is crossed
    assert _wallet_sui(home) == held  # nothing sold: its receipt would replace the first sale's

    remedy((path, good, _bad(good)))
    _tick_at(home, monkeypatch, "10", "9.8", "10.5", "11", "11")
    receipts = [r["detail"] for r in _plan_records(home) if r["detail"].get("resolved_coid") == sale["coid"]]
    assert [d["exit_qty"] for d in receipts] == [lost["exit_qty"]]
    assert _plan_owns(home) == _wallet_sui(home)


# ---- the tick's stop debits ----------------------------------------------------


def test_a_tick_never_debits_again_a_stop_fill_whose_record_is_unreadable(home):
    fake = _armed(home)
    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    (entry,) = [c for c in fake.calls if c.method == "entry"]
    half = entry.qty / 2
    _stop_sells(fake, "F1", half, entry.coid)
    _tick(home, ARM.venue, fake, AFTER, clock=1_003_600)
    never_damaged = project_ownership(home, ARM)
    assert never_damaged.attributable_qty == entry.qty - half

    damage = _damage(home, b'"stop_fill_ids":["F1"]')
    _tick(home, ARM.venue, fake, _later(AFTER, 1), clock=1_007_200)
    assert _debits(home, "F1") == []  # the unreadable line holds its only debit

    _repair(damage)
    assert len(_debits(home, "F1")) == 1
    assert project_ownership(home, ARM) == never_damaged
    _tick(home, ARM.venue, fake, _later(AFTER, 2), clock=1_010_800)
    assert len(_debits(home, "F1")) == 1
    assert project_ownership(home, ARM).attributable_qty == never_damaged.attributable_qty


@pytest.mark.parametrize("remedy", [_repair, _remove], ids=["repaired", "removed"])
def test_a_stop_fill_held_while_an_earlier_line_is_unreadable_is_debited_once_that_line_is_read(home, remedy):
    fake = _armed(home)
    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    (entry,) = [c for c in fake.calls if c.method == "entry"]
    _tick(home, ARM.venue, fake, AFTER, clock=1_003_600)
    damage = _damage(home, b'"bar_ts":10800000')  # written after the entry: it may hold any later debit
    half = entry.qty / 2
    _stop_sells(fake, "F1", half, entry.coid)

    _tick(home, ARM.venue, fake, _later(AFTER, 1), clock=1_007_200)
    assert _debits(home, "F1") == []

    remedy(damage)
    _tick(home, ARM.venue, fake, _later(AFTER, 2), clock=1_010_800)
    assert len(_debits(home, "F1")) == 1
    ownership = project_ownership(home, ARM)
    assert (ownership.attributable_qty, ownership.ambiguous_records) == (entry.qty - half, 0)


def test_a_position_recorded_after_an_unreadable_line_keeps_its_stop_debits(home):
    fake = _armed(home)
    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    (entry,) = [c for c in fake.calls if c.method == "entry"]
    path = next(p for p in (home / "journal").glob("*.jsonl") if b'"entry_qty"' in p.read_bytes())
    path.write_bytes(b"\xff\n" + path.read_bytes())
    half = entry.qty / 2
    _stop_sells(fake, "F1", half, entry.coid)

    _tick(home, ARM.venue, fake, AFTER, clock=1_003_600)
    assert len(_debits(home, "F1")) == 1
    ownership = project_ownership(home, ARM)
    assert (ownership.attributable_qty, ownership.ambiguous_records) == (entry.qty - half, 1)


def test_a_position_credited_after_an_unreadable_line_keeps_its_stop_debits(home):
    # The entry's own record could not say what it bought; the reconcile that
    # credited it comes after the unreadable line, so the journal holds that
    # position after it.
    placed = _line(B, reason="entry", entry_coid="C", entry_qty="0")
    credited = _line(B, reason="reconciled", resolved_coid="C", entry_coid="C", entry_qty="2")
    path = _journal_file(home, placed, b"\xff\n")
    assert run._stop_fill_rows(home, ARM, [_sell("F1", "C")]) == []

    path.write_bytes(placed + b"\xff\n" + credited)
    assert run._stop_fill_rows(home, ARM, [_sell("F1", "C")]) == [{"id": "F1", "coid": "C", "qty": "1"}]


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_only_a_live_stop_fill_is_debited_while_its_orders_record_may_be_unreadable(home, mode):
    # The paper wallet keeps every fill, so one held now is still there once the
    # line is repaired. A live venue lists only its most recent fills: a held one
    # could be gone by then, its debit lost, so live debits it as before.
    identity = OwnershipIdentity(ARM.pack_id, ARM.venue, PAIR, mode)
    _journal_file(home, _line(B, mode=mode, reason="entry", entry_coid="C", entry_qty="2"), b"\xff\n")
    rows = run._stop_fill_rows(home, identity, [_sell("F1", "C")])
    assert rows == ([{"id": "F1", "coid": "C", "qty": "1"}] if mode == "live" else [])


# ---- a scheduled fill's lost receipt ------------------------------------------


def _receipt_writer(home, path, *, sale: bool = False):
    """The receipt step for a scheduled fill of 2 under coid ``C`` on bar ``B``, whose record may be lost."""
    armed = SimpleNamespace(arm_id="arm-1", pack_id=ARM.pack_id, pack_version="1.0.0", pair=PAIR, mode=ARM.mode)
    side = "sell" if sale else "buy"
    filled = Fill(id="f1", coid="C", pair=PAIR, side=side, qty=Decimal(2), price=Decimal(10), ts_ms=B)
    receipt = {"coid": "C", "bar_ms": B, **({"reason": TAKE_PROFIT} if sale else {})}
    snap = SimpleNamespace(installments={"arm-1": receipt}, recent_fills=[filled])

    def journal_receipt() -> bool:
        return run._journal_unrecorded_installment(
            home, _appender(path), now=5, venue=ARM.venue, armed=armed, identity=ARM, snap=snap
        )

    return journal_receipt


@pytest.mark.parametrize("its_record", [True, False], ids=["its-record", "another-record"])
def test_a_scheduled_buy_receipt_waits_while_a_line_is_unreadable_and_counts_once(home, its_record):
    good = _line(B, reason="entry", entry_qty="2", entry_coid="C") if its_record else _line(B - H, reason="flat")
    path = _journal_file(home, _bad(good))
    journal_receipt = _receipt_writer(home, path)

    assert journal_receipt() is False
    assert path.read_bytes() == _bad(good)

    path.write_bytes(good)
    assert journal_receipt() is not its_record
    assert journal_receipt() is False
    assert project_ownership(home, ARM).attributable_qty == 2


@pytest.mark.parametrize("remedy", ["repaired", "removed"])
@pytest.mark.parametrize("sale", [False, True], ids=["buy", "profit-sale"])
def test_a_receipt_whose_bar_is_decided_again_while_its_record_is_unreadable_counts_once(home, sale, remedy):
    held = _line(B - H, reason="entry", entry_coid="E", entry_qty="5")
    field = "exit_qty" if sale else "entry_qty"
    own = _line(B, reason="exit" if sale else "entry", **{field: "2"}, **({} if sale else {"entry_coid": "C"}))
    again = _line(B, reason="flat")  # the bar decided again: it records neither the fill nor its coid
    path = _journal_file(home, held, _bad(own))
    journal_receipt = _receipt_writer(home, path, sale=sale)

    assert journal_receipt() is False  # the receipt step runs first
    path.write_bytes(path.read_bytes() + again)
    assert journal_receipt() is False

    path.write_bytes(path.read_bytes().replace(_bad(own), own if remedy == "repaired" else b"", 1))
    assert journal_receipt() is (remedy == "removed")
    assert journal_receipt() is False
    assert project_ownership(home, ARM).attributable_qty == (3 if sale else 7)


def test_a_receipt_of_a_bar_after_one_decided_since_the_unreadable_line_is_journaled_once(home):
    # A tick decided an earlier bar after the line, so the receipt's order came
    # later: the line holds none of its records.
    line = _line(B - 2 * H, reason="flat")
    path = _journal_file(home, _bad(line), _line(B - H, reason="flat"))
    journal_receipt = _receipt_writer(home, path)

    assert journal_receipt() is True
    assert journal_receipt() is False
    path.write_bytes(path.read_bytes().replace(_bad(line), line, 1))
    assert journal_receipt() is False
    assert project_ownership(home, ARM).attributable_qty == 2


# ---- the reconcile of an intent -----------------------------------------------


@pytest.mark.parametrize("kind", ["entry", "exit"])
@pytest.mark.parametrize("later", [False, True], ids=["last-record", "earlier-record"])
def test_an_intent_is_not_accounted_again_while_its_record_is_unreadable(home, kind, later):
    field = f"{kind}_qty"
    named = {"entry_coid": "X"} if kind == "entry" else {}
    placed = _line(B, reason=kind, **named, **{field: "0"})  # the order's own tick record: outcome unknown
    first = _line(B, reason="reconciled", resolved_coid="X", **named, **{field: "1"})
    second = _line(B, reason="reconciled", resolved_coid="X", **named, **{field: "0.5"})
    lines = [placed, first, *([second] if later else [])]
    path = _journal_file(home, placed, _bad(first), *lines[2:])
    damaged = path.read_bytes()
    intent = _intent(kind, "X", observed=True)
    outcome = OrderOutcome(status="partial", filled_qty=Decimal(2), authoritative=True)

    def account() -> bool:
        return run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7)

    assert account() is False
    assert path.read_bytes() == damaged

    path.write_bytes(b"".join(lines))
    assert account() is True
    assert account() is True
    assert _total(home, "X", field) == 2


@pytest.mark.parametrize("remedy", ["repaired", "removed"])
@pytest.mark.parametrize("kind", ["entry", "exit"])
def test_an_order_its_tick_never_recorded_is_accounted_once_after_its_unreadable_reconcile(home, kind, remedy):
    # The placing tick stopped between the send and its own record. The next
    # tick journaled part of the order, a record that can no longer be read,
    # and decided the order's bar again. That bar's record follows the line,
    # but it was written after the order, so it shows nothing.
    field = f"{kind}_qty"
    named = {"entry_coid": "X"} if kind == "entry" else {}
    first = _line(B, reason="reconciled", resolved_coid="X", **named, **{field: "1"})
    again = _line(B, reason="flat")
    path = _journal_file(home, _bad(first), again)
    intent = _intent(kind, "X", observed=True)
    outcome = OrderOutcome(status="filled", filled_qty=Decimal(2), authoritative=True)

    def account() -> bool:
        return run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7)

    assert account() is False
    assert path.read_bytes() == _bad(first) + again

    path.write_bytes((first if remedy == "repaired" else b"") + again)
    assert account() is True
    assert account() is True
    assert _total(home, "X", field) == 2


@pytest.mark.parametrize(
    "after",
    [
        _line(B, reason="reconciled", resolved_coid="X", entry_coid="X", entry_qty="0.5"),
        _line(B - H, reason="reconciled", resolved_coid="W", entry_coid="W", entry_qty="1"),
        _line(B - H, reason="close", close_coid="C", entry_qty="0", exit_qty="1"),
        _line(0, reason="no_candles"),
    ],
    ids=["its-own-reconcile", "an-earlier-bars-reconcile", "a-close", "a-tick-of-no-bar"],
)
def test_a_reconcile_a_close_or_a_tick_of_no_bar_does_not_show_an_order_came_after_an_unreadable_line(home, after):
    first = _line(B, reason="reconciled", resolved_coid="X", entry_coid="X", entry_qty="1")
    path = _journal_file(home, _bad(first), after)
    intent = _intent("entry", "X", observed=True)
    outcome = OrderOutcome(status="filled", filled_qty=Decimal(2), authoritative=True)

    def account() -> bool:
        return run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7)

    assert account() is False
    path.write_bytes(first + after)
    assert account() is True
    assert _total(home, "X", "entry_qty") == 2


def test_an_order_named_before_an_unreadable_line_waits_even_when_a_tick_decides_an_earlier_bar_after_it(home):
    placed = _line(B, reason="entry", entry_coid="X", entry_qty="0")
    first = _line(B, reason="reconciled", resolved_coid="X", entry_coid="X", entry_qty="1")
    back = _line(B - H, reason="flat")  # a tick whose candles went back to a bar never decided
    path = _journal_file(home, placed, _bad(first), back)
    intent = _intent("entry", "X", observed=True)
    outcome = OrderOutcome(status="filled", filled_qty=Decimal(2), authoritative=True)

    def account() -> bool:
        return run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7)

    assert account() is False
    path.write_bytes(placed + first + back)
    assert account() is True
    assert _total(home, "X", "entry_qty") == 2


@pytest.mark.parametrize("shown_by", ["its-own-record", "an-earlier-bar"])
def test_an_intent_placed_after_an_unreadable_line_is_accounted_as_before(home, shown_by):
    if shown_by == "its-own-record":  # the placing tick's record names the entry
        kind, lines = "entry", [_line(B, reason="entry", entry_coid="X", entry_qty="0")]
    else:  # a live exit's record names no order, but a tick decided an earlier bar after the line
        kind, lines = "exit", [_line(B - H, reason="flat"), _line(B, reason="exit", exit_qty="0")]
    field = f"{kind}_qty"
    named = {"entry_coid": "X"} if kind == "entry" else {}
    first = _line(B, reason="reconciled", resolved_coid="X", **named, **{field: "1"})
    path = _journal_file(home, b"\xff\n", *lines, first)
    outcome = OrderOutcome(status="partial", filled_qty=Decimal(2), authoritative=True)
    intent = _intent(kind, "X", observed=True)
    assert run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7) is True
    assert _total(home, "X", field) == 2


@pytest.mark.parametrize("observed", [False, True], ids=["never-looked-up", "looked-up"])
def test_an_intent_waits_until_a_readable_record_shows_it_came_after_the_line(home, observed):
    # A lookup is no evidence either way: a scheduled fill's receipt and an
    # operator's resolve journal an order without one.
    path = _journal_file(home, b"\xff\n", _line(B, reason="exit", exit_qty="0"))
    outcome = OrderOutcome(status="filled", filled_qty=Decimal(2), authoritative=True)
    intent = _intent("exit", "X", observed=observed)

    def account() -> bool:
        return run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7)

    assert account() is False
    assert _total(home, "X", "exit_qty") == 0

    path.write_bytes(path.read_bytes().replace(b"\xff\n", b"\xff\n" + _line(B - H, reason="flat"), 1))
    assert account() is True
    assert _total(home, "X", "exit_qty") == 2


def test_an_intent_already_accounted_settles_while_a_line_is_unreadable(home):
    placed = _line(B, reason="entry", entry_coid="X", entry_qty="0")
    accounted = _line(B, reason="reconciled", resolved_coid="X", entry_coid="X", entry_qty="2")
    path = _journal_file(home, placed, accounted, b"\xff\n")
    outcome = OrderOutcome(status="filled", filled_qty=Decimal(2), authoritative=True)
    intent = _intent("entry", "X", observed=True)
    assert run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7) is True
    assert path.read_bytes() == placed + accounted + b"\xff\n"


@pytest.mark.parametrize("remedy", ["repaired", "removed"])
@pytest.mark.parametrize("later", [False, True], ids=["last-record", "earlier-record"])
def test_a_repaired_stop_fill_is_not_debited_again_while_its_record_is_unreadable(home, later, remedy):
    placed = _line(B, reason="flat")  # the tick that re-placed the stop and lost its reply
    first = _line(B, reason="reconciled", resolved_coid="S", entry_coid="S", stop_qty="1", stop_fill_ids=["F1"])
    second = _line(B, reason="reconciled", resolved_coid="S", entry_coid="S", stop_qty="1", stop_fill_ids=["F2"])
    lines = [placed, first, *([second] if later else [])]
    path = _journal_file(home, placed, _bad(first), *lines[2:])
    damaged = path.read_bytes()
    fills = [_sell("F1", "S"), *([_sell("F2", "S")] if later else [])]
    outcome = OrderOutcome(status="partial", filled_qty=Decimal(len(fills)), authoritative=True)
    intent = _intent("stop", "S", observed=True)

    def account() -> bool:
        return run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7, fills=fills)

    assert account() is False
    assert run._stop_fill_rows(home, ARM, fills) == []  # nor does the tick debit it
    assert path.read_bytes() == damaged

    path.write_bytes(b"".join(line for line in lines if remedy == "repaired" or line is not first))
    assert account() is True
    assert [len(_debits(home, f.id)) for f in fills] == [1] * len(fills)
    assert stop_fill_explained(home, ARM)["S"] == outcome.filled_qty


def test_a_repaired_stop_with_nothing_new_to_debit_settles_while_a_line_is_unreadable(home):
    first = _line(B, reason="reconciled", resolved_coid="S", entry_coid="S", stop_qty="1", stop_fill_ids=["F1"])
    path = _journal_file(home, first, b"\xff\n")
    fills = [_sell("F1", "S")]
    outcome = OrderOutcome(status="filled", filled_qty=Decimal(1), authoritative=True)
    intent = _intent("stop", "S", observed=True)
    accounted = run._account_intent(home, intent, outcome, venue=ARM.venue, journal=_appender(path), now=7, fills=fills)
    assert accounted is True
    assert path.read_bytes() == first + b"\xff\n"


# ---- an operator resolve ------------------------------------------------------


def test_an_operator_resolve_that_could_count_an_order_twice_waits_for_the_journal(home):
    placed = _line(B, reason="exit", exit_qty="0")
    first = _line(B, reason="reconciled", resolved_coid="X", exit_qty="1")
    path = _journal_file(home, placed, _bad(first))
    damaged = path.read_bytes()
    intent = _intent("exit", "X", observed=True)

    refused = run._settle_by_operator(home, intent, outcome="executed", asserted=Decimal(2), now=9)
    assert (refused.code, refused.ok, refused.effect) == ("journal_unreadable", False, "refused")
    assert "Nothing changed" in refused.message
    assert path.read_bytes() == damaged
    assert not (home / "ops.sqlite").exists()  # no assertion, no resolution

    path.write_bytes(placed + first)
    resolved = run._settle_by_operator(home, intent, outcome="executed", asserted=Decimal(2), now=9)
    assert (resolved.code, resolved.filled_qty) == ("order_resolved", Decimal(2))
    assert _total(home, "X", "exit_qty") == 2


@pytest.mark.parametrize("shown", [True, False], ids=["an-earlier-bar-after-the-line", "nothing-after-the-line"])
def test_an_operator_resolve_goes_ahead_only_once_its_order_is_shown_to_follow_an_unreadable_line(home, shown):
    placed = _line(B, reason="exit", exit_qty="0")
    first = _line(B, reason="reconciled", resolved_coid="X", exit_qty="1")
    path = _journal_file(home, b"\xff\n", *([_line(B - H, reason="flat")] if shown else []), placed, first)
    intent = _intent("exit", "X", observed=True)
    resolved = run._settle_by_operator(home, intent, outcome="executed", asserted=Decimal(2), now=9)
    assert resolved.code == ("order_resolved" if shown else "journal_unreadable")
    assert _total(home, "X", "exit_qty") == (2 if shown else 1)

    if not shown:
        path.write_bytes(placed + first)  # the line is gone
        assert run._settle_by_operator(home, intent, outcome="executed", asserted=Decimal(2), now=9).ok
        assert _total(home, "X", "exit_qty") == 2


@pytest.mark.parametrize(
    "outcome, journaled",
    [("not_executed", []), ("executed", [_line(B, reason="reconciled", resolved_coid="X", exit_qty="1")])],
    ids=["not-executed", "nothing-left"],
)
def test_an_operator_resolve_with_nothing_to_journal_goes_ahead_while_a_line_is_unreadable(home, outcome, journaled):
    path = _journal_file(home, b"\xff\n", *journaled)
    intent = _intent("exit", "X", observed=True)
    asserted = Decimal(1) if outcome == "executed" else None
    resolved = run._settle_by_operator(home, intent, outcome=outcome, asserted=asserted, now=9)
    assert (resolved.code, resolved.outcome) == ("order_resolved", "filled" if journaled else "absent")
    assert path.read_bytes() == b"\xff\n" + b"".join(journaled)  # nothing journaled


def test_a_stop_hold_resolve_waits_while_a_line_may_hold_its_stops_records(home):
    # The stop's first record explained all it had executed when the hold was
    # taken (the hold's ``explained``); a fill of it was debited since. That
    # first record then became unreadable, after the hold. The bar decided
    # after it shows the hold came later; nothing shows the stop did.
    explained = _line(B, reason="reconciled", resolved_coid="S", entry_coid="S", stop_qty="1", stop_fill_ids=["F0"])
    decided = _line(B, reason="flat")
    held = _line(B + H, reason="flat")  # the tick that took the hold
    since = _line(
        B + 2 * H,
        reason="flat",
        stop_qty="0.5",
        stop_fill_ids=["F2"],
        stop_fills=[{"id": "F2", "coid": "S", "qty": "0.5"}],
    )
    body = {
        "kind": run.UNLISTED_STOP_KIND,
        "pair": PAIR,
        "qty": "1",
        "order_coid": "S",
        "order_ids": [],
        "explained": "1",
        "pack_id": ARM.pack_id,
        "pack_version": "1.0.0",
        "bar_ts": B + H,
    }
    Outbox(OperationalStore(home / "ops.sqlite"))._commit(
        "HOLD", json.dumps(body, separators=(",", ":"), sort_keys=True), mode=ARM.mode, venue=ARM.venue
    )
    path = _journal_file(home, _bad(explained), decided, held, since)
    damaged = path.read_bytes()
    (intent,) = [o for o in read_obligations(home).unresolved if o.coid == "HOLD"]

    refused = run._settle_by_operator(home, intent, outcome="executed", asserted=Decimal(1), now=9)
    assert refused.code == "journal_unreadable"
    assert path.read_bytes() == damaged
    assert [o.coid for o in read_obligations(home).unresolved] == ["HOLD"]

    path.write_bytes(explained + decided + held + since)
    resolved = run._settle_by_operator(home, intent, outcome="executed", asserted=Decimal(1), now=9)
    assert resolved.code == "order_resolved"
    assert _total(home, "HOLD", "stop_qty") == Decimal("0.5")


# ---- Close --------------------------------------------------------------------


def test_close_refuses_while_a_line_is_unreadable_and_writes_nothing(home):
    fake = _armed(home)
    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    path = next(p for p in (home / "journal").glob("*.jsonl") if b'"entry_qty"' in p.read_bytes())
    path.write_bytes(path.read_bytes() + b"\xff\n")
    before = path.read_bytes()
    fake.calls.clear()
    result = run.close_position(
        venue=ARM.venue,
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _arms: (fake, lambda *_: EXIT_BARS),
        home=home,
        clock=lambda: 1_003_600,
    )
    assert result.code == "ownership_ambiguous"
    assert fake.calls == []
    assert path.read_bytes() == before


# ---- paths that hold no record ------------------------------------------------


def test_a_folder_named_like_a_journal_month_is_skipped_not_lost_evidence(home, monkeypatch):
    fake = _armed(home)
    folder = home / "journal" / "2023-10.jsonl"
    folder.mkdir(parents=True)
    real_open = type(folder).open

    def open_as_on_windows(self, *args, **kwargs):
        if self == folder:
            raise PermissionError(13, "Permission denied", str(self))  # what opening a directory raises there
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(type(folder), "open", open_as_on_windows)
    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    (entry,) = [c for c in fake.calls if c.method == "entry"]  # it buys as it does without the folder
    with_folder = (project_ownership(home, ARM), project_capital_commitments(home))
    assert with_folder[0].attributable_qty == entry.qty and not with_folder[0].ambiguous
    assert run._already_journaled(
        home, ARM.pack_id, ENTRY_BARS[-1].ts_ms, venue=ARM.venue, pair=PAIR, require_readable=True
    )

    folder.rmdir()
    assert (project_ownership(home, ARM), project_capital_commitments(home)) == with_folder


def test_a_journal_file_gone_before_it_is_opened_is_skipped_not_lost_evidence(home, monkeypatch):
    before = _journal_file(home, _line(1, entry_qty="7"))
    gone = before.with_name("2026-12b.jsonl")
    gone.write_bytes(_line(2, exit_qty="9"))
    (home / "journal" / "2026-12c.jsonl").write_bytes(_line(3, entry_qty="4"))
    real_open = type(gone).open

    def deleted_after_the_listing(self, *args, **kwargs):
        if self == gone and self.exists():
            self.unlink()
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(type(gone), "open", deleted_after_the_listing)
    ownership = project_ownership(home, ARM)
    assert (ownership.attributable_qty, ownership.ambiguous_records) == (11, 0)
    assert not gone.exists()


def test_a_journal_file_that_cannot_be_opened_stays_one_unreadable_record_at_its_place(home, monkeypatch):
    before = _journal_file(home, _line(1, entry_qty="7"))
    refused = before.with_name("2026-12b.jsonl")
    refused.write_bytes(_line(2, exit_qty="1"))
    (home / "journal" / "2026-12c.jsonl").write_bytes(_line(3, entry_qty="4"))
    real_open = type(refused).open

    def no_permission(self, *args, **kwargs):
        if self == refused:
            raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(type(refused), "open", no_permission)
    ownership = project_ownership(home, ARM)
    assert (ownership.attributable_qty, ownership.ambiguous_records) == (4, 1)
