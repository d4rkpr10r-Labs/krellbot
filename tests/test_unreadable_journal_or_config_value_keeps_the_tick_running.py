"""One unreadable file never stops the tick.

* A journal file that is not UTF-8 is skipped and counted as ambiguous by
  ``run/reconcile``: every run's projection drops to zero at its place in
  journal order, so the tick holds new entries and the capital read names the
  runs ``ownership_unknown``, not ``capital_unavailable``. Records in later
  files still count, so exits and stop repair act on what they show.
* An armed record whose ``cap``, ``stop``, ``starting_cash`` or ``owned_qty``
  is not a number (``NaN`` included) is quarantined by ``config.load_config``:
  every other record loads and ticks, a save writes the quarantined record
  back unchanged, and Operations lists a critical ``config_record_unreadable``
  alert until the file is fixed.

Paper venue on fixture candles, isolated ``KRELLBOT_HOME``, no network and no
keys. The candles are fixtures, not market data, and nothing here describes
performance.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot import run
from krellbot.application import alerts as kb_alerts
from krellbot.application.paper import PaperService
from krellbot.pack.model import Candle
from krellbot.run import reconcile
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.base import PairRules
from krellbot.venues.paper import PaperVenue
from tests.test_paper_capital_commitments_preview import _capital, _entry, _seed_wallet, _write_config

pytestmark = pytest.mark.usefixtures("fresh_keyring")

H = 3_600_000
T0 = 1_800_000_000_000
VENUE = "kraken"
PAIRS = ("SUIUSD", "ADAUSD")
RULES = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal("0.5"), lot_decimals=5, price_decimals=4)
# Not UTF-8: a lone continuation byte and a truncated sequence, around a record.
NOT_UTF8 = b'\xff\xfe{"kind": "tick", "pack": "x"}\n\xc3\n'
# A month file that sorts before every file the tick writes.
EARLY_FILE = "2000-01.jsonl"
AMOUNT_FIELDS = ("cap", "stop", "starting_cash", "owned_qty")
NOT_NUMBERS = ("abc", "NaN")


def _candle(i: int, close: str, *, low: str | None = None) -> Candle:
    c = Decimal(close)
    return Candle(
        ts_ms=T0 + i * H,
        open=c,
        high=c + Decimal("0.1"),
        low=Decimal(low) if low is not None else c - Decimal("0.1"),
        close=c,
        volume=Decimal(100),
    )


# close crosses above sma2 on bar 2 (entry), holds on bar 3, crosses below on
# bar 4 (exit) and above again on bar 5 (entry). No bar's low reaches the 10%
# stop, so only the exit rule sells.
CROSS = [
    _candle(0, "10"),
    _candle(1, "9"),
    _candle(2, "10"),
    _candle(3, "10.5"),
    _candle(4, "9.5", low="9.5"),
    _candle(5, "10.2"),
]
ENTRY, HOLD, EXIT, REENTRY = 3, 4, 5, 6


def _pack(pack_id: str, pair: str) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "SMA cross",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 40, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": VENUE, "pair": pair}],
    }


class _Feed:
    """The tick's candle reader over the first ``n`` bars, and its clock."""

    def __init__(self) -> None:
        self.n = ENTRY

    def read(self, _venue: str, _pair: str) -> list[Candle]:
        return list(CROSS[: self.n])

    def now(self) -> float:
        return CROSS[self.n - 1].ts_ms / 1000 + 3600


def _arm(home: Path, pack_id: str, pair: str) -> None:
    root = home / "packs"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{pack_id}.json"
    path.write_text(json.dumps(_pack(pack_id, pair)), encoding="utf-8")
    assert run.arm_pack(path, venue=VENUE, mode="paper", paper_balance=Decimal(1000), home=home) == 0


def _arm_both(home: Path) -> None:
    for pair in PAIRS:
        _arm(home, f"sma-{pair.lower()}", pair)


def _venue(home: Path, feed: _Feed) -> PaperVenue:
    return PaperVenue(
        VENUE,
        rules_provider=lambda _pair: RULES,
        candle_reader=feed.read,
        home=home,
        starting_cash=Decimal(1000),
        clock=feed.now,
    )


