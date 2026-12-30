"""A revoked or lapsed license stops an installed paid pack's new entries, however it was armed.

A pack installed from the paid catalogue lives at ``packs/catalog/<id>.json``
(``license_activation.install_catalog`` writes it there). The tick lets a run
of it open a new position only while the license covers it
(``license.entries_allowed``: an ``active`` or ``past_due`` status and a clock
not past the grace date last verified on this computer), whichever of these
routes armed it unchanged:

* ``paper.arm`` by name, which arms the installed file. The CLI's ``arm`` and
  an agent's ``paper_arm`` by path arm the file they are given the same way;
* the workstation's Run and live arm, which arm a saved draft by
  ``revision_id``: the draft lives under ``drafts/`` and keeps the pack's
  content, in the canonical form its revision id hashes;
* an agent's ``paper_arm`` of such a draft, which arms a snapshot of it;
* a copy of the file elsewhere: in ``packs/`` (which ``paper.arm`` by name
  reads first), in the home (``live.arm`` by name), or anywhere for the CLI;
* an arm record that an older build wrote without ``requires_license``.

Under a covering license (a), one revoked after arming (b), one lapsed or
past its grace date (c), none (d) and one the tick cannot read (e), the next
entry signal buys in (a) only. In every case a position opened under the
covering license keeps its protective stop (repaired when it is gone) and is
sold by its exit rule. A free starter saved as the person's own pack, a
community pack, the person's own drafts, and a pack whose content differs
from the installed paid pack's (one the person wrote under its id, an edited
copy, or one renamed to another pack id) still buy in (b) to (e): only the
paid pack itself is gated (ADR 0002), and the gate is not copy protection.
The hold is the one the tick journals for any license hold:
``entries_blocked``, the printed line, and the paper run's health and
ledger.

The paper venue for paper arms and an in-memory venue for live arms, an
isolated ``KRELLBOT_HOME``, fake keys and key transport, a throwaway signing
key, and the release gate lifted in-process for the live arms only
(``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in source. No
network, real keys, license server or purchase. The candles are fixtures, not
market data, and nothing here describes performance.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import shutil
import stat
import threading
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from krellbot import cli, release_policy, run
from krellbot import config as kb_config
from krellbot import journal as kb_journal
from krellbot import license as kb_license
from krellbot.agent.actors import Actor
from krellbot.agent.core import MAX_PACK_BYTES, AgentToolCore
from krellbot.application import entitlements as kb_entitlements
from krellbot.application import license_activation, live_gate
from krellbot.application import strategy as kb_strategy
from krellbot.application.paper import project_forward_paper_ledger
from krellbot.pack.model import Candle
from krellbot.venues.base import UNKNOWN_OUTCOME, Balance, KeyPerms, OpenOrder, OrderOutcome, OrderRef, PairRules, Truth
from krellbot.venues.paper import PaperVenue
from tests.test_broken_license_cache_keeps_exits_and_free_packs import _deny_reads
from tests.test_community_pack_paper_arm import _auth, _bootstrap, _get, _paper_arm, _post_draft, _validate
from tests.test_ns06_api import _build_app, _post_json
from tests.test_web_live_arm import KRAKEN_TEST_KEY, KRAKEN_TEST_SECRET_B64, _trade_only_transport

VENUE = "kraken"
PAIR = "SUIUSD"
OTHER_PAIR = "ADAUSD"
PAID = "paid-sma"
H = 3_600_000
T0 = 1_800_000_000_000
FAR = 10**12
PAST = 1
# Arms are stamped at this time, before every tick below, so the paper run's
# health and ledger count the ticks as the run's own.
ARMED_AT = 1_700_000_000
RULES = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal("0.5"), lot_decimals=5, price_decimals=4)
LICENSE_HOLD_LINE = "License lapsed or unreachable: entries off, exits on"
AGENT = Actor.mcp("Cursor")

# ``os.open`` as the file system gives it, before any test refuses a path.
_REAL_OS_OPEN = os.open

# The license cache on this computer: a verified object, no file, or bytes
# the tick cannot read as one.
STATES: dict[str, dict | bytes | None] = {
    # (a) covers new entries.
    "covering": {"status": "active", "period_end": FAR, "grace_until": FAR},
    # (b) revoked, as a store revocation (a full refund, M46 D5) verifies; its
    # grace date is far off and still decides nothing.
    "revoked": {"status": "revoked", "period_end": FAR, "grace_until": FAR},
    # (c) lapsed, and active but past the grace date last verified here.
    "lapsed": {"status": "lapsed", "period_end": PAST, "grace_until": PAST},
    "expired": {"status": "active", "period_end": PAST, "grace_until": PAST},
    # (d) never verified on this computer.
    "absent": None,
    # (e) a file the tick cannot read as a cache.
    "unreadable": b"\xff\xfe\x00not utf-8",
}
NOT_COVERING = tuple(sorted(name for name in STATES if name != "covering"))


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


# Close crosses above sma2 on bar 2 (entry), holds on bar 3, crosses below on
# bar 4 (exit) and above again on bar 5 (entry). Bar 4's low stays above the
# stop the tick rests, so only the exit rule can sell there.
CROSS = [
    _candle(0, "10"),
    _candle(1, "9"),
    _candle(2, "10"),
    _candle(3, "10.5"),
    _candle(4, "9.5", low="9.5"),
    _candle(5, "10.2"),
]
ENTRY, HOLD, EXIT, REENTRY = 3, 4, 5, 6

# The live arms' bars: an entry signal on bar 2, nothing on bar 3 and an exit
# signal on bar 4. The in-memory venue fills nothing by itself.
LIVE_CLOSES = {
    "entry": ("10", "10", "12"),
    "hold": ("10", "10", "12", "13"),
    "exit": ("10", "10", "12", "13", "10"),
}
LIVE_ENTRY_BAR = 2 * H
LIVE_NOW = 1_800_000_000
OWNED = Decimal(5)
ENTRY_STOP = Decimal(6)


# ----------------------------------------------------------------- helpers


def _pack(pack_id: str = PAID, *, pair: str = PAIR, label: str = "SMA cross", sma: int = 2) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": label,
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma": {"fn": "sma", "src": "close", "len": sma}},
        "entry": ["close", "crosses_above", "sma"],
        "exit": ["close", "crosses_below", "sma"],
        "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": VENUE, "pair": pair}],
    }


def _canonical(pack: dict) -> bytes:
    return json.dumps(pack, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _install_paid(home: Path, pack_id: str = PAID, *, pair: str = PAIR) -> Path:
    """The paid pack as the catalogue install writes it."""
    root = home / "packs" / "catalog"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{pack_id}.json"
    path.write_bytes(_canonical(_pack(pack_id, pair=pair)))
    return path


def _catalogue_file(home: Path) -> Path:
    return home / "packs" / "catalog" / f"{PAID}.json"


def _apply(home: Path, state: str) -> None:
    """Leave the license cache in ``state``."""
    value = STATES[state]
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    if value is None:
        path.unlink(missing_ok=True)
    elif isinstance(value, bytes):
        path.write_bytes(value)
    else:
        kb_license.write_cache(home, **value)


@pytest.fixture(autouse=True)
def _arm_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stamp every arm at ARMED_AT (``run.arm_pack`` reads ``run._now_seconds``)."""
    monkeypatch.setattr(run, "_now_seconds", lambda: float(ARMED_AT))


def _api(home: Path):
    app = _build_app(home)
    return app, _auth(*_bootstrap(app))


def _saved_draft(home: Path, pack: dict | None = None) -> str:
    """Save ``pack`` (the installed paid pack by default) as a runnable draft, as the workstation does."""
    if pack is None:
        pack = json.loads(_catalogue_file(home).read_text(encoding="utf-8"))
    app, headers = _api(home)
    status, body = _post_draft(app, pack, headers=headers)
    assert status == 200, body
    revision_id = json.loads(body)["revision_id"]
    status, body = _validate(app, revision_id, headers=headers)
    assert status == 200, body
    return revision_id


def _paper_arm_api(home: Path, **address: str) -> None:
    app, headers = _api(home)
    status, body = _paper_arm(app, headers=headers, **address)
    assert status == 200, body
    assert json.loads(body)["ok"] is True, body


def _agent_arm(home: Path, **address: str) -> None:
    params = {**address, "venue": VENUE, "mode": "paper", "paper_balance": "1000", "daily_loss_limit_pct": "100"}
    result = AgentToolCore(home).call(AGENT, "paper_arm", params)
    assert result["ok"] is True, result


