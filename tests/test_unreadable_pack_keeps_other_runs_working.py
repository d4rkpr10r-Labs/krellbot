"""A damaged installed pack must not stop other paper runs or the workstation.

Unnumbered arms still read the installed file. Exercise that path with an
in-memory venue, fixture candles and the authenticated in-process API.
"""

from __future__ import annotations

import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_kraken import FakeKrakenTransport

from krellbot import cli, config, run
from krellbot.application import alerts
from tests import test_broken_license_cache_keeps_exits_and_free_packs as fake
from tests import test_close_position_sells_only_owned_qty as positions
from tests.test_community_pack_paper_arm import _auth, _bootstrap, _get
from tests.test_ns06_api import _build_app

BAD = "bad-first"
GOOD = "healthy"
BAD_PAIR = "ADAUSD"
GOOD_PAIR = "SUIUSD"
RELATIVE = "packs/bad-first.json"
KIND = "pack_file_skipped"
BAD_BYTES = b'{"private":"private-pack-note-\xff"}'
STAMP = 1_700_000_000


def _damage(path: Path, data: bytes = BAD_BYTES) -> None:
    path.write_bytes(data)
    os.utime(path, (STAMP, STAMP))


@pytest.fixture
def damaged(home: Path) -> bytes:
    arms = [
        positions._armed(home, venue=fake.VENUE, pair=pair, mode="paper", pack=pack)
        for pack, pair in [(BAD, BAD_PAIR), (GOOD, GOOD_PAIR)]
    ]
    for arm in arms:
        arm.pack_sha256 = hashlib.sha256(Path(arm.pack_path).read_bytes()).hexdigest()
    config.save_config(home, config.Config(armed=arms))
    assert [(a.pack_id, a.arm_id) for a in config.load_config(home).armed] == [(BAD, None), (GOOD, None)]
    original = (home / RELATIVE).read_bytes()
    _damage(home / RELATIVE)
    return original


def _unchanged(home: Path, data: bytes = BAD_BYTES) -> None:
    assert (home / RELATIVE).read_bytes() == data
    assert (home / RELATIVE).stat().st_mtime_ns == STAMP * 1_000_000_000


@pytest.mark.parametrize("phase", ["entry", "hold", "exit"])
@pytest.mark.parametrize("source", ["in_memory", "cli_fetch"])
def test_healthy_paper_arm_still_trades_and_repairs_its_stop(
    home: Path, damaged: bytes, phase: str, source: str
) -> None:
    if phase == "entry":
        venue = fake._Venue()
    else:
        positions._seed_owned(home, venue=fake.VENUE, pair=GOOD_PAIR, mode="paper", qty=fake.OWNED, pack=GOOD)
        venue = fake._Venue(
            held={GOOD_PAIR: fake.OWNED}, stops={GOOD_PAIR: fake.ENTRY_STOP} if phase == "exit" else None
        )
    venue.mode = "paper"
    closes = fake.PHASES[phase]
    calls = []

    def fetch(venue, pair, timeframe, transport):
        calls.append((venue, pair, timeframe))
        return fake._bars(closes)

    def in_memory(venue, pair):
        # An injected reader can have bars for both pairs, even with no readable file.
        return fake._bars(closes)

    reader = in_memory
    if source == "cli_fetch":
        reader = cli._build_fetch_reader(config.load_config(home).armed, fetch=fetch, transport=None, home=home)
    rc = run.tick(venue=fake.VENUE, venue_obj=venue, reader=reader, clock=lambda: fake.NOW, home=home)
    if source == "cli_fetch":
        assert calls == [(fake.VENUE, GOOD_PAIR, "1h")]
    assert rc == 0
    assert venue.sent(BAD_PAIR) == []
    [refused] = positions._records(home, BAD)
    assert refused["detail"]["intent_refused"] == run.RULES_UNAVAILABLE
    [record] = [r for r in positions._records(home, GOOD) if r["bar_ts"] == (len(closes) - 1) * fake.H]
    detail = record["detail"]
    sent = venue.sent(GOOD_PAIR)
    if phase == "entry":
        assert [call[0] for call in sent] == ["entry"]
        assert Decimal(detail["entry_qty"]) > 0
    elif phase == "hold":
        [(kind, _coid, qty, price)] = sent
        assert (kind, qty) == ("stop", fake.OWNED)
        assert price > 0
        assert detail["ensure_stop_failed"] is False
    else:
        assert [call[0] for call in sent] == ["cancel_stops", "exit"]
        assert sent[-1][2] == fake.OWNED
        assert detail["reason"] == "exit"
    _unchanged(home)