def _readable_ticks(home: Path) -> list[dict]:
    records: list[dict] = []
    for path in sorted((home / "journal").glob("*.jsonl")):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        records.extend(json.loads(line) for line in text.splitlines() if line.strip())
    return [r for r in records if r.get("kind") == "tick"]


def _tick(home: Path, venue: PaperVenue, feed: _Feed, bars: int) -> dict[str, dict]:
    """Tick on the first ``bars`` bars; returns this bar's detail for each pack."""
    feed.n = bars
    assert run.tick(venue=VENUE, venue_obj=venue, reader=feed.read, clock=feed.now, home=home) == 0
    bar_ts = T0 + (bars - 1) * H
    return {r["pack"]: r["detail"] for r in _readable_ticks(home) if r.get("bar_ts") == bar_ts}


def _write_unreadable(home: Path, name: str = EARLY_FILE) -> None:
    journal = home / "journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / name).write_bytes(NOT_UTF8)


def _identity(pack_id: str, pair: str) -> OwnershipIdentity:
    return OwnershipIdentity(pack_id=pack_id, venue=VENUE, pair=pair, mode="paper")


def _raw_armed(home: Path) -> list[dict]:
    return json.loads(kb_config.config_path(home).read_text(encoding="utf-8"))["armed"]


def _broken(field: str, value: str) -> dict:
    """A raw armed record for another pair whose ``field`` is ``value``."""
    return _entry("broken-run", venue=VENUE, pair="XBTUSD", **{field: value})


def _insert_raw(home: Path, record: dict, at: int = 1) -> None:
    body = json.loads(kb_config.config_path(home).read_text(encoding="utf-8"))
    body["armed"].insert(at, record)
    kb_config.config_path(home).write_text(json.dumps(body, sort_keys=True) + "\n", encoding="utf-8")


# ---- a journal file that is not UTF-8 ------------------------------------------


def _seed_entry_record(home: Path, name: str, *, pack_id: str = "sui-run", qty: str = "2") -> None:
    journal = home / "journal"
    journal.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": 1,
        "kind": "tick",
        "venue": VENUE,
        "pack": pack_id,
        "bar_ts": 0,
        "detail": {"pair": "SUIUSD", "mode": "paper", "entry_qty": qty, "owned_qty_after": qty},
    }
    (journal / name).write_text(json.dumps(record) + "\n", encoding="utf-8")


def test_a_journal_file_that_is_not_utf8_is_skipped_and_never_raises(home: Path) -> None:
    _write_unreadable(home, "2026-02.jsonl")
    _seed_entry_record(home, "2026-03.jsonl")

    records = list(reconcile._tick_records(home))
    assert [r["pack"] for r in records] == ["sui-run"]
    assert reconcile.stop_fill_history(home, _identity("sui-run", "SUIUSD")) == (set(), set())


def test_an_unreadable_file_before_the_records_counts_as_ambiguous_and_later_records_still_count(home: Path) -> None:
    _write_unreadable(home, "2026-02.jsonl")
    _seed_entry_record(home, "2026-03.jsonl")

    projection = project_ownership(home, _identity("sui-run", "SUIUSD"))

    assert projection.ambiguous
    assert projection.attributable_qty == Decimal(2)


def test_an_unreadable_file_after_the_records_drops_the_bound_to_zero(home: Path) -> None:
    _seed_entry_record(home, "2026-03.jsonl")
    _write_unreadable(home, "2026-04.jsonl")

    projection = project_ownership(home, _identity("sui-run", "SUIUSD"))

    # It may hold this run's sale: nothing past it can be shown to be owned.
    assert projection.ambiguous
    assert projection.attributable_qty == Decimal(0)


def test_an_unreadable_file_makes_every_run_ambiguous_whoever_wrote_it(home: Path) -> None:
    _write_unreadable(home)

    for pack_id, pair in (("sui-run", "SUIUSD"), ("ada-run", "ADAUSD")):
        assert project_ownership(home, _identity(pack_id, pair)).ambiguous