def _strip_license_flag(home: Path) -> None:
    """Rewrite config.json as a build that did not record ``requires_license`` wrote it."""
    path = kb_config.config_path(home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    for entry in raw["armed"]:
        entry.pop("requires_license")
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert [a.requires_license for a in kb_config.load_config(home).armed] == [False]


# Each paper route arms the installed paid pack on PAIR.
def _by_name_from_the_catalogue(home: Path) -> None:
    # paper.arm by name finds packs/catalog/<name> when no packs/ or community copy has it.
    _paper_arm_api(home, pack_path=f"{PAID}.json")


def _draft_by_revision(home: Path) -> None:
    # The workstation's Run arms a saved draft by revision id.
    _paper_arm_api(home, revision_id=_saved_draft(home))


def _copy_in_packs_by_name(home: Path) -> None:
    # A copy in packs/ is what paper.arm by name finds first.
    shutil.copyfile(_catalogue_file(home), home / "packs" / f"{PAID}.json")
    _paper_arm_api(home, pack_path=f"{PAID}.json")


def _agent_by_catalogue_path(home: Path) -> None:
    _agent_arm(home, pack_path=str(_catalogue_file(home)))


def _agent_by_draft_revision(home: Path) -> None:
    _agent_arm(home, revision_id=_saved_draft(home))


def _cli_copy(home: Path) -> None:
    copy = home / "downloads" / f"{PAID}.json"
    copy.parent.mkdir()
    shutil.copyfile(_catalogue_file(home), copy)
    argv = ["krellbot", "arm", str(copy), "--venue", VENUE, "--mode", "paper", "--paper-balance", "1000"]
    assert cli.main(argv) == 0


def _older_record(home: Path) -> None:
    assert run.arm_pack(_catalogue_file(home), venue=VENUE, mode="paper", paper_balance=Decimal(1000), home=home) == 0
    _strip_license_flag(home)


PAPER_ROUTES: dict[str, Callable[[Path], None]] = {
    "by_name_from_the_catalogue": _by_name_from_the_catalogue,
    "draft_by_revision": _draft_by_revision,
    "copy_in_packs_by_name": _copy_in_packs_by_name,
    "agent_by_catalogue_path": _agent_by_catalogue_path,
    "agent_by_draft_revision": _agent_by_draft_revision,
    "cli_copy": _cli_copy,
    "older_record": _older_record,
}


class _Feed:
    """The tick's candle reader over the first ``n`` bars, and its clock."""

    def __init__(self, candles: list[Candle]) -> None:
        self.candles = list(candles)
        self.n = ENTRY

    def read(self, _venue: str, _pair: str) -> list[Candle]:
        return list(self.candles[: self.n])

    def now(self) -> float:
        return self.candles[self.n - 1].ts_ms / 1000 + 3600


def _paper_venue(home: Path, feed: _Feed) -> PaperVenue:
    return PaperVenue(
        VENUE,
        rules_provider=lambda _pair: RULES,
        candle_reader=feed.read,
        home=home,
        starting_cash=Decimal(1000),
        clock=feed.now,
    )


def _ticks(home: Path) -> list[dict]:
    return [r for r in kb_journal.read_records_lenient(home) if r.get("kind") == "tick"]


def _details_at(home: Path, bar_ts: int) -> list[dict]:
    return [r["detail"] for r in _ticks(home) if r.get("bar_ts") == bar_ts]


def _detail(home: Path, pack_id: str, bar_ts: int) -> dict:
    [detail] = [r["detail"] for r in _ticks(home) if r.get("pack") == pack_id and r.get("bar_ts") == bar_ts]
    return detail


def _paper_tick(home: Path, venue: PaperVenue, feed: _Feed, bars: int, *, pack_id: str = PAID) -> dict:
    """Tick on the first ``bars`` bars; return ``pack_id``'s journal detail for the last one."""
    feed.n = bars
    assert run.tick(venue=VENUE, venue_obj=venue, reader=feed.read, clock=feed.now, home=home) == 0
    return _detail(home, pack_id, T0 + (bars - 1) * H)


def _sells(venue: PaperVenue) -> list:
    return [f for f in venue.snapshot().recent_fills if f.side == "sell"]


def _buys(venue: PaperVenue) -> list:
    return [f for f in venue.snapshot().recent_fills if f.side == "buy"]


def _opened_while_covered(home: Path, arm: Callable[[Path], None]) -> tuple[PaperVenue, _Feed]:
    """Install the paid pack, arm it by ``arm`` and let it buy under a covering license."""
    _install_paid(home)
    _apply(home, "covering")
    arm(home)
    [armed] = kb_config.load_config(home).armed
    assert armed.pack_id == PAID
    feed = _Feed(CROSS)
    venue = _paper_venue(home, feed)
    detail = _paper_tick(home, venue, feed, ENTRY)
    assert detail["entries_blocked"] is False
    assert Decimal(detail["entry_qty"]) > 0
    assert venue.owned_qty(PAIR) > 0
    assert venue.resting_stop(PAIR) is not None
    return venue, feed


class _LiveVenue:
    """In-memory venue that records every call a tick makes on it.

    ``held`` maps a pair to the base the account holds for it, and ``stops`` a
    pair to the sell stop resting for it. Nothing moves between calls: a test
    reads what one tick sent.
    """

    mode = "live"
    SENDS = frozenset({"entry", "exit", "stop", "cancel_stops", "raise_stop"})

    def __init__(self, *, held: dict[str, Decimal] | None = None, stops: dict[str, Decimal] | None = None) -> None:
        self.held = dict(held or {})
        self.stops = dict(stops or {})
        self.calls: list[tuple] = []

    def sent(self, pair: str) -> list[tuple]:
        """What the tick sent or changed at the venue for ``pair``, without the pair."""
        return [(c[0], *c[2:]) for c in self.calls if c[0] in self.SENDS and c[1] == pair]

    def rules(self, pair: str) -> PairRules:
        self.calls.append(("rules", pair))
        return PairRules(ordermin=Decimal("0.01"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)

    def snapshot(self) -> Truth:
        self.calls.append(("snapshot",))
        balances = [Balance(asset="USD", free=Decimal(1000))]
        balances += [Balance(asset=pair.removesuffix("USD"), free=qty) for pair, qty in self.held.items()]
        orders = [
            OpenOrder(id=f"O{pair}", coid=f"stop-{pair}", pair=pair, side="sell", qty=self.held[pair], stop_price=price)
            for pair, price in self.stops.items()
        ]
        return Truth(balances=balances, open_orders=orders, recent_fills=[])

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("entry", pair, coid, qty, stop))
        return OrderRef(id=coid, coid=coid, pair=pair, side="buy", qty=qty, filled_qty=qty, stop_price=stop)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("exit", pair, coid, qty))
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=qty)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("stop", pair, coid, qty, stop))
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=Decimal(0), stop_price=stop)

    def cancel_stops(self, pair: str) -> None:
        self.calls.append(("cancel_stops", pair))

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        self.calls.append(("raise_stop", pair, new_stop))

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        self.calls.append(("order_by_coid", coid))
        return None

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        self.calls.append(("order_outcome", coid))
        return UNKNOWN_OUTCOME

    def check_key(self) -> KeyPerms:
        self.calls.append(("check_key",))
        return KeyPerms(can_trade=True, can_withdraw=False)


def _live_bars(closes: tuple[str, ...]) -> list[Candle]:
    return [
        Candle(
            ts_ms=i * H, open=Decimal(c), high=Decimal(c) + 1, low=Decimal(c) - 1, close=Decimal(c), volume=Decimal(100)
        )
        for i, c in enumerate(closes)
    ]


def _live_ready(home: Path, monkeypatch: pytest.MonkeyPatch, keyring, *pairs: str) -> None:
    """Live on, an operator grant for each pair, and a trade-only key in the (fake) keychain."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    grant = {
        "schema_version": "1",
        "granted_by": "operator",
        "expires_at": 4_102_444_800,
        "grants": [{"venue": VENUE, "pair": pair} for pair in pairs or (PAIR,)],
    }
    live_gate.auth_path(home).write_text(json.dumps(grant, sort_keys=True), encoding="utf-8")
    keyring.set_password("krellbot:kraken", "key", KRAKEN_TEST_KEY)
    keyring.set_password("krellbot:kraken", "secret", KRAKEN_TEST_SECRET_B64)


def _live_arm_api(home: Path, **address: str) -> None:
    app, headers = _api(home)
    transport = _trade_only_transport()
    # GetApiKeyInfo has its own reply. BalanceEx consumes the first queued response.
    transport._responses.insert(0, {"error": [], "result": {"ZUSD": {"balance": "1000", "hold_trade": "0"}}})
    app.state.krellbot.keys_transport = transport
    app.state.krellbot.keys_allow_fake_backend = True
    command = {
        "schema_version": "1",
        "command": "live.arm",
        "correlation_id": "revoked-license-live-arm",
        "payload": {**address, "venue": VENUE, "mode": "live"},
    }
    status, _h, body, _c = _post_json(app, "/api/v1/commands", command, headers=headers)
    assert status == 200, body
    assert json.loads(body)["code"] == "armed", body


def _trade_only(_venue: str) -> KeyPerms:
    return KeyPerms(can_trade=True, can_withdraw=False)


# Each live route arms the installed paid pack on PAIR.
def _live_draft_by_revision(home: Path) -> None:
    # The workstation's only live arm: a saved draft by revision id.
    _live_arm_api(home, revision_id=_saved_draft(home))


def _live_copy_by_name(home: Path) -> None:
    # live.arm by name arms <home>/<name>.
    shutil.copyfile(_catalogue_file(home), home / f"{PAID}.json")
    _live_arm_api(home, pack_path=f"{PAID}.json")


def _live_engine_catalogue_file(home: Path) -> None:
    # The engine call live.arm makes, given the installed file.
    rc = run.arm_pack(
        _catalogue_file(home),
        venue=VENUE,
        mode="live",
        home=home,
        skip_confirm=True,
        read_loss_basis=lambda _venue, _pair: Decimal(1000),
        key_check=_trade_only,
    )
    assert rc == 0


def _live_older_record(home: Path) -> None:
    _live_engine_catalogue_file(home)
    _strip_license_flag(home)


LIVE_ROUTES: dict[str, Callable[[Path], None]] = {
    "draft_by_revision": _live_draft_by_revision,
    "copy_by_name": _live_copy_by_name,
    "engine_catalogue_file": _live_engine_catalogue_file,
    "older_record": _live_older_record,
}


def _seed_owned(pack_id: str, pair: str) -> None:
    """The arm's live entry on LIVE_ENTRY_BAR, journaled as the engine journals it."""
    coid = run.coid_for(
        pack_id=pack_id, pack_version="1.0.0", venue=VENUE, pair=pair, bar_ts=LIVE_ENTRY_BAR, intent="entry"
    )
    kb_journal.append(
        {
            "ts": 1,
            "kind": "tick",
            "venue": VENUE,
            "pack": pack_id,
            "bar_ts": LIVE_ENTRY_BAR,
            "detail": {
                "pair": pair,
                "mode": "live",
                "reason": "entry",
                "entry_qty": str(OWNED),
                "exit_qty": "0",
                "stop_qty": "0",
                "entry_coid": coid,
            },
        }
    )


