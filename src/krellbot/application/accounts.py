"""One account per venue, as the workstation knows it today (M32.8).

``build_accounts_overview`` answers ``GET /api/v1/accounts``: one row per venue
in the venue capability matrix (``application.venue_capabilities``, the one
list of venues), in the matrix's order. Each venue has one account today: one
key pair in the OS keychain and one paper wallet. A row says:

* ``key``: whether a key is stored, yes or no. Read through the keys status
  path, ``keys_onboarding.connection_status`` with ``include_balances=False``,
  for the venues the workstation adds keys for (the matrix's
  ``keys.web_onboarding``). The keyring has no presence check, so that path
  reads the stored key and secret, each slot once per read; both stay inside
  ``keys_onboarding`` and neither, nor the keychain's name, is in the answer.
  No venue is built, nothing is signed and nothing reaches the network: live
  balances need a signed read, so none are read or shown. Other venues read
  ``not_checked``: key variables and key files are not part of that path.
* ``paper_wallet``: the free cash in the venue's paper wallet,
  ``<home>/run/paper-<venue>.json``, read as ``GET /api/v1/paper/capital``
  reads it (``paper._read_paper_wallet`` and ``paper._capital_free_cash``):
  Decimal in, an exact decimal string out, ``None`` for a stored balance that
  is not an amount of at least zero. Listed for the asset the wallet starts
  with, then the quote asset of each paper run armed on the venue, in config
  order; a missing balance is 0, as the tick reads it. ``none_yet`` before
  the first market check makes the wallet, ``unreadable``, or
  ``not_offered`` where this build has no paper trading.
* ``armed``: the runs armed on the venue in ``config.json``
  (``config.load_config``), in config order, each named by pack and pair and
  said to be ``paper`` or ``live``. Any other stored mode reads ``unknown``,
  never paper.
* ``last_tick``: the venue's last market check (``supervise.last_tick_ts``),
  ``stale`` exactly when the ``scheduler_stale`` alert names the venue
  (``alerts.collect_scheduler``, unchanged), with that alert's last tick.
  ``no_tick_yet`` while an armed venue has none, ``not_armed`` without a run,
  ``unknown`` when the journal cannot be read.

Runs on a venue the matrix does not list are named in ``unlisted_runs``;
``unreadable_runs`` counts the armed entries ``config.load_config`` cannot
read. A ``config.json`` that cannot be read at all, or is not an object with
an ``armed`` list, raises ``AccountsConfigUnreadable`` before anything else
is read. Read-only: it writes nothing.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from krellbot import config as kb_config
from krellbot import keys_onboarding
from krellbot.application import alerts, venue_capabilities
from krellbot.application.paper import (
    CAPITAL_WALLET_UNREADABLE,
    _capital_free_cash,
    _exact,
    _read_paper_wallet,
    base_quote,
)
from krellbot.service import supervise
from krellbot.venues.paper import _seed_quote_asset

SCHEMA_VERSION = "1"

CODE_ACCOUNTS_CONFIG_UNREADABLE = "accounts_config_unreadable"
ACCOUNTS_CONFIG_UNREADABLE_MESSAGE = (
    "Krellbot can't read config.json, the file that lists armed runs, so it can't show accounts."
)
CODE_ACCOUNTS_UNAVAILABLE = "accounts_unavailable"
ACCOUNTS_UNAVAILABLE_MESSAGE = "Krellbot could not read the accounts overview."

# Whether a key is stored. ``stored`` is True, False, or None when not known.
KEY_STORED = "stored"
KEY_NONE = "none"
KEY_INCOMPLETE = "incomplete"
KEY_UNKNOWN = "unknown"
KEY_NOT_CHECKED = "not_checked"
# The paper wallet.
WALLET_OK = "ok"
WALLET_NONE_YET = "none_yet"
WALLET_UNREADABLE = "unreadable"
WALLET_NOT_OFFERED = "not_offered"
# A run's mode, as the overview names it.
MODE_PAPER = "paper"
MODE_LIVE = "live"
MODE_UNKNOWN = "unknown"
# The last market check.
TICK_OK = "ok"
TICK_STALE = "stale"
TICK_NONE_YET = "no_tick_yet"
TICK_UNKNOWN = "unknown"
TICK_NOT_ARMED = "not_armed"

# ``connection_status``'s answer for an empty keychain entry (a ``keys_onboarding.SAFE_MESSAGES`` text).
_NO_KEY_STORED = "no key stored"
# What reading a home file or the journal can raise: anything else is a failure of the read itself.
_READ_ERRORS = (OSError, ValueError, ArithmeticError, TypeError, AttributeError, RecursionError)


class AccountsConfigUnreadable(Exception):
    """``config.json`` exists but cannot be read, or is not an object with an ``armed`` list."""

    code = CODE_ACCOUNTS_CONFIG_UNREADABLE


def build_accounts_overview(
    home: Path,
    *,
    keys_venues: frozenset[str] | set[str],
    get_keyring: Callable[[], object],
    now: int,
) -> dict:
    """One row per venue in the matrix: key stored, paper cash, armed runs and last market check.

    ``keys_venues`` are the venues the workstation adds keys for (``api.app.KEYS_VENUES``),
    ``get_keyring`` returns the keyring backend the keys routes use, and ``now`` is the read time in
    unix seconds. Raises ``AccountsConfigUnreadable`` for a damaged ``config.json``, before the
    keychain is opened.
    """

    home = Path(home)
    records, unreadable = _armed_records(home)
    rows = venue_capabilities.build_venue_capability_matrix(keys_venues=keys_venues)["venues"]
    listed = {row["venue"] for row in rows}
    armed: dict[str, list[kb_config.ArmedPack]] = {}
    unlisted: list[dict] = []
    for record in records:
        if record.venue in listed:
            armed.setdefault(record.venue, []).append(record)
        else:
            unlisted.append({"venue": record.venue, **_run(record)})
    keys = _keys([row["venue"] for row in rows if row["keys"]["web_onboarding"] is True], get_keyring)
    ticks = _last_ticks(home, [row["venue"] for row in rows if row["venue"] in armed], now=now)

    venues: list[dict] = []
    for row in rows:
        venue = row["venue"]
        runs = armed.get(venue, [])
        venues.append(
            {
                "venue": venue,
                "key": keys.get(venue, {"state": KEY_NOT_CHECKED, "stored": None}),
                "paper_wallet": _paper_wallet(home, venue, offered=row["paper"] is True, runs=runs),
                "armed": {"count": len(runs), "runs": [_run(record) for record in runs]},
                "last_tick": ticks.get(venue, {"state": TICK_NOT_ARMED, "ts": None}),
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "venues": venues,
        "unlisted_runs": unlisted,
        "unreadable_runs": unreadable,
    }


def _armed_records(home: Path) -> tuple[list[kb_config.ArmedPack], int]:
    """``(config.load_config's records in config order, entries it could not read)``; none without a file.

    ``load_config`` reads an unparseable file, or one that is not an object, as an empty config, and
    an ``armed`` value that is not a list as nothing armed. Here each of those is damage, as is
    anything ``load_config`` raises on: ``AccountsConfigUnreadable``.
    """

    path = kb_config.config_path(home)
    if not path.exists():
        return [], 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        config = kb_config.load_config(home)
    except _READ_ERRORS:
        raise AccountsConfigUnreadable from None
    entries = raw.get("armed", []) if isinstance(raw, dict) else None
    if not isinstance(entries, list) or config.loaded is None:
        raise AccountsConfigUnreadable
    return list(config.armed), len(config.unread)


def _run(record: kb_config.ArmedPack) -> dict:
    """A run as the overview names it: pack, pair, and paper, live or unknown. Nothing else of the record."""

    mode = record.mode if record.mode in (MODE_PAPER, MODE_LIVE) else MODE_UNKNOWN
    return {"pack_id": record.pack_id, "pair": record.pair, "mode": mode}


def _keys(venues: list[str], get_keyring: Callable[[], object]) -> dict[str, dict]:
    """Whether each venue has a key stored, through the keys status path without its balance read."""

    if not venues:
        return {}
    try:
        backend = get_keyring()
    except Exception:  # noqa: BLE001 — a keychain that cannot be opened reads "unknown", never its text.
        backend = None
    return {venue: _key(venue, backend) for venue in venues}


def _key(venue: str, backend: object) -> dict:
    if backend is None:
        return {"state": KEY_UNKNOWN, "stored": None}
    try:
        status = keys_onboarding.connection_status(venue, keyring_backend=backend, include_balances=False)
    except Exception:  # noqa: BLE001 — any keychain failure reads "unknown", never its text.
        return {"state": KEY_UNKNOWN, "stored": None}
    if status.present:
        return {"state": KEY_STORED, "stored": True}
    if status.corrupt:
        return {"state": KEY_INCOMPLETE, "stored": False}
    if status.message == _NO_KEY_STORED:
        return {"state": KEY_NONE, "stored": False}
    return {"state": KEY_UNKNOWN, "stored": None}


def _paper_wallet(home: Path, venue: str, *, offered: bool, runs: list[kb_config.ArmedPack]) -> dict:
    """The venue's paper wallet free cash, per asset, as ``GET /api/v1/paper/capital`` reads it."""

    if not offered:
        return {"state": WALLET_NOT_OFFERED, "cash": []}
    if not (Path(home) / "run" / f"paper-{venue}.json").exists():
        return {"state": WALLET_NONE_YET, "cash": []}
    wallet = _read_paper_wallet(home, venue)
    assets = [_seed_quote_asset(venue)]
    for record in runs:
        quote = base_quote(record.pair)[1]
        if record.mode == MODE_PAPER and quote and quote not in assets:
            assets.append(quote)
    cash: list[dict] = []
    for asset in assets:
        state, free = _capital_free_cash(wallet, asset)
        if state == CAPITAL_WALLET_UNREADABLE:
            return {"state": WALLET_UNREADABLE, "cash": []}
        cash.append({"asset": asset, "free": _exact(free)})
    return {"state": WALLET_OK, "cash": cash}


def _last_ticks(home: Path, venues: list[str], *, now: int) -> dict[str, dict]:
    """Each armed venue's last market check, overdue exactly when ``scheduler_stale`` names the venue."""

    if not venues:
        return {}
    try:
        stale = {
            alert.venue: alert.first_ts
            for alert in alerts.collect_scheduler(home, now=now)
            if alert.kind == alerts.KIND_SCHEDULER_STALE
        }
    except _READ_ERRORS:
        return {venue: {"state": TICK_UNKNOWN, "ts": None} for venue in venues}
    out: dict[str, dict] = {}
    for venue in venues:
        if venue in stale:
            out[venue] = {"state": TICK_STALE, "ts": int(stale[venue])}
            continue
        try:
            last = supervise.last_tick_ts(home, venue)
        except _READ_ERRORS:
            out[venue] = {"state": TICK_UNKNOWN, "ts": None}
            continue
        out[venue] = {"state": TICK_NONE_YET, "ts": None} if last is None else {"state": TICK_OK, "ts": int(last)}
    return out