def test_the_capital_read_names_the_runs_ownership_unknown_not_capital_unavailable(home: Path) -> None:
    _write_config(
        home,
        _entry("eth-run", venue="coinbase", pair="ETH-USD", cap="30"),
        _entry("btc-run", venue="coinbase", pair="BTC-USD", cap="20"),
    )
    _seed_wallet(home, "coinbase", {"USD": "1000"})
    _write_unreadable(home)

    body = _capital(home)

    assert [(a["pack_id"], a["next_buy"]) for a in body["arms"]] == [
        ("eth-run", "ownership_unknown"),
        ("btc-run", "ownership_unknown"),
    ]
    (wallet,) = body["wallets"]
    assert wallet["state"] == "ok"
    assert wallet["counted"] == []


def test_a_tick_beside_an_unreadable_journal_file_holds_entries_and_still_repairs_and_exits(home: Path) -> None:
    _arm_both(home)
    feed = _Feed()
    venue = _venue(home, feed)
    entered = _tick(home, venue, feed, ENTRY)
    held = {pair: venue.owned_qty(pair) for pair in PAIRS}
    assert all(qty > 0 for qty in held.values()), entered

    _write_unreadable(home)
    for pair in PAIRS:
        venue.cancel_stops(pair)

    # The stops are gone at the venue: the tick re-places each for what the journal shows.
    details = _tick(home, venue, feed, HOLD)
    for pair in PAIRS:
        detail = details[f"sma-{pair.lower()}"]
        assert detail["intent_refused"] == run.OWNERSHIP_AMBIGUOUS
        assert detail["ensure_stop_failed"] is False
        assert [o.qty for o in venue.snapshot().open_orders if o.pair == pair and o.stop_price is not None] == [
            held[pair]
        ]

    # The exit rule still sells everything each run owns.
    details = _tick(home, venue, feed, EXIT)
    for pair in PAIRS:
        assert details[f"sma-{pair.lower()}"]["reason"] == "exit"
        assert Decimal(details[f"sma-{pair.lower()}"]["exit_qty"]) == held[pair]
        assert venue.owned_qty(pair) == 0

    # New entries stay held while the file cannot be read.
    details = _tick(home, venue, feed, REENTRY)
    for pair in PAIRS:
        assert Decimal(details[f"sma-{pair.lower()}"]["entry_qty"]) == 0
        assert venue.owned_qty(pair) == 0
    assert (home / "journal" / EARLY_FILE).read_bytes() == NOT_UTF8


# ---- an armed record whose amount is not a number ----------------------------------


@pytest.mark.parametrize("value", NOT_NUMBERS)
@pytest.mark.parametrize("field", AMOUNT_FIELDS)
def test_an_armed_record_whose_amount_is_not_a_number_is_quarantined_and_the_rest_load(
    home: Path, field: str, value: str
) -> None:
    bad = _broken(field, value)
    _write_config(
        home,
        _entry("eth-run", venue="coinbase", pair="ETH-USD"),
        bad,
        _entry("btc-run", venue="coinbase", pair="BTC-USD"),
    )

    config = kb_config.load_config(home)

    assert [a.pack_id for a in config.armed] == ["eth-run", "btc-run"]
    assert config.unread == [bad]


@pytest.mark.parametrize("field", AMOUNT_FIELDS)
def test_a_save_writes_the_quarantined_record_back_unchanged(home: Path, field: str) -> None:
    bad = _broken(field, "abc")
    _write_config(home, _entry("eth-run", venue="coinbase", pair="ETH-USD"), bad)

    config = kb_config.load_config(home)
    config.armed[0].owned_qty = Decimal("0.5")
    kb_config.save_config(home, config)

    raw = _raw_armed(home)
    assert [r["pack_id"] for r in raw] == ["eth-run", "broken-run"]
    assert raw[1] == bad
    assert raw[0]["owned_qty"] == "0.5"
    reloaded = kb_config.load_config(home)
    assert [a.pack_id for a in reloaded.armed] == ["eth-run"]
    assert reloaded.unread == [bad]


def test_a_readable_record_with_no_cash_still_loads(home: Path) -> None:
    _write_config(home, _entry("eth-run", venue="coinbase", pair="ETH-USD", cash=None))

    config = kb_config.load_config(home)

    assert [a.pack_id for a in config.armed] == ["eth-run"]
    assert config.armed[0].starting_cash is None
    assert config.unread == []