def _live_tick(home: Path, venue: _LiveVenue, phase: str) -> int:
    closes = LIVE_CLOSES[phase]
    return run.tick(
        venue=VENUE, venue_obj=venue, reader=lambda _v, _p: _live_bars(closes), clock=lambda: LIVE_NOW, home=home
    )


def _live_venue_for(phase: str, *pairs: str) -> _LiveVenue:
    if phase == "entry":
        return _LiveVenue()
    held = {pair: OWNED for pair in pairs}
    return _LiveVenue(held=held, stops={pair: ENTRY_STOP for pair in held} if phase == "exit" else None)


def _assert_live_phase(venue: _LiveVenue, detail: dict, *, phase: str, pair: str, buys: bool) -> None:
    sent = venue.sent(pair)
    if phase == "entry":
        assert detail["reason"] == "entry"
        assert [call[0] for call in sent] == (["entry"] if buys else [])
        assert (Decimal(detail["entry_qty"]) > 0) is buys
    elif phase == "hold":
        # No stop rests for what the arm holds: the tick places one for all of it.
        [(kind, _coid, qty, price)] = sent
        assert (kind, qty) == ("stop", OWNED)
        assert price > 0
        assert detail["ensure_stop_failed"] is False
    else:
        # The exit rule cancels the arm's stop and sells everything it holds. A
        # live exit is an obligation until the venue reports what executed, so
        # the tick journals exit_qty 0 for it.
        assert ("cancel_stops",) in sent
        assert [call[0::2] for call in sent if call[0] == "exit"] == [("exit", OWNED)]
        assert detail["reason"] == "exit"


# --------------------------------------------------- paid pack, paper runs


@pytest.mark.parametrize("state", sorted(STATES))
@pytest.mark.parametrize("route", sorted(PAPER_ROUTES))
def test_paper_run_of_an_installed_paid_pack_buys_only_while_the_license_covers_it(
    route, state, home, fresh_keyring, capsys
):
    venue, feed = _opened_while_covered(home, PAPER_ROUTES[route])
    held = venue.owned_qty(PAIR)
    covered = state == "covering"
    _apply(home, state)

    # The resting stop is gone at the venue: the tick re-places it for all of it.
    venue.cancel_stops(PAIR)
    detail = _paper_tick(home, venue, feed, HOLD)
    assert detail["entries_blocked"] is (not covered)
    assert detail["ensure_stop_failed"] is False
    assert [o.qty for o in venue.snapshot().open_orders if o.stop_price is not None] == [held]
    assert _sells(venue) == []

    # The exit rule sells everything the strategy owns.
    detail = _paper_tick(home, venue, feed, EXIT)
    assert detail["reason"] == "exit"
    assert detail["entries_blocked"] is (not covered)
    assert Decimal(detail["exit_qty"]) == held
    assert venue.owned_qty(PAIR) == 0

    # The next entry signal buys only under a covering license.
    capsys.readouterr()
    detail = _paper_tick(home, venue, feed, REENTRY)
    assert detail["reason"] == "entry"
    assert detail["entries_blocked"] is (not covered)
    assert (Decimal(detail["entry_qty"]) > 0) is covered
    assert (venue.owned_qty(PAIR) > 0) is covered
    assert len(_buys(venue)) == (2 if covered else 1)
    assert (LICENSE_HOLD_LINE in capsys.readouterr().out) is (not covered)


@pytest.mark.parametrize("state", NOT_COVERING)
def test_protective_stop_still_fills_after_the_license_goes(state, home, fresh_keyring):
    """A gap through the stop rested under the covering license still sells everything held."""
    _install_paid(home)
    _apply(home, "covering")
    _draft_by_revision(home)
    feed = _Feed([*CROSS[:3], _candle(3, "8", low="7")])
    venue = _paper_venue(home, feed)
    assert Decimal(_paper_tick(home, venue, feed, ENTRY)["entry_qty"]) > 0
    held = venue.owned_qty(PAIR)
    _apply(home, state)

    detail = _paper_tick(home, venue, feed, 4)

    assert detail["entries_blocked"] is True
    assert Decimal(detail["stop_qty"]) == held
    assert [f.qty for f in _sells(venue)] == [held]
    assert venue.owned_qty(PAIR) == 0


# ---------------------------------------------------- paid pack, live runs


@pytest.mark.usefixtures("live_capable_release")
@pytest.mark.parametrize("phase", ["entry", "hold", "exit"])
@pytest.mark.parametrize("state", sorted(STATES))
@pytest.mark.parametrize("route", sorted(LIVE_ROUTES))
def test_live_run_of_an_installed_paid_pack_buys_only_while_the_license_covers_it(
    route, state, phase, home, fresh_keyring, monkeypatch, capsys
):
    _install_paid(home)
    _apply(home, "covering")
    _live_ready(home, monkeypatch, fresh_keyring)
    LIVE_ROUTES[route](home)
    [armed] = kb_config.load_config(home).armed
    assert (armed.mode, armed.pack_id) == ("live", PAID)
    if phase != "entry":
        _seed_owned(PAID, PAIR)
    _apply(home, state)
    venue = _live_venue_for(phase, PAIR)
    capsys.readouterr()

    assert _live_tick(home, venue, phase) == 0

    covered = state == "covering"
    detail = _detail(home, PAID, (len(LIVE_CLOSES[phase]) - 1) * H)
    assert detail["mode"] == "live"
    assert detail["entries_blocked"] is (not covered)
    _assert_live_phase(venue, detail, phase=phase, pair=PAIR, buys=covered)
    assert (LICENSE_HOLD_LINE in capsys.readouterr().out) is (not covered)


def test_release_gate_still_refuses_a_live_tick_in_this_build(home, fresh_keyring, monkeypatch, capsys):
    """The live arms here run only with the release gate lifted in-process; in source it refuses first."""
    assert release_policy.PAPER_ONLY_RELEASE is True
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", False)
    _install_paid(home)
    _apply(home, "covering")
    _live_ready(home, monkeypatch, fresh_keyring)
    _live_draft_by_revision(home)
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", True)
    venue = _LiveVenue()
    capsys.readouterr()

    rc = _live_tick(home, venue, "entry")

    assert rc == 1
    assert venue.calls == []
    assert "live read-only" in capsys.readouterr().out


# ------------------------------------------- packs that need no license


def _community_by_name(home: Path, pack_id: str, pair: str) -> None:
    root = home / "packs" / "community"
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{pack_id}.json").write_bytes(_canonical(_pack(pack_id, pair=pair, label="Community")))
    _paper_arm_api(home, pack_path=f"{pack_id}.json")


def _community_draft(home: Path, pack_id: str, pair: str) -> None:
    # A community pack opened and saved as a draft, then run (M17.6).
    root = home / "packs" / "community"
    root.mkdir(parents=True, exist_ok=True)
    pack = _pack(pack_id, pair=pair, label="Community")
    (root / f"{pack_id}.json").write_bytes(_canonical(pack))
    _paper_arm_api(home, revision_id=_saved_draft(home, pack))


def _own_draft(home: Path, pack_id: str, pair: str) -> None:
    _paper_arm_api(home, revision_id=_saved_draft(home, _pack(pack_id, pair=pair, label="Mine")))


def _starter_copy_by_name(home: Path, pack_id: str, pair: str) -> None:
    # A free starter runs as the copy the person saved in packs/.
    (home / "packs").mkdir(parents=True, exist_ok=True)
    (home / "packs" / f"{pack_id}.json").write_bytes(_canonical(_pack(pack_id, pair=pair, label="Starter")))
    _paper_arm_api(home, pack_path=f"{pack_id}.json")


FREE_ROUTES: dict[str, Callable[[Path, str, str], None]] = {
    "community_by_name": _community_by_name,
    "community_draft": _community_draft,
    "own_draft": _own_draft,
    "starter_copy_by_name": _starter_copy_by_name,
}


@pytest.mark.parametrize("state", NOT_COVERING)
@pytest.mark.parametrize("route", sorted(FREE_ROUTES))
def test_free_community_and_own_packs_still_buy_when_the_license_does_not_cover(
    route, state, home, fresh_keyring, monkeypatch
):
    # The paid pack is installed and its own run is held; the free pack beside it is not.
    _install_paid(home)
    _apply(home, "covering")
    _by_name_from_the_catalogue(home)
    FREE_ROUTES[route](home, "free-sma", OTHER_PAIR)
    _apply(home, state)
    judged: list[bool] = []
    real_allowed = kb_license.entries_allowed

    def counting(cache, *, now):
        judged.append(True)
        return real_allowed(cache, now=now)

    monkeypatch.setattr(kb_license, "entries_allowed", counting)
    feed = _Feed(CROSS)

    _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)

    free = _detail(home, "free-sma", T0 + (ENTRY - 1) * H)
    assert free["entries_blocked"] is False
    assert Decimal(free["entry_qty"]) > 0
    paid = _detail(home, PAID, T0 + (ENTRY - 1) * H)
    assert paid["entries_blocked"] is True
    assert Decimal(paid["entry_qty"]) == 0
    # Only the paid run asked the license.
    assert judged == [True]