def test_scheduled_paper_tick_fetches_only_the_healthy_market(home: Path, damaged: bytes) -> None:
    calls = []
    completed = set()

    def fetch(venue, pair, timeframe, transport):
        calls.append((venue, pair, timeframe))
        return fake._bars(fake.ENTRY)

    rc = cli._tick_one_venue(
        home, fake.VENUE, offline=None, fetch=fetch, transport=FakeKrakenTransport(), completed=completed
    )
    assert rc == 0
    assert completed == {(BAD, BAD_PAIR), (GOOD, GOOD_PAIR)}
    assert set(calls) == {(fake.VENUE, GOOD_PAIR, "1h")}
    [refused] = positions._records(home, BAD)
    assert refused["detail"]["intent_refused"] == run.RULES_UNAVAILABLE
    [purchase] = positions._records(home, GOOD)
    assert Decimal(purchase["detail"]["entry_qty"]) > 0
    _unchanged(home)


def test_app_starts_and_lists_only_the_readable_pack(home: Path, damaged: bytes) -> None:
    app = _build_app(home)
    status, body = _get(app, "/api/v1/packs", headers=_auth(*_bootstrap(app)))
    assert status == 200, body
    assert json.loads(body) == [
        {"bucket": "installed", "pack_id": GOOD, "version": "1.0.0", "permissions": [], "rollback_ref": None}
    ]
    _unchanged(home)


def test_operations_names_each_skipped_file_without_exposing_its_contents(home: Path, damaged: bytes) -> None:
    paths = [RELATIVE, "packs/community/bad-first.json", "packs/catalog/bad-first.json"]
    for relative in paths[1:]:
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
        _damage(home / relative)
    app = _build_app(home)
    status, body = _get(app, "/api/v1/operations", headers=_auth(*_bootstrap(app)))
    assert status == 200, body
    warnings = [a for a in json.loads(body)["alerts"] if a["kind"] == KIND]
    assert sorted(a["code"] for a in warnings) == sorted(paths)
    assert len({a["id"] for a in warnings}) == len(paths)
    for warning in warnings:
        assert warning["severity"] == "warning"
        assert warning["count"] == 1
        assert warning["acknowledged"] is False
        assert "private-pack-note" not in str(warning)
        assert all(str(home) not in str(value) for value in warning.values())
    _unchanged(home)


def test_acknowledgement_covers_only_these_bytes_and_repair_clears_the_warning(home: Path, damaged: bytes) -> None:
    def warnings() -> list[alerts.Alert]:
        return [a for a in alerts.collect(home, now=STAMP + 2) if a.kind == KIND]

    [first] = warnings()
    assert first.code == RELATIVE
    alerts.acknowledge(home, first.id, now=STAMP + 2)
    [seen] = warnings()
    assert seen.acknowledged is True
    _unchanged(home)

    # Same path, size and modification time, different damage.
    changed = BAD_BYTES.replace(b"\xff", b"\xfe")
    _damage(home / RELATIVE, changed)
    [new] = warnings()
    assert new.code == RELATIVE
    assert new.id != first.id
    assert new.acknowledged is False
    _unchanged(home, changed)

    (home / RELATIVE).write_bytes(damaged)
    assert warnings() == []