@pytest.mark.parametrize("value", NOT_NUMBERS)
def test_a_quarantined_record_raises_a_critical_alert_until_the_file_is_fixed(home: Path, value: str) -> None:
    good = _entry("eth-run", venue="coinbase", pair="ETH-USD")
    bad = _broken("cap", value)
    _write_config(home, good, bad)
    now = 1_772_480_000

    alerts = [a for a in kb_alerts.collect(home, now=now) if a.kind == kb_alerts.KIND_CONFIG_RECORD_UNREADABLE]

    assert [(a.severity, a.code, a.venue, a.pair, a.count) for a in alerts] == [
        ("critical", "config_record_unreadable", VENUE, "XBTUSD", 1)
    ]
    (alert,) = alerts
    assert alert.first_ts == bad["armed_at_ts"]
    assert alert.acknowledged is False

    # An ack holds across later reads: the record is still the same occurrence.
    kb_alerts.acknowledge(home, alert.id, now=now + 1)
    (later,) = [a for a in kb_alerts.collect(home, now=now + 600) if a.id == alert.id]
    assert later.acknowledged is True

    # The file is fixed: the alert clears.
    _write_config(home, good)
    assert [a for a in kb_alerts.collect(home, now=now + 1200) if a.id == alert.id] == []


def test_a_quarantined_record_that_names_no_venue_or_pair_still_raises_its_alert(home: Path) -> None:
    _write_config(home, {"pack_id": "broken-run", "venue": 7, "cap": "abc"})

    (alert,) = [a for a in kb_alerts.collect(home, now=100) if a.kind == kb_alerts.KIND_CONFIG_RECORD_UNREADABLE]

    assert (alert.venue, alert.pair, alert.severity) == (None, None, "critical")


@pytest.mark.parametrize("value", NOT_NUMBERS)
@pytest.mark.parametrize("field", AMOUNT_FIELDS)
def test_a_tick_runs_entries_exits_and_stop_repair_for_every_readable_arm_beside_a_quarantined_one(
    home: Path, field: str, value: str
) -> None:
    _arm_both(home)
    bad = _broken(field, value)
    _insert_raw(home, bad)
    feed = _Feed()
    venue = _venue(home, feed)

    details = _tick(home, venue, feed, ENTRY)
    assert set(details) == {f"sma-{pair.lower()}" for pair in PAIRS}
    held = {pair: venue.owned_qty(pair) for pair in PAIRS}
    assert all(qty > 0 for qty in held.values()), details

    for pair in PAIRS:
        venue.cancel_stops(pair)
    details = _tick(home, venue, feed, HOLD)
    for pair in PAIRS:
        assert details[f"sma-{pair.lower()}"]["ensure_stop_failed"] is False
        assert [o.qty for o in venue.snapshot().open_orders if o.pair == pair and o.stop_price is not None] == [
            held[pair]
        ]

    details = _tick(home, venue, feed, EXIT)
    for pair in PAIRS:
        assert Decimal(details[f"sma-{pair.lower()}"]["exit_qty"]) == held[pair]
        assert venue.owned_qty(pair) == 0

    # The tick saved the config around it: the quarantined record is still there, unchanged.
    raw = _raw_armed(home)
    assert [r for r in raw if r.get("pack_id") == "broken-run"] == [bad]
    assert [a.pack_id for a in kb_config.load_config(home).armed] == [f"sma-{pair.lower()}" for pair in PAIRS]
    assert [a.kind for a in kb_alerts.collect(home, now=int(feed.now())) if a.pair == "XBTUSD"] == [
        kb_alerts.KIND_CONFIG_RECORD_UNREADABLE
    ]


@pytest.mark.parametrize("value", NOT_NUMBERS)
def test_a_new_arm_beside_a_quarantined_record_is_checked_and_saved(home: Path, value: str) -> None:
    _arm(home, "sma-suiusd", "SUIUSD")
    bad = _broken("cap", value)
    _insert_raw(home, bad)
    path = home / "packs" / "sma-adausd.json"
    path.write_text(json.dumps(_pack("sma-adausd", "ADAUSD")), encoding="utf-8")

    result = PaperService(home=home).arm(path, venue=VENUE, mode="paper", paper_balance=Decimal(1000))

    assert result.code == "armed"
    assert [a.pack_id for a in kb_config.load_config(home).armed] == ["sma-suiusd", "sma-adausd"]
    assert [r for r in _raw_armed(home) if r.get("pack_id") == "broken-run"] == [bad]