@pytest.mark.usefixtures("live_capable_release")
@pytest.mark.parametrize("state", NOT_COVERING)
def test_own_live_draft_still_buys_when_the_license_does_not_cover(state, home, fresh_keyring, monkeypatch):
    _install_paid(home)
    _apply(home, "covering")
    _live_ready(home, monkeypatch, fresh_keyring, PAIR, OTHER_PAIR)
    _live_draft_by_revision(home)
    _live_arm_api(home, revision_id=_saved_draft(home, _pack("own-live", pair=OTHER_PAIR, label="Mine")))
    _apply(home, state)
    venue = _LiveVenue()

    assert _live_tick(home, venue, "entry") == 0

    own = _detail(home, "own-live", 2 * H)
    assert own["entries_blocked"] is False
    assert [call[0] for call in venue.sent(OTHER_PAIR)] == ["entry"]
    paid = _detail(home, PAID, 2 * H)
    assert paid["entries_blocked"] is True
    assert venue.sent(PAIR) == []


def _with_risk(pack: dict, **risk: object) -> dict:
    return {**pack, "risk": {**pack["risk"], **risk}}


# Packs on the paid pack's market whose content is not the installed paid pack's.
OTHER_CONTENT: dict[str, Callable[[], dict]] = {
    # The person's own pack, written under the paid pack's id.
    "written_under_the_paid_id": lambda: {**_pack(label="Written here"), "author": "the person"},
    # The paid pack with one setting changed.
    "edited_copy": lambda: _with_risk(_pack(), max_account_pct=40),
    # The paid pack saved under another id.
    "renamed_copy": lambda: _pack("paid-sma-copy"),
}


@pytest.mark.parametrize("variant", sorted(OTHER_CONTENT))
def test_a_pack_whose_content_is_not_the_installed_paid_pack_buys_while_the_license_does_not_cover(
    variant, home, fresh_keyring, monkeypatch
):
    """Only the paid pack itself is gated (ADR 0002): other content buys, whatever its id.

    The tick cannot tell an edited copy from a pack the person wrote, and holds
    neither: the gate is not copy protection.
    """
    _install_paid(home)
    _apply(home, "covering")
    pack = OTHER_CONTENT[variant]()
    _paper_arm_api(home, revision_id=_saved_draft(home, pack))
    feed = _Feed(CROSS)
    venue = _paper_venue(home, feed)
    assert Decimal(_paper_tick(home, venue, feed, ENTRY, pack_id=pack["id"])["entry_qty"]) > 0
    held = venue.owned_qty(PAIR)
    _apply(home, "revoked")
    judged: list[bool] = []
    real_allowed = kb_license.entries_allowed

    def counting(cache, *, now):
        judged.append(True)
        return real_allowed(cache, now=now)

    monkeypatch.setattr(kb_license, "entries_allowed", counting)

    assert _paper_tick(home, venue, feed, HOLD, pack_id=pack["id"])["entries_blocked"] is False
    assert Decimal(_paper_tick(home, venue, feed, EXIT, pack_id=pack["id"])["exit_qty"]) == held
    detail = _paper_tick(home, venue, feed, REENTRY, pack_id=pack["id"])
    assert detail["entries_blocked"] is False
    assert Decimal(detail["entry_qty"]) > 0
    # The license was never asked about it.
    assert judged == []


# ------------------------------------------ where the origin is told apart


def test_a_community_pack_file_is_never_judged_whatever_it_holds(home, fresh_keyring):
    """Where the armed file lives tells its origin: packs/community/ is never a paid catalogue pack.

    Not even when it holds exactly the installed paid pack's content.
    """
    _install_paid(home)
    community = home / "packs" / "community" / f"{PAID}.json"
    community.parent.mkdir(parents=True)
    shutil.copyfile(_catalogue_file(home), community)
    _paper_arm_api(home, pack_path=f"{PAID}.json")
    [armed] = kb_config.load_config(home).armed
    assert (Path(armed.pack_path).parent.name, Path(armed.pack_path).name) == ("community", f"{PAID}.json")
    _apply(home, "revoked")
    feed = _Feed(CROSS)

    detail = _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)

    assert detail["entries_blocked"] is False
    assert Decimal(detail["entry_qty"]) > 0


def _keys_reversed(value: object) -> object:
    if isinstance(value, dict):
        return {key: _keys_reversed(value[key]) for key in reversed(list(value))}
    if isinstance(value, list):
        return [_keys_reversed(item) for item in value]
    return value


# The installed paid file written in a form other than the draft store's.
INSTALLED_FORMS: dict[str, Callable[[dict], bytes]] = {
    # With editor layout state, which the draft store drops.
    "with_editor_state": lambda pack: _canonical({**pack, "editor": {"nodes": [{"id": "n1", "x": 1.5}]}}),
    # Keys in another order, at every level.
    "keys_in_another_order": lambda pack: json.dumps(_keys_reversed(pack), separators=(",", ":")).encode("utf-8"),
    # Indented, with a final newline.
    "spaced": lambda pack: json.dumps(pack, indent=2, sort_keys=True).encode("utf-8") + b"\n",
}


@pytest.mark.parametrize("form", sorted(INSTALLED_FORMS))
def test_a_draft_that_differs_from_the_installed_file_only_in_form_is_held(form, home, fresh_keyring):
    """The content is compared in the draft store's canonical form, never as the file's raw bytes."""
    installed = _install_paid(home)
    installed.write_bytes(INSTALLED_FORMS[form](_pack()))
    assert installed.read_bytes() != _canonical(_pack())
    _apply(home, "revoked")
    _draft_by_revision(home)
    [armed] = kb_config.load_config(home).armed
    # The draft holds the canonical bytes, whatever form it was saved from.
    assert Path(armed.pack_path).read_bytes() == _canonical(_pack())
    feed = _Feed(CROSS)

    detail = _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)

    assert detail["entries_blocked"] is True
    assert Decimal(detail["entry_qty"]) == 0


def test_a_draft_folder_named_community_or_catalog_says_nothing_about_the_pack(home, fresh_keyring):
    """Drafts live in ``drafts/<id>/``, and ``community`` and ``catalog`` are valid pack ids.

    Where a file resolves decides, never the name of its folder: a draft of an
    installed paid pack whose id is ``community`` is held, and the person's
    own pack whose id is ``catalog`` buys.
    """
    _install_paid(home, "community")
    _apply(home, "revoked")
    for pack in (_pack("community"), _pack("catalog", pair=OTHER_PAIR, label="Mine")):
        revision = _saved_draft(home, pack)
        draft = home / "drafts" / pack["id"] / f"{revision}.json"
        assert run.arm_pack(draft, venue=VENUE, mode="paper", paper_balance=Decimal(1000), home=home) == 0
    folders = {armed.pack_id: Path(armed.pack_path).parent for armed in kb_config.load_config(home).armed}
    assert {pack_id: (f.parent.name, f.name) for pack_id, f in folders.items()} == {
        "community": ("drafts", "community"),
        "catalog": ("drafts", "catalog"),
    }
    feed = _Feed(CROSS)

    _paper_tick(home, _paper_venue(home, feed), feed, ENTRY, pack_id="community")

    paid = _detail(home, "community", T0 + (ENTRY - 1) * H)
    assert paid["entries_blocked"] is True
    assert Decimal(paid["entry_qty"]) == 0
    own = _detail(home, "catalog", T0 + (ENTRY - 1) * H)
    assert own["entries_blocked"] is False
    assert Decimal(own["entry_qty"]) > 0


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("Symlink loop"),  # Path.resolve on a symlink loop, Python 3.10 to 3.12
        FileNotFoundError(2, "No such file or directory"),  # os.getcwd once the working folder is gone
        ValueError("embedded null byte"),
    ],
    ids=["symlink_loop", "os_error", "bad_name"],
)
def test_an_armed_file_whose_place_cannot_be_resolved_is_judged_by_its_content(error, home, fresh_keyring, monkeypatch):
    """A fault resolving one arm's file never stops the tick: its content decides that arm.

    The paid draft (armed first) is still held and the own draft beside it
    still buys; both keep their stop repair and exits.
    """
    _install_paid(home)
    _apply(home, "covering")
    _draft_by_revision(home)
    _own_draft(home, "own-sma", OTHER_PAIR)
    assert [armed.pack_id for armed in kb_config.load_config(home).armed] == [PAID, "own-sma"]
    [paid_path] = [armed.pack_path for armed in kb_config.load_config(home).armed if armed.pack_id == PAID]
    feed = _Feed(CROSS)
    venue = _paper_venue(home, feed)
    _paper_tick(home, venue, feed, ENTRY)
    held = {pair: venue.owned_qty(pair) for pair in (PAIR, OTHER_PAIR)}
    assert all(qty > 0 for qty in held.values())
    _apply(home, "revoked")
    real_resolve = Path.resolve

    def resolve(self, strict=False):
        if os.fspath(self) == paid_path:
            raise error
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)
    for pair in held:
        venue.cancel_stops(pair)

    _paper_tick(home, venue, feed, HOLD)

    hold_bar = T0 + (HOLD - 1) * H
    assert _detail(home, PAID, hold_bar)["entries_blocked"] is True
    assert _detail(home, "own-sma", hold_bar)["entries_blocked"] is False
    stops = sorted((o.pair, o.qty) for o in venue.snapshot().open_orders if o.stop_price is not None)
    assert stops == sorted(held.items())
    _paper_tick(home, venue, feed, EXIT)
    assert venue.owned_qty(PAIR) == 0
    assert venue.owned_qty(OTHER_PAIR) == 0
    _paper_tick(home, venue, feed, REENTRY)
    reentry_bar = T0 + (REENTRY - 1) * H
    assert Decimal(_detail(home, PAID, reentry_bar)["entry_qty"]) == 0
    assert Decimal(_detail(home, "own-sma", reentry_bar)["entry_qty"]) > 0


DIRECTORY = "directory"
FIFO = "fifo"
UNREADABLE = "unreadable"
# Not a file: Settings does not list it, and the gate never reads it.
NOT_A_FILE = (DIRECTORY, FIFO)

# An installed paid file the gate cannot read as a pack.
BROKEN_INSTALLS: dict[str, bytes | str] = {
    "not_utf8": b"\xff\xfe\x00not utf-8",
    "not_json": b'{"id": "paid-sma",',
    "nested_too_deep": b"[" * 100_000 + b"]" * 100_000,
    "not_an_object": b"[]",
    "empty_object": b"{}",
    "editor_state_only": b'{"editor":{"nodes":[]}}',
    # The paid pack, padded with whitespace past the most the gate reads.
    "larger_than_the_gate_reads": _canonical(_pack()) + b" " * kb_entitlements.INSTALLED_PACK_MAX_BYTES,
    # A path the gate does not read: not a regular file, or one it may not open.
    "directory": DIRECTORY,
    "fifo": FIFO,
    "unreadable": UNREADABLE,
}
BROKEN = sorted(BROKEN_INSTALLS)


def _promptly(fifo: Path, call: Callable[[], object], *, seconds: float = 10.0) -> object:
    """Return ``call()``, or fail if it has not returned in ``seconds`` rather than hang.

    ``fifo`` is the FIFO a blocked reader would be waiting on: it is opened
    for writing once, which releases a reader waiting for a writer, before
    the test fails. A reader blocked reading a FIFO whose writer the test
    holds is released when the test closes that writer.
    """
    outcome: list[tuple[str, object]] = []

    def target() -> None:
        try:
            outcome.append(("returned", call()))
        except BaseException as exc:  # noqa: BLE001 — re-raised in the test's own thread.
            outcome.append(("raised", exc))

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        with contextlib.suppress(OSError):
            os.close(_REAL_OS_OPEN(fifo, os.O_WRONLY | os.O_NONBLOCK))
        worker.join(5)
        pytest.fail(f"the gate did not return in {seconds} s with a FIFO named as an installed paid file")
    [(how, value)] = outcome
    if how == "raised":
        raise value  # type: ignore[misc]
    return value


def _feed(fifo: Path, content: bytes) -> tuple[int, int]:
    """Open both ends of ``fifo`` and leave ``content`` waiting in it; return ``(reader_end, writer_end)``.

    With a writer open, a reader that opens the FIFO without ``O_NONBLOCK``
    does not wait for one; what it would read is ``content``.
    """
    reader_end = _REAL_OS_OPEN(fifo, os.O_RDONLY | os.O_NONBLOCK)
    writer_end = _REAL_OS_OPEN(fifo, os.O_WRONLY | os.O_NONBLOCK)
    assert os.write(writer_end, content) == len(content)
    return reader_end, writer_end


def _break_install(home: Path, how: str, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Leave the installed paid file (``_catalogue_file``) as ``how`` says."""
    installed = _catalogue_file(home)
    raw = BROKEN_INSTALLS[how]
    if raw == DIRECTORY:
        installed.unlink()
        installed.mkdir()
    elif raw == FIFO:
        if not hasattr(os, "mkfifo"):
            pytest.skip("this platform has no FIFOs")
        content = installed.read_bytes()
        installed.unlink()
        os.mkfifo(installed)
        # The paid pack waits in it with a writer open, so a reader that waits
        # for a writer does not hang the run. The test closes both ends.
        for end in _feed(installed, content):
            request.addfinalizer(lambda end=end: os.close(end))
        # Fail here, not hang in a tick, if the gate's read of it waits.
        assert _promptly(installed, lambda: kb_entitlements._installed_digest(installed)) is None
    elif raw == UNREADABLE:
        # The file is there, but nobody may open it (EACCES, which root never meets).
        refused = _deny_reads(installed, monkeypatch)
        assert kb_entitlements._installed_digest(installed) is None
        assert refused
    else:
        assert isinstance(raw, bytes)
        installed.write_bytes(raw)


@pytest.mark.parametrize("how", BROKEN)
def test_an_installed_file_that_cannot_be_read_as_a_pack_holds_no_draft_and_never_stops_the_tick(
    how, home, fresh_keyring, monkeypatch, request
):
    """Nothing to compare: a draft with what the file held buys, and drafts of other installed packs stay held."""
    _install_paid(home)
    _install_paid(home, "paid-two", pair=OTHER_PAIR)
    _apply(home, "covering")
    _draft_by_revision(home)
    _paper_arm_api(home, revision_id=_saved_draft(home, _pack("paid-two", pair=OTHER_PAIR)))
    _break_install(home, how, monkeypatch, request)
    _apply(home, "revoked")
    # Settings still lists a file it cannot read as a pack, but not a path that is no file.
    listed = ["paid-two"] if how in NOT_A_FILE else [PAID, "paid-two"]
    assert kb_entitlements.license_gated_packs(home) == listed
    feed = _Feed(CROSS)

    detail = _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)

    assert detail["entries_blocked"] is False
    assert Decimal(detail["entry_qty"]) > 0
    other = _detail(home, "paid-two", T0 + (ENTRY - 1) * H)
    assert other["entries_blocked"] is True
    assert Decimal(other["entry_qty"]) == 0


@pytest.mark.parametrize("how", BROKEN)
def test_an_armed_file_the_tick_cannot_read_is_never_held_by_its_content(
    how, home, fresh_keyring, monkeypatch, request
):
    """An armed file the tick cannot read loads as ``{}``, which matches nothing, not even a broken install."""
    _install_paid(home)
    _apply(home, "covering")
    _draft_by_revision(home)
    [armed] = kb_config.load_config(home).armed
    feed = _Feed(CROSS)
    venue = _paper_venue(home, feed)
    assert Decimal(_paper_tick(home, venue, feed, ENTRY)["entry_qty"]) > 0
    held = venue.owned_qty(PAIR)
    Path(armed.pack_path).write_bytes(b"not json")
    # Make both the source and its retained rules unreadable for this case.
    (home / "run" / "managed-exits" / f"{armed.pack_sha256}.json").unlink()
    _break_install(home, how, monkeypatch, request)
    _apply(home, "revoked")
    venue.cancel_stops(PAIR)

    detail = _paper_tick(home, venue, feed, HOLD)

    # What the tick does for a pack it cannot read is unchanged: no signal, and
    # the stop recorded at entry re-placed; the license holds nothing here.
    assert detail["reason"] == "flat"
    assert detail["entries_blocked"] is False
    assert detail["stop_price_unavailable"] is True
    assert [o.qty for o in venue.snapshot().open_orders if o.stop_price is not None] == [held]


@pytest.mark.parametrize(
    "error",
    [
        PermissionError(13, "Permission denied"),  # Path.is_dir once packs/ cannot be searched
        RuntimeError("Symlink loop"),  # Path.resolve on a looped folder, Python 3.10 to 3.12
        ValueError("embedded null byte"),
    ],
    ids=["permission", "symlink_loop", "bad_name"],
)
def test_installed_packs_that_cannot_be_listed_never_hold_free_packs(error, home, fresh_keyring, monkeypatch):
    """Fail open on the listing only: the installed file's own runs stay held.

    When any of ``packs/``, ``packs/community/`` and ``packs/catalog/`` cannot
    be listed, the tick has no installed content to compare for that tick. A
    run of the installed file is still held (its record and its path say so),
    and no free pack is held for a fault that has nothing to do with the
    license. A draft of an installed paid pack is then not told apart.
    """
    _install_paid(home)
    _apply(home, "covering")
    _by_name_from_the_catalogue(home)
    _own_draft(home, "own-sma", OTHER_PAIR)
    _apply(home, "revoked")

    def unlistable(_home):
        raise error

    monkeypatch.setattr(kb_entitlements, "_license_gated_files", unlistable)
    feed = _Feed(CROSS)

    _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)

    bar = T0 + (ENTRY - 1) * H
    assert _detail(home, PAID, bar)["entries_blocked"] is True
    assert _detail(home, "own-sma", bar)["entries_blocked"] is False
    # A draft with the installed pack's content has nothing to be compared with.
    gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)
    assert gate.blocks_arm(_record(home, home / "drafts" / PAID / ("0" * 64 + ".json")), _pack()) is False


def test_tick_reads_the_installed_catalogue_once_before_any_venue_call(home, fresh_keyring):
    """A paid pack installed during a tick is judged from the next tick on, never halfway through one."""
    _apply(home, "revoked")
    _paper_arm_api(home, revision_id=_saved_draft(home, _pack(PAID, pair=PAIR)))
    _paper_arm_api(home, revision_id=_saved_draft(home, _pack("paid-two", pair=OTHER_PAIR)))
    feed = _Feed(CROSS)

    class _InstallsDuringTheTick(PaperVenue):
        snapshots = 0

        def snapshot(self):  # type: ignore[override]
            self.snapshots += 1
            if self.snapshots == 1:
                _install_paid(home)
                _install_paid(home, "paid-two", pair=OTHER_PAIR)
            return super().snapshot()

    venue = _InstallsDuringTheTick(
        VENUE,
        rules_provider=lambda _pair: RULES,
        candle_reader=feed.read,
        home=home,
        starting_cash=Decimal(1000),
        clock=feed.now,
    )

    def tick(bars: int) -> list[dict]:
        feed.n = bars
        assert run.tick(venue=VENUE, venue_obj=venue, reader=feed.read, clock=feed.now, home=home) == 0
        return _details_at(home, T0 + (bars - 1) * H)

    # Both runs are judged by the catalogue as it was when the tick began.
    entry = tick(ENTRY)
    assert venue.snapshots >= 1 and kb_entitlements.license_gated_packs(home) == [PAID, "paid-two"]
    assert sorted((d["pair"], d["entries_blocked"]) for d in entry) == [(OTHER_PAIR, False), (PAIR, False)]
    assert venue.owned_qty(PAIR) > 0 and venue.owned_qty(OTHER_PAIR) > 0
    # From the next tick on, each is a run of an installed paid pack.
    assert [d["entries_blocked"] for d in tick(HOLD)] == [True, True]


# ------------------------------------------------------------ the gate


def _record(home: Path, pack_path: Path | str, *, pack_id: str = PAID, flag: bool = False) -> kb_config.ArmedPack:
    return kb_config.ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id=pack_id,
        pack_version="1.0.0",
        venue=VENUE,
        pair=PAIR,
        cap=Decimal(50),
        stop=Decimal(10),
        mode="paper",
        starting_cash=Decimal(1000),
        requires_license=flag,
        armed_at_ts=ARMED_AT,
    )


def _nested(depth: int) -> dict:
    """An object nested ``depth`` levels deep, deeper than ``json.dumps`` can go."""
    root: dict = {}
    level = root
    for _ in range(depth):
        level["next"] = {}
        level = level["next"]
    return root


def test_gate_judges_an_arm_by_its_record_its_file_and_its_content(home):
    installed = _install_paid(home)
    paid = _pack()
    community = home / "packs" / "community" / f"{PAID}.json"
    draft = home / "drafts" / PAID / ("0" * 64 + ".json")
    written_here = {**_pack(label="Written here"), "author": "the person"}
    judged = {
        # The arm record says so, wherever its file lives and whatever it holds.
        "flagged_own_file": (home / "packs" / "own.json", "own", True, _pack("own")),
        "flagged_community_file": (community, PAID, True, paid),
        "flagged_file_the_tick_cannot_read": (draft, PAID, True, {}),
        # The armed file is the installed one, whatever it holds now.
        "installed_file": (installed, PAID, False, paid),
        "installed_file_under_another_id": (installed, "renamed", False, paid),
        "installed_file_the_tick_cannot_read": (installed, PAID, False, {}),
        # A draft, a snapshot or a copy with the installed pack's content.
        "draft": (draft, PAID, False, paid),
        "draft_with_editor_state": (draft, PAID, False, {**paid, "editor": {"nodes": []}}),
        "draft_with_keys_in_another_order": (draft, PAID, False, _keys_reversed(paid)),
        "agent_snapshot": (home / "agent-packs" / ("1" * 64 + ".json"), PAID, False, paid),
        "copy_in_packs": (home / "packs" / f"{PAID}.json", PAID, False, paid),
        "copy_in_home": (home / f"{PAID}.json", PAID, False, paid),
        "copy_under_another_file_name": (home / "downloads" / "strategy.json", PAID, False, paid),
        # No folder name other than packs/community/ says a copy is free.
        "copy_in_a_tests_fixtures_folder": (home / "tests" / "fixtures" / f"{PAID}.json", PAID, False, paid),
        # A path that cannot be resolved says nothing; the content decides.
        "copy_at_an_unusable_path": ("bad\x00path.json", PAID, False, paid),
    }
    not_judged = {
        # A community pack file is told apart by where it lives, whatever it holds.
        "community_file": (community, PAID, False, paid),
        # Other content is not the paid pack, whatever its id.
        "written_under_the_paid_id": (draft, PAID, False, written_here),
        "edited_copy": (draft, PAID, False, _with_risk(paid, max_account_pct=40)),
        "renamed_copy": (draft, "paid-sma-copy", False, {**paid, "id": "paid-sma-copy"}),
        "id_differs_by_case": (draft, PAID.upper(), False, {**paid, "id": PAID.upper()}),
        "own_draft": (home / "drafts" / "mine" / ("2" * 64 + ".json"), "mine", False, _pack("mine")),
        "own_file": (home / "packs" / "mine.json", "mine", False, _pack("mine")),
        "own_pack_at_an_unusable_path": ("bad\x00path.json", "mine", False, _pack("mine")),
        # What the tick could not read, and what cannot be serialised, matches nothing.
        "file_the_tick_cannot_read": (draft, PAID, False, {}),
        "missing_file": (home / "gone" / f"{PAID}.json", PAID, False, {}),
        "editor_state_only": (draft, PAID, False, {"editor": {"nodes": []}}),
        "not_an_object": (draft, PAID, False, [paid]),
        "not_serialisable": (draft, PAID, False, _with_risk(paid, max_account_pct=Decimal(50))),
        "nested_too_deep": (draft, PAID, False, {**paid, "parameters": _nested(100_000)}),
    }
    for state, covering in (("covering", True), ("revoked", False), ("absent", False), ("unreadable", False)):
        _apply(home, state)
        gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)
        for name, (path, pack_id, flag, pack) in judged.items():
            record = _record(home, path, pack_id=pack_id, flag=flag)
            assert gate.blocks_arm(record, pack) is (not covering), (state, name)
        for name, (path, pack_id, flag, pack) in not_judged.items():
            assert gate.blocks_arm(_record(home, path, pack_id=pack_id, flag=flag), pack) is False, (state, name)
        # The license-only answer is unchanged.
        assert gate.blocks_entries(True) is (not covering)
        assert gate.blocks_entries(False) is False

    # With no paid pack installed, only the record and the path can say so.
    installed.unlink()
    gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)
    assert gate.blocks_arm(_record(home, draft), paid) is False
    assert gate.blocks_arm(_record(home, draft, flag=True), paid) is True
    assert gate.blocks_arm(_record(home, installed, pack_id="renamed"), {}) is True


@pytest.mark.parametrize("how", BROKEN)
def test_gate_takes_no_content_from_an_installed_file_it_cannot_read_as_a_pack(how, home, monkeypatch, request):
    installed = _install_paid(home)
    _install_paid(home, "paid-two", pair=OTHER_PAIR)
    _break_install(home, how, monkeypatch, request)
    _apply(home, "revoked")
    draft = home / "drafts" / PAID / ("0" * 64 + ".json")

    gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)

    # Nothing to compare: neither a draft with what the file held, nor a pack
    # the tick could not read, nor one with nothing but editor state.
    assert gate.blocks_arm(_record(home, draft), _pack()) is False
    assert gate.blocks_arm(_record(home, draft), {}) is False
    assert gate.blocks_arm(_record(home, draft), {"editor": {"nodes": []}}) is False
    # The installed file's own runs are still held by their record and their place.
    assert gate.blocks_arm(_record(home, installed), {}) is True
    assert gate.blocks_arm(_record(home, draft, flag=True), {}) is True
    # The other installed paid pack still holds its drafts.
    other = home / "drafts" / "paid-two" / ("1" * 64 + ".json")
    assert gate.blocks_arm(_record(home, other, pack_id="paid-two"), _pack("paid-two", pair=OTHER_PAIR)) is True


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="this platform has no FIFOs")
def test_gate_neither_waits_on_nor_drains_a_fifo_handed_to_it_as_an_installed_file(home, monkeypatch):
    """The gate judges what it opened, not only what the listing saw.

    The listing leaves out a path that is not a file (``Path.is_file``), but
    a file can become a FIFO between the listing and the read. The gate then
    neither waits for a writer, which would stop a tick that holds the venue
    lock, nor takes what is waiting in it.
    """
    other = _install_paid(home, "paid-two", pair=OTHER_PAIR)
    fifo = _catalogue_file(home)
    os.mkfifo(fifo)
    monkeypatch.setattr(kb_entitlements, "_license_gated_files", lambda _home: [fifo, other])
    _apply(home, "revoked")
    draft = home / "drafts" / PAID / ("0" * 64 + ".json")
    other_draft = home / "drafts" / "paid-two" / ("1" * 64 + ".json")

    def judged() -> tuple[bool, bool]:
        gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)
        return (
            gate.blocks_arm(_record(home, draft), _pack()),
            gate.blocks_arm(_record(home, other_draft, pack_id="paid-two"), _pack("paid-two", pair=OTHER_PAIR)),
        )

    # No writer: a read that waited for one would never return.
    assert _promptly(fifo, judged) == (False, True)

    # The paid pack waiting in it, a writer open: a read that took it would hold
    # the draft, or leave the FIFO empty.
    content = _canonical(_pack())
    reader_end, writer_end = _feed(fifo, content)
    try:
        assert _promptly(fifo, judged) == (False, True)
        assert os.read(reader_end, 4096) == content
    finally:
        os.close(writer_end)
        os.close(reader_end)
    assert stat.S_ISFIFO(os.lstat(fifo).st_mode)


@pytest.mark.parametrize("grow_before_open", [False, True], ids=["already_oversized", "grew_after_stat"])
def test_gate_skips_an_oversized_install_before_open_and_rechecks_the_handle(home, monkeypatch, grow_before_open):
    installed = _install_paid(home)
    limit = kb_entitlements.INSTALLED_PACK_MAX_BYTES
    if not grow_before_open:
        installed.write_bytes(b" " * (limit + 1))
    opened = []
    read = []
    real_read = os.read

    def observe_open(path, flags, *args, **kwargs):
        if path == installed:
            opened.append(path)
            if grow_before_open:
                installed.write_bytes(b" " * (limit + 1))
        return _REAL_OS_OPEN(path, flags, *args, **kwargs)

    def observe_read(fd, size):
        if os.path.samestat(os.fstat(fd), os.stat(installed)):
            read.append(size)
        return real_read(fd, size)

    monkeypatch.setattr(os, "open", observe_open)
    monkeypatch.setattr(os, "read", observe_read)
    assert kb_entitlements._read_installed_file(installed) is None
    assert opened == ([installed] if grow_before_open else [])
    assert read == []


def test_gate_reads_an_installed_file_of_at_most_its_limit_and_never_past_it(home, monkeypatch):
    """A file of up to ``INSTALLED_PACK_MAX_BYTES`` is compared; a larger one is never read.

    A file that grows after the gate checks its size is read one byte past
    the limit, no further, and gives no digest.
    """
    limit = kb_entitlements.INSTALLED_PACK_MAX_BYTES
    # The bound the agent tools put on a pack file, far above any pack this build ships.
    assert limit == MAX_PACK_BYTES == 1024 * 1024
    installed = _install_paid(home)
    raw = installed.read_bytes()
    _apply(home, "revoked")
    draft = home / "drafts" / PAID / ("0" * 64 + ".json")
    read: list[int] = []
    real_read = os.read

    def counting_read(fd: int, size: int) -> bytes:
        data = real_read(fd, size)
        with contextlib.suppress(OSError):
            if os.path.samestat(os.fstat(fd), os.stat(installed)):
                read.append(len(data))
        return data

    monkeypatch.setattr(os, "read", counting_read)

    def held(content: bytes) -> bool:
        installed.write_bytes(content)
        read.clear()
        return kb_entitlements.entry_gate(home, now=LIVE_NOW).blocks_arm(_record(home, draft), _pack())

    # The pack padded with whitespace to the limit is read whole and compared.
    assert held(raw + b" " * (limit - len(raw))) is True
    assert sum(read) == limit
    # One byte more, or far more, and it is never read.
    for size in (limit + 1, 16 * limit):
        assert held(raw + b" " * (size - len(raw))) is False
        assert read == []

    # Grow the file after both the path and the open handle have been checked.
    real_fstat = os.fstat

    def fstat_before_it_grew(fd: int) -> os.stat_result:
        info = real_fstat(fd)
        if info.st_size == len(raw) and os.path.samestat(info, os.stat(installed)):
            with installed.open("ab") as stream:
                stream.write(b" " * (16 * limit))
        return info

    monkeypatch.setattr(os, "fstat", fstat_before_it_grew)
    assert held(raw) is False
    assert installed.stat().st_size == len(raw) + 16 * limit
    assert sum(read) == limit + 1


def _symlink_or_skip(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a symlink here: {exc}")


def test_gate_judges_where_an_armed_file_resolves_not_the_folder_it_is_named_in(home):
    installed = _install_paid(home)
    community = home / "packs" / "community" / f"{PAID}.json"
    community.parent.mkdir(parents=True)
    shutil.copyfile(installed, community)
    # A link in packs/community/ to the installed file is the installed file.
    into_the_catalogue = home / "packs" / "community" / "linked.json"
    _symlink_or_skip(into_the_catalogue, installed)
    # A link anywhere else to a community file is that community file.
    into_community = home / "links" / f"{PAID}.json"
    _symlink_or_skip(into_community, community)
    _apply(home, "revoked")

    gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)

    assert gate.blocks_arm(_record(home, into_the_catalogue), _pack()) is True
    assert gate.blocks_arm(_record(home, into_community), _pack()) is False


def test_gate_judges_an_armed_file_in_a_symlink_loop_without_raising(home):
    """``Path.resolve`` raises RuntimeError on a symlink loop on Python 3.10 to 3.12; the gate never does."""
    _install_paid(home)
    loop = home / "drafts" / PAID / "loop.json"
    _symlink_or_skip(loop, loop)
    _apply(home, "revoked")

    gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)

    # The tick loads such a file as {}: nothing to match, unless the record says so.
    assert gate.blocks_arm(_record(home, loop), {}) is False
    assert gate.blocks_arm(_record(home, loop, flag=True), {}) is True
    # Its place says nothing, so content would decide.
    assert gate.blocks_arm(_record(home, loop), _pack()) is True


# Values the draft store and the gate must serialise alike.
CANONICAL_CASES: dict[str, dict] = {
    "pack": _pack(),
    "with_editor_state": {**_pack(), "editor": {"nodes": [{"id": "n1", "x": 1.5}]}},
    "keys_unsorted_at_every_level": {"b": {"z": 1, "a": [3, {"y": None, "c": True}]}, "a": "x"},
    "non_ascii": {"id": "café", "label": "Ünïcödé ✓ 日本  ", "author": "\U0001f600"},
    "floats": {"a": 0.1, "b": -0.0, "c": 1e300, "d": 1.0, "e": 5e-324},
    "not_finite": {"a": float("nan"), "b": float("inf"), "c": float("-inf")},
    "integers_and_literals": {"a": 10**200, "b": -1, "c": True, "d": False, "e": None},
    "editor_below_the_top_is_kept": {"a": {"editor": 1}, "editor": 2},
    "empty": {},
}


def test_gate_serialises_a_pack_exactly_as_the_draft_store_does(home):
    for name, pack in CANONICAL_CASES.items():
        assert kb_entitlements._canonical_pack_bytes(pack) == kb_strategy._canonical_bytes(pack), name
    # An unchanged draft's revision id is the digest the gate compares.
    revision_id = _saved_draft(home, {**_pack(), "editor": {"nodes": []}})
    assert revision_id == kb_entitlements._content_digest(_pack())


def test_gate_writes_nothing_and_reads_the_files_settings_lists(home):
    _install_paid(home)
    _apply(home, "revoked")
    before = sorted((p.relative_to(home).as_posix(), p.read_bytes()) for p in home.rglob("*") if p.is_file())

    gate = kb_entitlements.entry_gate(home, now=LIVE_NOW)
    assert gate.blocks_arm(_record(home, home / "drafts" / PAID / "r.json"), _pack()) is True

    after = sorted((p.relative_to(home).as_posix(), p.read_bytes()) for p in home.rglob("*") if p.is_file())
    assert after == before
    # Settings lists, by id, the installed paid files whose content the tick compares.
    assert kb_entitlements.license_gated_packs(home) == [PAID]


# --------------------------------------------- how the hold is shown


def test_the_hold_is_journaled_printed_and_shown_as_a_license_hold(home, fresh_keyring, capsys):
    venue, feed = _opened_while_covered(home, _draft_by_revision)
    _apply(home, "revoked")
    _paper_tick(home, venue, feed, HOLD)
    _paper_tick(home, venue, feed, EXIT)
    capsys.readouterr()

    detail = _paper_tick(home, venue, feed, REENTRY)

    # The journal: the entry signal, held by the license, nothing bought. A
    # license hold is not a refusal code.
    assert detail["reason"] == "entry"
    assert detail["entries_blocked"] is True
    assert detail["entry_qty"] == "0"
    assert detail["intent_refused"] is None
    assert detail["entries_paused"] is False
    # One line for the tick.
    assert capsys.readouterr().out.count(LICENSE_HOLD_LINE) == 1
    # The paper run's health reads it as blocked.
    app, headers = _api(home)
    status, body = _get(app, f"/api/v1/paper/health?venue={VENUE}&pair={PAIR}", headers=headers)
    assert status == 200, body
    health = json.loads(body)
    assert (health["pack_id"], health["state"]) == (PAID, "blocked")
    # The forward ledger carries the flag its Detail reads as "new buys blocked by the license".
    [last] = [
        e
        for e in project_forward_paper_ledger(home)["events"]
        if e["kind"] == "tick" and e["pack"] == PAID and e["detail"].get("reason") == "entry"
    ][-1:]
    assert last["detail"]["entries_blocked"] is True


# ------------------------------------- a revocation reaches the tick


class _Transport:
    """The license server's reply, handed over without a network."""

    def __init__(self, response: dict) -> None:
        self.response = response
        self.posts: list[str] = []

    def post(self, url: str, body: dict, headers: dict) -> dict:
        self.posts.append(url)
        return self.response


@pytest.fixture
def sign(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Callable[[object], dict]:
    """Trust a throwaway DEV key for signed payloads; return a signer of canonical JSON."""
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    keys = tmp_path_factory.mktemp("license-keys")
    pub_line = base64.urlsafe_b64encode(public).rstrip(b"=").decode("ascii")
    (keys / "license-test.pub").write_text(f"# DEV\n{pub_line}\n", encoding="utf-8")
    monkeypatch.setattr(kb_license, "_KEYS_DIR", keys)
    monkeypatch.delenv("KRELLBOT_RELEASE", raising=False)

    def signed(document: object) -> dict:
        payload = json.dumps(document, sort_keys=True, separators=(",", ":"))
        sig = base64.urlsafe_b64encode(private.sign(payload.encode("utf-8"))).rstrip(b"=").decode("ascii")
        return {"payload": payload, "sig": sig}

    return signed


def _verified_catalogue(home, pack, sign):
    from krellbot.application.pack_evidence import local_pack_sha256
    from krellbot.application.pack_library import catalogue_envelope_path

    document = {
        "catalogue_version": "provenance-test",
        "packs": [{"id": pack["id"], "tier": "paid", "pack_sha256": local_pack_sha256(pack)}],
    }
    proof = catalogue_envelope_path(home)
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_text(json.dumps({"schema_version": "1", **sign(document)}), encoding="utf-8")
    return proof


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("loss", ["revoked", "lapsed"])
def test_verified_paid_copy_keeps_its_entry_hold_after_the_proof_is_gone(home, fresh_keyring, sign, legacy, loss):
    _apply(home, "covering")
    paid = _pack()
    if not legacy:
        proof = _verified_catalogue(home, paid, sign)
    _paper_arm_api(home, revision_id=_saved_draft(home, paid))
    [armed] = kb_config.load_config(home).armed
    assert armed.requires_license is (not legacy)
    if legacy:
        proof = _verified_catalogue(home, paid, sign)
    feed = _Feed(CROSS)
    venue = _paper_venue(home, feed)
    assert Decimal(_paper_tick(home, venue, feed, ENTRY)["entry_qty"]) > 0
    held = venue.owned_qty(PAIR)
    assert kb_config.load_config(home).armed[0].requires_license

    proof.unlink()
    _apply(home, loss)
    venue.cancel_stops(PAIR)
    assert _paper_tick(home, venue, feed, HOLD)["entries_blocked"] is True
    assert [o.qty for o in venue.snapshot().open_orders if o.stop_price is not None] == [held]
    assert Decimal(_paper_tick(home, venue, feed, EXIT)["exit_qty"]) == held
    detail = _paper_tick(home, venue, feed, REENTRY)
    assert detail["entries_blocked"] is True
    assert Decimal(detail["entry_qty"]) == 0


@pytest.mark.parametrize("evidence", ["missing", "bad_signature", "other_revision"])
def test_unverified_legacy_copy_is_not_backfilled(home, fresh_keyring, sign, evidence):
    paid = _pack()
    _apply(home, "revoked")
    _paper_arm_api(home, revision_id=_saved_draft(home, paid))
    if evidence != "missing":
        proof = _verified_catalogue(home, _pack(sma=3) if evidence == "other_revision" else paid, sign)
        if evidence == "bad_signature":
            data = json.loads(proof.read_text(encoding="utf-8"))
            data["payload"] += " "
            proof.write_text(json.dumps(data), encoding="utf-8")
    feed = _Feed(CROSS)
    detail = _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)
    assert detail["entries_blocked"] is False
    assert not kb_config.load_config(home).armed[0].requires_license


def test_paid_flag_survives_backup_and_restore_without_catalogue_evidence(home, fresh_keyring, sign, tmp_path):
    from krellbot.storage import home_backup

    _apply(home, "covering")
    paid = _pack()
    proof = _verified_catalogue(home, paid, sign)
    _paper_arm_api(home, revision_id=_saved_draft(home, paid))
    proof.unlink()
    _apply(home, "revoked")
    archive = tmp_path / "backup.tar.gz"
    restored = tmp_path / "restored"
    home_backup.create(home, archive, now=ARMED_AT)
    home_backup.restore(archive, restored)
    [armed] = kb_config.load_config(restored).armed
    assert armed.requires_license
    assert kb_entitlements.entry_gate(restored, now=LIVE_NOW).blocks_arm(armed, paid)


def test_backfill_write_failure_holds_only_new_entries(home, fresh_keyring, sign, monkeypatch):
    _apply(home, "covering")
    paid = _pack()
    _paper_arm_api(home, revision_id=_saved_draft(home, paid))
    feed = _Feed(CROSS)
    venue = _paper_venue(home, feed)
    held = Decimal(_paper_tick(home, venue, feed, ENTRY)["entry_qty"])
    assert held > 0
    _verified_catalogue(home, paid, sign)

    def fail_provenance_save(destination, arms):
        raise OSError("provenance write failed")

    monkeypatch.setattr(kb_config, "save_paid_provenance", fail_provenance_save)
    venue.cancel_stops(PAIR)
    detail = _paper_tick(home, venue, feed, HOLD)
    assert detail["entries_blocked"] is True
    assert [o.qty for o in venue.snapshot().open_orders if o.stop_price is not None] == [held]
    assert Decimal(_paper_tick(home, venue, feed, EXIT)["exit_qty"]) == held
    assert not kb_config.load_config(home).armed[0].requires_license


def test_backfill_uses_the_recorded_revision_not_an_edited_path(home, fresh_keyring, sign):
    _apply(home, "revoked")
    _paper_arm_api(home, revision_id=_saved_draft(home, _pack(sma=3)))
    [armed] = kb_config.load_config(home).armed
    paid = _pack()
    Path(armed.pack_path).write_bytes(_canonical(paid))
    _verified_catalogue(home, paid, sign)
    feed = _Feed(CROSS)
    detail = _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)
    assert detail["entries_blocked"] is True
    assert not kb_config.load_config(home).armed[0].requires_license


@pytest.mark.parametrize("legacy", [False, True])
def test_apply_keeps_verified_paid_identity_on_the_same_run(home, fresh_keyring, sign, legacy):
    from krellbot.application.paper import PaperService

    _apply(home, "revoked")
    original = _pack()
    if not legacy:
        proof = _verified_catalogue(home, original, sign)
    _paper_arm_api(home, revision_id=_saved_draft(home, original))
    [armed] = kb_config.load_config(home).armed
    assert armed.requires_license is (not legacy)
    if legacy:
        proof = _verified_catalogue(home, original, sign)
    else:
        proof.unlink()
    path = home / "formatted-paid-copy.json"
    raw = json.dumps(original, indent=2).encode("utf-8")
    path.write_bytes(raw)
    result = PaperService(home=home).apply_revision(path, venue=VENUE, pair=PAIR, running_revision_id=armed.pack_sha256)

    assert result.ok, result
    [applied] = kb_config.load_config(home).armed
    assert applied.pack_sha256 != armed.pack_sha256
    assert applied.requires_license
    assert kb_entitlements.entry_gate(home, now=LIVE_NOW).blocks_arm(applied, original)


def test_provenance_save_refuses_a_changed_or_removed_revision(home, fresh_keyring):
    _paper_arm_api(home, revision_id=_saved_draft(home, _pack()))
    [armed] = kb_config.load_config(home).armed
    path = kb_config.config_path(home)
    current = json.loads(path.read_text(encoding="utf-8"))
    current["armed"][0]["pack_sha256"] = "b" * 64
    path.write_text(json.dumps(current), encoding="utf-8")
    assert not kb_config.save_paid_provenance(home, [armed])
    assert not kb_config.load_config(home).armed[0].requires_license
    current["armed"] = []
    path.write_text(json.dumps(current), encoding="utf-8")
    assert not kb_config.save_paid_provenance(home, [armed])
    assert kb_config.load_config(home).armed == []


def test_copy_of_a_signed_install_keeps_paid_identity_without_the_source(home, fresh_keyring, sign):
    from krellbot.application.license_activation import paid_install_envelope_path

    key = "fixture-activation-key"
    _apply(home, "covering")
    paid = _pack()
    transport = _Transport(sign({"packs": [{"pack": paid}]}))
    assert license_activation.install_catalog(
        home, key, transport=transport, url="https://license.example.test/v1/catalog"
    )
    proof = paid_install_envelope_path(home)
    assert key not in proof.read_text(encoding="utf-8")
    _draft_by_revision(home)
    assert kb_config.load_config(home).armed[0].requires_license
    _catalogue_file(home).unlink()
    proof.unlink()
    _apply(home, "revoked")
    feed = _Feed(CROSS)
    detail = _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)
    assert detail["entries_blocked"] is True
    assert Decimal(detail["entry_qty"]) == 0


@pytest.mark.parametrize("key", ["fixture-activation-key", "fixture-é-activation-key"])
def test_signed_install_does_not_write_a_pack_or_envelope_that_echoes_the_key(home, sign, key):
    from krellbot.application.license_activation import paid_install_envelope_path

    transport = _Transport(sign({"packs": [{"pack": _pack(label=key)}]}))
    assert not license_activation.install_catalog(
        home, key, transport=transport, url="https://license.example.test/v1/catalog"
    )
    assert not _catalogue_file(home).exists()
    assert not paid_install_envelope_path(home).exists()


def test_a_store_revocation_reaches_the_tick_through_the_next_verified_refresh(home, fresh_keyring, sign, capsys):
    """Redeem installs the catalogue; a full refund revokes the license (D5); the next verified refresh stops new buys.

    In this build only a redeem refreshes the cache (refreshing on its own is
    M46.B4); this calls ``license.refresh`` as a redeem does.
    """
    key = "test-license-key"
    url = "https://license.example.test/v1/license"
    catalogue = _Transport(sign({"packs": [{"pack": _pack()}]}))
    assert license_activation.install_catalog(
        home, key, transport=catalogue, url="https://license.example.test/v1/catalog"
    )
    assert _catalogue_file(home).read_bytes() == _canonical(_pack())
    kb_license.refresh(home, key=key, url=url, transport=_Transport(sign(STATES["covering"])), now=LIVE_NOW)

    _paper_arm_api(home, revision_id=_saved_draft(home))
    feed = _Feed(CROSS)
    venue = _paper_venue(home, feed)
    assert Decimal(_paper_tick(home, venue, feed, ENTRY)["entry_qty"]) > 0
    held = venue.owned_qty(PAIR)

    # The store revokes the license; the next verified refresh writes it here.
    revoked = {"status": "revoked", "period_end": LIVE_NOW, "grace_until": FAR}
    kb_license.refresh(home, key=key, url=url, transport=_Transport(sign(revoked)), now=LIVE_NOW)
    assert json.loads(kb_license.cache_path(home).read_text(encoding="utf-8"))["status"] == "revoked"

    venue.cancel_stops(PAIR)
    assert _paper_tick(home, venue, feed, HOLD)["entries_blocked"] is True
    assert [o.qty for o in venue.snapshot().open_orders if o.stop_price is not None] == [held]
    assert Decimal(_paper_tick(home, venue, feed, EXIT)["exit_qty"]) == held
    detail = _paper_tick(home, venue, feed, REENTRY)
    assert detail["entries_blocked"] is True
    assert Decimal(detail["entry_qty"]) == 0
    assert venue.owned_qty(PAIR) == 0
