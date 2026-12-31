"""Persisted alerts surface for the live-operations view.

Sources (all read-only):

  1. ``live_gate.kill_state`` — kill switch engaged ⇒ one critical
     ``kill_switch`` alert.
  2. ``<home>/ops.sqlite`` ledger rows of kind ``needs_reconcile`` —
     one critical ``needs_reconcile`` alert per ``coid`` (i.e. the
     payload's ``coid`` is the alert code). The store is opened only
     when ``path.exists()`` is true so collecting alerts never creates
     the database.
  3. Journal tick records whose ``detail.reason`` is
     ``live_refused`` or ``store_refused``, or whose ``detail`` carries
     an ``intent_refused`` or ``metadata_refusal`` key — one warning
     alert per ``(kind, code, venue, pair)`` triple, deduped with a
     count and ``first_ts`` / ``last_ts``. A ``metadata_refusal`` tick
     must never be a silent skip: it surfaces as an unacknowledged
     Operations alert.
  4. Scheduler / tick supervision (M16.3): durable ``service/last_error``
     ⇒ ``tick_failure``; armed venues whose last journal tick is older
     than ``doctor.TICK_STALE_SECONDS`` ⇒ ``scheduler_stale``.
  5. Unresolved order aging (M16.3): operational ledger orders awaiting
     reconcile whose age is at least ``UNRESOLVED_AGING_SECONDS`` ⇒
     ``unresolved_order_aging``.
  6. Restore fence (M16.3): kill switch engaged with the home-restore
     reason ⇒ typed ``restore_fence`` (in addition to ``kill_switch``).
  7. Feed freshness (M28.4): an armed feed whose latest candle read was
     older than two timeframes ⇒ ``feed_stale``. The rule
     (:func:`candle_is_fresh`) is the one ``/api/v1/paper/health`` and
     ``/api/v1/paper/fleet/freshness`` use.
  8. Stop repair without a rule price (M28.29): journal ticks that carry
     ``stop_price_unavailable`` (an owned position had no resting stop and
     the pack's stop rule gave no price, so the stop recorded at entry was
     re-placed, or none) ⇒ one critical ``stop_price_unavailable`` alert per
     (venue, pair), listed until acknowledged.
  9. Paper entries the tick could not fund (M30.6): journal ticks that carry
     ``entry_skipped`` (``insufficient_cash`` or ``minimum_not_met``) ⇒ one
     warning ``entry_skipped`` alert per (code, venue, pair), bucketed with
     the refusals of source 3: a count, ``first_ts`` and ``last_ts``.
 10. Venue rate-limit stops (M32.7): journal records of kind ``rate_limit``
     (the Kraken adapter writes one when three rate-limited private calls in
     a row stop a call; its ``detail`` is a string) ⇒ one warning
     ``rate_limited`` alert per venue: a count of every stop, ``last_ts``,
     and a ``first_ts`` from the first stop after the venue's latest ack
     (the first stop when none follows it).
 11. Stop cancels not confirmed (M46.K7): an armed run whose stop cancel
     record (``run.STOP_CANCEL_DIR``) is there ⇒ one critical
     ``stop_cancel_held`` alert per (venue, pair), dated from the record's
     last write, or 0 while that write is dated after the read
     (:func:`stop_cancel_holds`). The record holds the run's new buys and
     stop raises, and once a stop it names has left the book its exits,
     Close and stop repair too, until the venue's record of that stop is
     read; one that cannot be read holds all of them, and is listed too,
     naming no order.
 12. A broken license cache (M46.A7): a ``catalog/license-cache.json``
     the tick cannot read as a license cache
     (``entitlements.license_cache_fault``) ⇒ one warning
     ``license_cache_broken`` alert whose code names the file. The tick
     reads it as no license: paid catalogue packs open nothing new, while
     free packs, exits and stop repair run. It clears once the file reads
     again or is gone; a missing cache raises nothing. The diagnostic
     Operations section leaves this source out
     (``collect(..., read_license_cache=False)``).

Alerts are deduped, severity-sorted (critical first), and ordered by
``last_ts`` descending inside each severity band. Acknowledgements
persist in ``<home>/run/alerts-ack.json`` keyed by alert id; a new
occurrence with a greater ``last_ts`` un-acknowledges the alert. For the
ongoing ``scheduler_stale``, ``unresolved_order_aging``, ``feed_stale``,
``stop_price_unavailable`` and ``stop_cancel_held`` conditions the
occurrence is ``first_ts``, so an ack holds until the condition clears
and recurs (a rewritten stop cancel record is a new occurrence).
``tick_failure`` is dated from its ``last_error`` write, and
``license_cache_broken`` from the file's last change (0 when that time
is unknown or ahead of the read). A corrupt ack file is treated as empty
and overwritten on the next ack.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable
from collections.abc import Mapping as _Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Protocol

from krellbot import config as kb_config
from krellbot import journal as kb_journal
from krellbot import paths as kb_paths
from krellbot.application import live_gate, watch_activity
from krellbot.doctor import TICK_STALE_SECONDS

SCHEMA_VERSION = "1"
ACK_FILE = "alerts-ack.json"

REASON_LIVE_REFUSED = "live_refused"
REASON_STORE_REFUSED = "store_refused"
INTENT_REFUSED_KEY = "intent_refused"
METADATA_REFUSAL_KEY = "metadata_refusal"
# ``run.ENTRY_SKIPPED_KEY``: a paper entry signal the tick's sizing gates
# refused, for cash (``insufficient_cash``) or the pair's minimums
# (``minimum_not_met``). Its value is the code; the alert's kind is the key.
ENTRY_SKIPPED_KEY = "entry_skipped"
# ``run.RULES_KEPT_COPY`` and ``run.RULES_UNAVAILABLE``: a numbered paper run
# whose strategy file can't be read follows the copy kept when it started and
# holds new buys; with neither the file nor the copy it reads no candle, so its
# stop goes unchecked. Both are states, not one bar's events: the tick records
# each on every check while it lasts. An occurrence runs from the first record
# of a (venue, pair) that carries the code until a later record of that pair
# shows those rules read again (``_rules_read_again``), so its checks notify
# once, an ack holds while it lasts, and losing them again raises it again.
RULES_KEPT_CODE = "strategy_file_unreadable"
RULES_UNAVAILABLE_CODE = "strategy_rules_unavailable"
_RULES_LOST_CODES = (RULES_KEPT_CODE, RULES_UNAVAILABLE_CODE)

KIND_TICK_FAILURE = "tick_failure"
KIND_SCHEDULER_STALE = "scheduler_stale"
KIND_UNRESOLVED_ORDER_AGING = "unresolved_order_aging"
KIND_RESTORE_FENCE = "restore_fence"
KIND_FEED_STALE = "feed_stale"
FEED_STALE_CODE = "candle_stale"
# The tick-detail key ``run.tick`` journals when a stop repair has no price,
# and the kind and code of the alert it raises.
KIND_STOP_PRICE_UNAVAILABLE = "stop_price_unavailable"
STOP_PRICE_UNAVAILABLE_KEY = "stop_price_unavailable"
# The journal record kind ``venues/kraken`` writes when three rate-limited
# private calls in a row stop a call (``RateLimitStop``), and the kind and
# code of the alert it raises.
RATE_LIMIT_RECORD_KIND = "rate_limit"
KIND_RATE_LIMITED = "rate_limited"
RATE_LIMITED_CODE = "rate_limit_stop"
# An armed run held by its stop cancel record (``run.STOP_CANCEL_DIR``): the
# kind, and the code the tick journals for the hold (``run.STOP_CANCEL_UNRECONCILED``).
KIND_STOP_CANCEL_HELD = "stop_cancel_held"
STOP_CANCEL_HELD_CODE = "stop_cancel_unreconciled"
# A license cache file the tick reads as no license; the alert's code is the
# file's path under the home.
KIND_LICENSE_CACHE_BROKEN = "license_cache_broken"
# ``run.RECONCILED_REASON``: a record that accounts a reconciled intent's
# outcome, not a tick that maintained a stop.
_RECONCILED_REASON = "reconciled"
# ``run.CLOSE_REASON``: an operator's close. It sells at a bar, but no rule of the run decides it.
_CLOSE_REASON = "close"

# Unresolved orders older than this surface as operator-supervision alerts.
UNRESOLVED_AGING_SECONDS = 3600

# Pack timeframes the tick reads, in seconds. A candle read more than
# ``STALE_CANDLE_TIMEFRAMES`` timeframes after it opened is stale.
TIMEFRAME_SECONDS = {"1h": 3600, "4h": 14400, "1d": 86400}
STALE_CANDLE_TIMEFRAMES = 2

# Conditions that stay true between reads. Their ``last_ts`` is the read time
# (``now``) or the latest read that still shows them; the occurrence began at
# ``first_ts`` (the venue's last tick, the order's first stamp, the tick that
# first read a stale candle, the tick that first found no stop price, the
# stop cancel record's last write) and lasts until the condition clears.
_ONGOING_KINDS = frozenset(
    {
        KIND_SCHEDULER_STALE,
        KIND_UNRESOLVED_ORDER_AGING,
        KIND_FEED_STALE,
        KIND_STOP_PRICE_UNAVAILABLE,
        KIND_STOP_CANCEL_HELD,
    }
)

RESTORE_FENCE_REASON_PREFIX = "home restored"

SEVERITY_CRITICAL = "critical"
SEVERITY_WARNING = "warning"

OPS_DB_FILENAME = "ops.sqlite"


@dataclass(frozen=True)
class Alert:
    """One deduped alert row."""

    id: str
    kind: str
    severity: str
    code: str | None
    venue: str | None
    pair: str | None
    count: int
    first_ts: int
    last_ts: int
    acknowledged: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "severity": self.severity,
            "code": self.code,
            "venue": self.venue,
            "pair": self.pair,
            "count": self.count,
            "first_ts": self.first_ts,
            "last_ts": self.last_ts,
            "acknowledged": self.acknowledged,
        }


def _alert_id(kind: str, code: str | None, venue: str | None, pair: str | None) -> str:
    seed = json.dumps([kind, code, venue, pair], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _ack_path(home: Path) -> Path:
    return Path(home) / "run" / ACK_FILE


def _load_acks(home: Path) -> dict[str, int]:
    """Read the ack map. A missing or corrupt file yields {} so a corrupt
    file does not raise and the next ack overwrites it cleanly."""

    path = _ack_path(home)
    if not path.exists():
        return {}
    try:
        raw = path.read_bytes()
        decoded = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(decoded, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in decoded.items():
        if isinstance(k, str) and isinstance(v, int):
            out[k] = v
    return out


def acknowledged(home: Path, alert_id: str, occurrence_ts: int) -> bool | None:
    """Whether the ack file, read now, acknowledges this occurrence of the alert. None when the file cannot be read.

    ``_load_acks`` reads such a file as holding no ack, which suits a list. A send must not go out on that reading.
    """

    try:
        decoded = json.loads(_ack_path(home).read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(decoded, dict):
        return None
    ack_ts = decoded.get(alert_id)
    return isinstance(ack_ts, int) and ack_ts >= occurrence_ts


def _save_acks(home: Path, acks: dict[str, int]) -> None:
    run_dir = Path(home) / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(acks, sort_keys=True, separators=(",", ":")).encode("utf-8")
    kb_paths.atomic_write(_ack_path(home), payload, mode=0o600)


def _collect_kill_switch(home: Path, *, now: int) -> list[Alert]:
    state = live_gate.kill_state(home)
    if not state.engaged:
        return []
    ts = state.engaged_at if state.engaged_at is not None else now
    return [
        Alert(
            id=_alert_id("kill_switch", "kill_switch_engaged", None, None),
            kind="kill_switch",
            severity=SEVERITY_CRITICAL,
            code="kill_switch_engaged",
            venue=None,
            pair=None,
            count=1,
            first_ts=ts,
            last_ts=ts,
            acknowledged=False,
        )
    ]


def _collect_needs_reconcile(home: Path) -> list[Alert]:
    """Read ``<home>/ops.sqlite`` for ``needs_reconcile`` ledger rows.

    The store is opened only when the file exists; collecting alerts
    never creates the database. Any read failure yields a single
    ``store_fault`` critical alert; the file bytes are not modified
    (the helper only opens an existing file in read mode through
    :class:`OperationalStore`).
    """

    path = Path(home) / OPS_DB_FILENAME
    if not path.exists():
        return []
    # Imported lazily so the cold-path does not pull sqlite3 for tests
    # that never touch the database.
    from krellbot.storage.database import (
        OperationalStore,
        StoreBusy,
        StoreCorrupt,
    )

    store = OperationalStore(path)
    try:
        rows = store.read_ledger()
    except (StoreBusy, StoreCorrupt, sqlite3.Error, OSError) as exc:
        code = getattr(exc, "code", "store_error")
        code = code if isinstance(code, str) else "store_error"
        return [
            Alert(
                id=_alert_id("store_fault", code, None, None),
                kind="store_fault",
                severity=SEVERITY_CRITICAL,
                code=code,
                venue=None,
                pair=None,
                count=1,
                first_ts=0,
                last_ts=0,
                acknowledged=False,
            )
        ]

    from krellbot.execution.obligations import RESOLVED_KIND

    resolved: set[str] = set()
    for _id, kind, payload in rows:
        if kind != RESOLVED_KIND:
            continue
        try:
            record = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and isinstance(record.get("coid"), str):
            resolved.add(record["coid"])

    out: list[Alert] = []
    for _id, kind, payload in rows:
        if kind != "needs_reconcile":
            continue
        try:
            record = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        coid = record.get("coid")
        if not isinstance(coid, str) or not coid or coid in resolved:
            continue
        out.append(
            Alert(
                id=_alert_id("needs_reconcile", coid, None, None),
                kind="needs_reconcile",
                severity=SEVERITY_CRITICAL,
                code=coid,
                venue=None,
                pair=None,
                count=1,
                first_ts=0,
                last_ts=0,
                acknowledged=False,
            )
        )
    return out


def _read_journal_dicts(home: Path) -> list[dict]:
    """Read journal objects in file order, skipping unreadable records."""
    return kb_journal.read_records_lenient(home)


def _iter_journal_records(home: Path) -> list[tuple[int, str, dict, int | float | None]]:
    """Read every tick of every ``<home>/journal/*.jsonl`` file.

    Unparseable lines are skipped silently; the file must not be
    created on a missing home. Returns ``(ts, venue, detail_dict, bar)``
    tuples in the order the journal wrote them, ``bar`` being the candle
    the tick read (``_read_candle``).
    """

    out: list[tuple[int, str, dict, int | float | None]] = []
    for record in _read_journal_dicts(home):
        ts_raw = record.get("ts")
        kind = record.get("kind")
        venue = record.get("venue")
        detail = record.get("detail")
        if not isinstance(ts_raw, int):
            continue
        if kind != "tick":
            continue
        if not isinstance(venue, str):
            continue
        if not isinstance(detail, dict):
            continue
        out.append((ts_raw, venue, detail, _read_candle(record)))
    return out


def _rules_read_again(code: str, detail: dict, bar: float | None) -> bool:
    """Whether a record of the run's (venue, pair) shows the rules that ``code`` lost read again.

    Only a check reads rules, and only one that read a bar: a record of a
    reconciled order or an operator's close reads a bar but no rules, and a
    check cut short reads none. Any such check read some rules, so it ends
    ``strategy_rules_unavailable``, one that followed the copy included. Only
    one without a refusal ends ``strategy_file_unreadable``: every bar the
    copy decides carries one, its own hold or a hold set before or over it.
    So a lost file stays one occurrence while the copy is lost too; lost rules
    are raised beside it, and the copy coming back ends only those.
    """

    if bar is None or detail.get("reason") in (_RECONCILED_REASON, _CLOSE_REASON):
        return False
    return code == RULES_UNAVAILABLE_CODE or not detail.get(INTENT_REFUSED_KEY)


def _bucket_journal_refusal(
    buckets: dict[tuple[str, str | None, str | None, str | None], dict[str, object]],
    *,
    kind: str,
    code: str | None,
    venue: str,
    pair: str | None,
    ts: int,
) -> None:
    key = (kind, code, venue, pair)
    bucket = buckets.get(key)
    if bucket is None:
        bucket = {"count": 0, "first_ts": ts, "last_ts": ts}
        buckets[key] = bucket
    bucket["count"] = int(bucket["count"]) + 1
    first_ts = int(bucket["first_ts"])
    last_ts = int(bucket["last_ts"])
    if ts < first_ts:
        bucket["first_ts"] = ts
    if ts > last_ts:
        bucket["last_ts"] = ts


def _collect_journal_refusals(home: Path) -> list[Alert]:
    """Group ``live_refused`` / ``store_refused`` / ``intent_refused`` /
    ``metadata_refusal`` / ``entry_skipped`` records by ``(kind, code, venue, pair)``.

    A tick may carry more than one refusal key (for example
    ``intent_refused`` and ``metadata_refusal``); each non-null string
    key produces its own alert so a ``metadata_refusal`` is never a
    silent skip. ``entry_skipped`` recurs on every bar whose entry signal
    the tick cannot fund, like a held ``intent_refused``: each bar adds to
    the one alert's count and ``last_ts``, its ``first_ts`` stays, so it
    notifies once per occurrence and an ack holds until a later skip.
    Lost strategy rules are states instead (``_RULES_LOST_CODES``): each
    such alert counts and dates only its latest occurrence.
    """

    buckets: dict[tuple[str, str | None, str | None, str | None], dict[str, object]] = {}
    # The (code, venue, pair) whose lost rules were read again since that code's latest record.
    rules_back: set[tuple[str, str, str | None]] = set()
    for ts, venue, detail, bar in _iter_journal_records(home):
        reason = detail.get("reason")
        raw_pair = detail.get("pair")
        pair = raw_pair if isinstance(raw_pair, str) else None
        for lost_code in _RULES_LOST_CODES:
            lost = (INTENT_REFUSED_KEY, lost_code, venue, pair)
            if detail.get(INTENT_REFUSED_KEY) == lost_code:
                if (lost_code, venue, pair) in rules_back:
                    rules_back.discard((lost_code, venue, pair))
                    del buckets[lost]  # lost again: a new occurrence
            elif lost in buckets and _rules_read_again(lost_code, detail, bar):
                rules_back.add((lost_code, venue, pair))
        if reason == REASON_LIVE_REFUSED:
            raw_code = detail.get("code")
            code = raw_code if isinstance(raw_code, str) else None
            _bucket_journal_refusal(
                buckets,
                kind=REASON_LIVE_REFUSED,
                code=code,
                venue=venue,
                pair=pair,
                ts=ts,
            )
        elif reason == REASON_STORE_REFUSED:
            raw_code = detail.get("code")
            code = raw_code if isinstance(raw_code, str) else None
            _bucket_journal_refusal(
                buckets,
                kind=REASON_STORE_REFUSED,
                code=code,
                venue=venue,
                pair=pair,
                ts=ts,
            )
        intent_code = detail.get(INTENT_REFUSED_KEY)
        if isinstance(intent_code, str) and intent_code:
            _bucket_journal_refusal(
                buckets,
                kind=INTENT_REFUSED_KEY,
                code=intent_code,
                venue=venue,
                pair=pair,
                ts=ts,
            )
        metadata_code = detail.get(METADATA_REFUSAL_KEY)
        if isinstance(metadata_code, str) and metadata_code:
            _bucket_journal_refusal(
                buckets,
                kind=METADATA_REFUSAL_KEY,
                code=metadata_code,
                venue=venue,
                pair=pair,
                ts=ts,
            )
        skipped_code = detail.get(ENTRY_SKIPPED_KEY)
        if isinstance(skipped_code, str) and skipped_code:
            _bucket_journal_refusal(
                buckets,
                kind=ENTRY_SKIPPED_KEY,
                code=skipped_code,
                venue=venue,
                pair=pair,
                ts=ts,
            )

    out: list[Alert] = []
    for (kind, code, venue, pair), bucket in buckets.items():
        out.append(
            Alert(
                id=_alert_id(kind, code, venue, pair),
                kind=kind,
                severity=SEVERITY_WARNING,
                code=code,
                venue=venue,
                pair=pair,
                count=int(bucket["count"]),
                first_ts=int(bucket["first_ts"]),
                last_ts=int(bucket["last_ts"]),
                acknowledged=False,
            )
        )
    return out


def _collect_rate_limited(home: Path, acks: _Mapping[str, int]) -> list[Alert]:
    """Warn once per venue whose rate limit stopped a private call.

    ``venues/kraken`` journals one ``kind: "rate_limit"`` record each time
    three rate-limited private calls in a row stop a call. It is not a tick:
    its ``detail`` is the plain string ``"rate limit"``, so the record's kind,
    venue and time are the evidence and its ``detail`` is not read; an object
    detail counts the same.

    Each venue has one alert. Every stop adds to its count and its
    ``last_ts`` is the latest stop. Its ``first_ts`` dates the occurrence the
    notifier dedupes on: the first stop strictly after the venue's latest ack
    (``acks``) when one follows it, otherwise the first stop. A stop after an
    ack therefore opens a new occurrence even when no Operations or notifier
    pass saw the ack, and since the journal and the ack file fix it, a
    restart reads the same occurrence. A stop in the ack's own second counts
    as one the ack saw, as ``_apply_acks`` compares with ``>=``.
    """

    stops: dict[str, list[int]] = {}
    for record in _read_journal_dicts(home):
        if record.get("kind") != RATE_LIMIT_RECORD_KIND:
            continue
        ts = record.get("ts")
        venue = record.get("venue")
        if not isinstance(ts, int) or isinstance(ts, bool) or not isinstance(venue, str) or not venue:
            continue
        stops.setdefault(venue, []).append(ts)

    out: list[Alert] = []
    for venue, times in stops.items():
        alert_id = _alert_id(KIND_RATE_LIMITED, RATE_LIMITED_CODE, venue, None)
        ack_ts = acks.get(alert_id)
        after_ack = [ts for ts in times if ack_ts is not None and ts > ack_ts]
        out.append(
            Alert(
                id=alert_id,
                kind=KIND_RATE_LIMITED,
                severity=SEVERITY_WARNING,
                code=RATE_LIMITED_CODE,
                venue=venue,
                pair=None,
                count=len(times),
                first_ts=min(after_ack or times),
                last_ts=max(times),
                acknowledged=False,
            )
        )
    return out


def _occurrence_ts(alert: Alert) -> int:
    """The time of the latest event an ack must postdate.

    For an ongoing condition ``last_ts`` is the read time, so comparing an
    ack against it would revert the ack on the next poll. Its occurrence
    starts at ``first_ts`` and lasts until the condition clears.
    """

    if alert.kind in _ONGOING_KINDS or (alert.kind == INTENT_REFUSED_KEY and alert.code in _RULES_LOST_CODES):
        return alert.first_ts
    return alert.last_ts


def _apply_acks(alerts: list[Alert], acks: _Mapping[str, int]) -> list[Alert]:
    """Mark each alert acknowledged when the ack ts is ``>=`` its occurrence.

    A new occurrence (greater ``last_ts``, or a greater ``first_ts`` for an
    ongoing condition) un-acknowledges the alert, so the comparison uses
    ``>=`` so the alert stays acknowledged until a strictly later event
    arrives.
    """

    if not acks:
        return alerts
    out: list[Alert] = []
    for alert in alerts:
        ack_ts = acks.get(alert.id)
        acknowledged = ack_ts is not None and ack_ts >= _occurrence_ts(alert)
        out.append(
            Alert(
                id=alert.id,
                kind=alert.kind,
                severity=alert.severity,
                code=alert.code,
                venue=alert.venue,
                pair=alert.pair,
                count=alert.count,
                first_ts=alert.first_ts,
                last_ts=alert.last_ts,
                acknowledged=acknowledged,
            )
        )
    return out


def _order(alerts: list[Alert]) -> list[Alert]:
    return sorted(
        alerts,
        key=lambda a: (
            0 if a.severity == SEVERITY_CRITICAL else 1,
            -a.last_ts,
            a.kind,
        ),
    )


def _file_occurrence(kind: str, code: str, written_at: int | None, now: int) -> tuple[str, int]:
    """Preserve ordinary ids and keep undated writes separate from dated acknowledgements.

    A future timestamp distinguishes writes even while the clock cannot display
    it. Polling must not advance the occurrence. Without any timestamp, repeated
    observations of the same code cannot be distinguished from one another.
    """
    if written_at is not None and 0 < written_at <= int(now):
        return _alert_id(kind, code, None, None), written_at
    return _alert_id(kind, code, f"undated:{written_at}", None), 0


def _collect_tick_failure(home: Path, *, now: int) -> list[Alert]:
    """Surface a durable scheduler ``last_error`` as ``tick_failure``.

    The alert is dated from the ``last_error`` write, not from the read, so
    each write is one occurrence however often Operations polls. A write
    dated after the read (the clock moved back) is undated until the clock catches up.
    """

    from krellbot.service import supervise as kb_supervise

    message = kb_supervise.get_last_error(home)
    if message is None:
        return []
    code = message if len(message) <= 64 else message[:61] + "..."
    written_at = kb_supervise.last_error_ts(home)
    alert_id, occurred_at = _file_occurrence(KIND_TICK_FAILURE, code, written_at, now)
    return [
        Alert(
            id=alert_id,
            kind=KIND_TICK_FAILURE,
            severity=SEVERITY_CRITICAL,
            code=code,
            venue=None,
            pair=None,
            count=1,
            first_ts=occurred_at,
            last_ts=occurred_at,
            acknowledged=False,
        )
    ]


def _collect_license_cache_broken(home: Path, *, now: int) -> list[Alert]:
    """Name a license cache file the tick cannot read as a license cache.

    The alert is dated from the file's last change, not from the read, so
    each change is one occurrence however often Operations polls. A change
    time that is unknown, before 1970, or ahead of the read (a clock set
    back, or a file restored with its old times) dates it 0 instead: a date
    the next read does not move, so an ack holds and the occurrence is
    notified once. Once the clock passes a change time that was ahead, that
    time dates it, as one new occurrence.
    """

    from krellbot.application import entitlements as kb_entitlements

    fault = kb_entitlements.license_cache_fault(home)
    if fault is None:
        return []
    alert_id, occurred_at = _file_occurrence(KIND_LICENSE_CACHE_BROKEN, fault.file, fault.changed_at, now)
    return [
        Alert(
            id=alert_id,
            kind=KIND_LICENSE_CACHE_BROKEN,
            severity=SEVERITY_WARNING,
            code=fault.file,
            venue=None,
            pair=None,
            count=1,
            first_ts=occurred_at,
            last_ts=occurred_at,
            acknowledged=False,
        )
    ]


def _collect_skipped_packs(home: Path, *, now: int) -> list[Alert]:
    """Name unreadable installed packs without printing their contents."""
    from krellbot.application.packs import skipped_pack_files

    found = []
    for relative, changed_at, fingerprint in skipped_pack_files(home):
        # Keep the displayed path relative and escape unprintable characters.
        code = json.dumps(relative, ensure_ascii=True)[1:-1]
        stamp = changed_at if 0 <= changed_at <= now else 0
        found.append(
            Alert(
                # A changed file is a new alert, even within the same second.
                id=_alert_id("pack_file_skipped", code, fingerprint, None),
                kind="pack_file_skipped",
                severity=SEVERITY_WARNING,
                code=code,
                venue=None,
                pair=None,
                count=1,
                first_ts=stamp,
                last_ts=stamp,
                acknowledged=False,
            )
        )
    return found


KIND_JOURNAL_UNREADABLE = "journal_unreadable"
_MAX_UNREAD_JOURNAL_ALERTS = 10


def _collect_unread_journal(home: Path) -> list[Alert]:
    """Flag ownership gaps without exposing journal content or absolute paths."""
    found: list[Alert] = []
    for path in sorted((home / "journal").glob("*.jsonl")):
        label = json.dumps(path.name, ensure_ascii=True)[1:-1]
        first_line = 0
        count = 0
        damaged = hashlib.sha256()
        try:
            if path.is_dir():
                continue
            with path.open("rb") as stream:
                for number, line in enumerate(stream, 1):
                    try:
                        line.decode("utf-8")
                    except UnicodeDecodeError:
                        first_line = first_line or number
                        count += 1
                        damaged.update(f"{number}:".encode("ascii"))
                        damaged.update(hashlib.sha256(line).digest())
        except FileNotFoundError:
            continue
        except OSError:
            # As in ownership projection, a file that exists but cannot be read
            # could contain an exit. A missing path or directory holds no record.
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            except OSError:
                fingerprint = "unreadable"
            else:
                fingerprint = f"{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"
            place = f"Journal file {label} cannot be read."
            count = max(count, 1)
        else:
            if not count:
                continue
            place = f"Journal file {label}, line {first_line}, cannot be read."
            if count > 1:
                place += f" The file has {count} unreadable lines."
            fingerprint = damaged.hexdigest()

        code = f"{place} New buys are held for every run until the journal is repaired. Resting stops stay in place."
        found.append(
            Alert(
                id=_alert_id(KIND_JOURNAL_UNREADABLE, label, fingerprint, None),
                kind=KIND_JOURNAL_UNREADABLE,
                severity=SEVERITY_CRITICAL,
                code=code,
                venue=None,
                pair=None,
                count=count,
                first_ts=0,
                last_ts=0,
                acknowledged=False,
            )
        )
        if len(found) == _MAX_UNREAD_JOURNAL_ALERTS:
            break
    return found


KIND_RUN_RECORD_UNREADABLE = "run_record_unreadable"
KIND_CONFIG_UNREADABLE = "config_unreadable"
_MAX_UNREAD_RUN_ALERTS = 10


def _collect_unread_runs(home: Path) -> list[Alert]:
    """Report damaged run records by identity, without displaying corrupt values."""
    from krellbot import config as kb_config

    try:
        snapshot = kb_config.read_existing_config(home)
    except FileNotFoundError:
        return []
    except OSError:
        snapshot = kb_config.Config()
    if snapshot.loaded is None:
        kind = KIND_CONFIG_UNREADABLE
        code = "Krellbot cannot read config.json. Any stop already resting at the venue stays in place."
        try:
            info = kb_config.config_path(home).stat()
            fingerprint = f"{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_size}:{info.st_ino}"
        except OSError:
            fingerprint = None
        return [
            Alert(_alert_id(kind, code, fingerprint, None), kind, SEVERITY_CRITICAL, code, None, None, 1, 0, 0, False)
        ]

    seen: dict[str, int] = {}
    out: list[Alert] = []
    kind = KIND_RUN_RECORD_UNREADABLE
    for entry in kb_config.unread_tick_records(snapshot)[:_MAX_UNREAD_RUN_ALERTS]:
        record = entry if isinstance(entry, dict) else {}
        pack, venue, pair = (_short_run_name(record.get(key)) for key in ("pack_id", "venue", "pair"))
        subject = f"Run {pack}" if pack is not None else "A run in config.json"
        code = f"{subject} cannot be read. Any stop already resting at the venue stays in place."
        severity = SEVERITY_WARNING if record.get("mode") == "paper" else SEVERITY_CRITICAL
        # File rewrites for healthy runs do not change the damaged record's identity.
        content = kb_config.encode_config_value(entry)
        occurrence = seen.get(content, 0) + 1
        seen[content] = occurrence
        alert_id = _alert_id(kind, content, str(occurrence), None)
        out.append(Alert(alert_id, kind, severity, code, venue, pair, 1, 0, 0, False))
    return out


def _short_run_name(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return json.dumps(value[:100], ensure_ascii=True)[1:-1]


def _collect_scheduler_stale(home: Path, *, now: int) -> list[Alert]:
    """Warn when an armed venue's last tick is older than the stale threshold.

    Uses the same journal scan as scheduler supervision
    (``supervise.last_tick_ts``) and ``doctor.TICK_STALE_SECONDS``. A
    venue that has never ticked is not treated as stale here — that is
    a just-armed fleet state, not a missed scheduler wake.
    """

    from krellbot import config as kb_config
    from krellbot.service import supervise as kb_supervise

    try:
        cfg = kb_config.load_config(home)
    except (OSError, ValueError):
        return []
    venues = sorted({record.venue for record in cfg.armed})
    out: list[Alert] = []
    for venue in venues:
        last = kb_supervise.last_tick_ts(home, venue)
        if last is None:
            continue
        age = int(now) - int(last)
        if age < int(TICK_STALE_SECONDS):
            continue
        out.append(
            Alert(
                id=_alert_id(KIND_SCHEDULER_STALE, "tick_stale", venue, None),
                kind=KIND_SCHEDULER_STALE,
                severity=SEVERITY_WARNING,
                code="tick_stale",
                venue=venue,
                pair=None,
                count=1,
                first_ts=int(last),
                last_ts=int(now),
                acknowledged=False,
            )
        )
    return out


def _collect_unresolved_order_aging(home: Path, *, now: int) -> list[Alert]:
    """Warn for each unresolved order whose age meets the aging threshold."""

    from krellbot.application import operations as operations_view_app
    from krellbot.execution.obligations import ObligationsUnavailable

    try:
        rows = operations_view_app.list_unresolved_orders(home, now=now)
    except ObligationsUnavailable:
        return []  # the store_fault alert from _collect_needs_reconcile covers it
    out: list[Alert] = []
    for row in rows:
        age = row.get("age_seconds")
        if not isinstance(age, int) or age < UNRESOLVED_AGING_SECONDS:
            continue
        coid = row.get("client_order_id")
        if not isinstance(coid, str) or not coid:
            continue
        out.append(
            Alert(
                id=_alert_id(KIND_UNRESOLVED_ORDER_AGING, coid, None, None),
                kind=KIND_UNRESOLVED_ORDER_AGING,
                severity=SEVERITY_WARNING,
                code=coid,
                venue=None,
                pair=None,
                count=1,
                first_ts=int(now) - int(age),
                last_ts=int(now),
                acknowledged=False,
            )
        )
    return out


def _collect_restore_fence(home: Path, *, now: int) -> list[Alert]:
    """Typed alert when the kill switch was engaged by a home restore fence."""

    state = live_gate.kill_state(home)
    if not state.engaged:
        return []
    reason = state.reason or ""
    if not reason.startswith(RESTORE_FENCE_REASON_PREFIX):
        return []
    ts = state.engaged_at if state.engaged_at is not None else now
    return [
        Alert(
            id=_alert_id(KIND_RESTORE_FENCE, "restore_fence_engaged", None, None),
            kind=KIND_RESTORE_FENCE,
            severity=SEVERITY_CRITICAL,
            code="restore_fence_engaged",
            venue=None,
            pair=None,
            count=1,
            first_ts=ts,
            last_ts=ts,
            acknowledged=False,
        )
    ]


class ArmedFeed(Protocol):
    """The armed-record fields that identify one feed and its current arm."""

    venue: str
    pack_id: str
    pair: str
    armed_at_ts: int


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def pack_timeframe_seconds(pack_path: str | Path) -> int | None:
    """The armed pack's timeframe in seconds, or ``None`` when unreadable."""

    from krellbot.application.packs import read_pack_file

    pack = read_pack_file(pack_path)
    timeframe = pack.get("timeframe") if pack is not None else None
    return TIMEFRAME_SECONDS.get(timeframe) if isinstance(timeframe, str) else None


def candle_is_fresh(*, bar_ts_ms: object, read_at: object, timeframe_seconds: int | None) -> bool:
    """The stale-candle rule, shared by paper health, fleet freshness and
    ``feed_stale``.

    A tick read a fresh candle when the candle opened (``bar_ts_ms``) no
    more than ``STALE_CANDLE_TIMEFRAMES`` timeframes before the tick
    (``read_at``, unix seconds) and not after it. Without a known timeframe
    or a valid bar time nothing is fresh.
    """

    return (
        timeframe_seconds is not None
        and _is_number(bar_ts_ms)
        and _is_number(read_at)
        and 0 <= bar_ts_ms < 1_000_000_000_000_000
        and 0 <= read_at * 1000 - bar_ts_ms <= timeframe_seconds * STALE_CANDLE_TIMEFRAMES * 1000
    )


def current_arm_ticks(records: Iterable[object], armed: ArmedFeed) -> list[dict]:
    """Tick records of ``armed``'s current arm, oldest first.

    A tick counts when it has the arm's venue, pack and pair and was written
    after the arm. A legacy arm without a start time has none, so it never
    claims earlier evidence.
    """

    armed_at = armed.armed_at_ts
    out: list[dict] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        detail = record.get("detail")
        ts = record.get("ts")
        if (
            record.get("kind") == "tick"
            and record.get("venue") == armed.venue
            and record.get("pack") == armed.pack_id
            and isinstance(detail, dict)
            and detail.get("pair") == armed.pair
            and _is_number(ts)
            and 0 < ts < 1_000_000_000_000
            and armed_at > 0
            and ts > armed_at
        ):
            out.append(record)
    out.sort(key=lambda rec: rec["ts"])
    return out


def read_journal_records(home: Path) -> list[dict]:
    """Return readable history records for Paper health and Operations."""
    return kb_journal.read_records_lenient(home, raise_on_recursion=True)


# Tick refusal codes that are a deliberate hold the person chose, not a fault:
# the daily loss limit holding new buys. Paper health reports them as
# ``held`` (with the code as ``held_reason``), and such a check still counts
# as a successful one. The pause has its own ``paused`` state from config.
# ``loss_limit_unavailable`` (the loss could not be measured) stays a refusal.
DELIBERATE_HOLD_CODES = frozenset({"daily_loss_limit"})


def tick_refusal_code(record: dict) -> str | None:
    """Return the refusal code a tick record carries, else ``None``.

    Refusal paths in the engine write a literal code: the live gate and
    store refusals carry ``detail.code``, per-pack send refusals carry
    ``detail.intent_refused``, and an instrument-metadata refusal carries
    ``detail.metadata_refusal``. A plain decision ``reason`` is NOT a
    refusal, so it is never reported as one.
    """

    detail = record.get("detail")
    if not isinstance(detail, dict):
        return None
    for key in ("code", "intent_refused", "metadata_refusal"):
        value = detail.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def paper_health_state(
    armed: kb_config.ArmedPack, records: list[dict], *, timeframe_seconds: int | None, now: float
) -> tuple[str, str | None]:
    """Paper health's state of ``armed``'s current arm, and the code of a ``held`` check.

    ``records`` are the arm's ticks, oldest first (``current_arm_ticks``).
    One rule for ``GET /api/v1/paper/health`` and the Operations status, so
    the same run never reads two ways.
    """

    latest = records[-1] if records else None
    detail = latest.get("detail", {}) if latest else {}
    reason = detail.get("reason")
    refusal = tick_refusal_code(latest) if latest else None
    bar_ts = latest.get("bar_ts") if latest else None
    candle_stale = latest is not None and not candle_is_fresh(
        bar_ts_ms=bar_ts, read_at=latest["ts"], timeframe_seconds=timeframe_seconds
    )
    try:
        has_fill = any(Decimal(str(detail.get(k, "0"))) > 0 for k in ("entry_qty", "exit_qty", "stop_qty"))
    except (InvalidOperation, ValueError):
        has_fill = False
    if kb_config.entries_held(armed):
        return "paused", None
    if armed.armed_at_ts <= 0:
        return "unavailable", None
    if detail.get("kill_switch") or detail.get("ensure_stop_failed") or detail.get("entries_blocked"):
        return "blocked", None
    if reason == "fetch_error":
        return "feed_error", None
    if reason == "check_incomplete":
        return "check_incomplete", None
    if refusal == "metadata_stale":
        return "stale_rules", None
    if refusal and refusal not in DELIBERATE_HOLD_CODES:
        return "refused", None
    if reason == "no_candles":
        return "no_candles", None
    if latest and (timeframe_seconds is None or not isinstance(bar_ts, (int, float))):
        return "unavailable", None
    if candle_stale:
        return "stale_candles", None
    if latest and now - latest["ts"] >= max(7200, (timeframe_seconds or 0) + 7200):
        return "stale_check", None
    # A deliberate hold reads as held only on a check that is otherwise
    # good: a stale candle or an out-of-date check is a fault, and wins.
    if refusal in DELIBERATE_HOLD_CODES:
        return "held", refusal
    if latest:
        return ("filled" if has_fill else "checked"), None
    return "waiting", None


def _read_candle(record: dict) -> int | float | None:
    """The ``bar_ts`` of the candle a tick read, or ``None`` when it read none.

    The tick journals ``bar_ts`` 0 when it fetched no candle (a feed error,
    no candles, a refusal before any fetch).
    """

    bar = record.get("bar_ts")
    if not _is_number(bar) or not 0 < bar < 1_000_000_000_000_000:
        return None
    return bar


@dataclass(frozen=True)
class FeedFreshness:
    """Candle evidence of one armed feed.

    ``last_bar_ts_ms``, ``candle_age_s`` and ``candle_stale`` describe the
    candle the current arm's latest tick read, measured when it was read.
    They are ``None`` when that tick read no candle; ``candle_stale`` is also
    ``None`` when the timeframe is unreadable, and ``candle_age_s`` when the
    candle is dated after the tick.

    ``stale_*`` describe the open stale occurrence: the stale reads since the
    last fresh one, dated by the tick that first read a stale candle. A tick
    that read no candle neither starts nor ends it.
    """

    last_bar_ts_ms: int | None = None
    candle_age_s: int | None = None
    candle_stale: bool | None = None
    stale_first_ts: int | None = None
    stale_last_ts: int | None = None
    stale_count: int = 0


def feed_freshness(ticks: list[dict], *, timeframe_seconds: int | None) -> FeedFreshness:
    """Judge one feed from its current arm's ticks (``current_arm_ticks``)."""

    stale_first: int | None = None
    stale_last: int | None = None
    stale_count = 0
    if timeframe_seconds is not None:
        for record in ticks:
            bar = _read_candle(record)
            if bar is None:
                continue
            if candle_is_fresh(bar_ts_ms=bar, read_at=record["ts"], timeframe_seconds=timeframe_seconds):
                stale_first, stale_last, stale_count = None, None, 0
                continue
            if stale_first is None:
                stale_first = int(record["ts"])
            stale_last = int(record["ts"])
            stale_count += 1

    latest = ticks[-1] if ticks else None
    bar = _read_candle(latest) if latest is not None else None
    if latest is None or bar is None:
        return FeedFreshness(stale_first_ts=stale_first, stale_last_ts=stale_last, stale_count=stale_count)
    age_ms = latest["ts"] * 1000 - bar
    return FeedFreshness(
        last_bar_ts_ms=int(bar),
        candle_age_s=int(age_ms // 1000) if age_ms >= 0 else None,
        candle_stale=None
        if timeframe_seconds is None
        else not candle_is_fresh(bar_ts_ms=bar, read_at=latest["ts"], timeframe_seconds=timeframe_seconds),
        stale_first_ts=stale_first,
        stale_last_ts=stale_last,
        stale_count=stale_count,
    )


def _collect_feed_stale(home: Path) -> list[Alert]:
    """Warn for each armed feed whose latest candle read was stale.

    One occurrence runs from the tick that first read a stale candle until a
    fresh candle is read, so the alert keeps that ``first_ts`` across later
    reads and notifies once.
    """

    from krellbot import config as kb_config

    try:
        cfg = kb_config.load_config(home)
    except (OSError, ValueError):
        return []
    if not cfg.armed:
        return []
    records = _read_journal_dicts(home)
    out: list[Alert] = []
    for armed in cfg.armed:
        freshness = feed_freshness(
            current_arm_ticks(records, armed),
            timeframe_seconds=pack_timeframe_seconds(armed.pack_path),
        )
        if freshness.stale_first_ts is None or freshness.stale_last_ts is None:
            continue
        out.append(
            Alert(
                id=_alert_id(KIND_FEED_STALE, FEED_STALE_CODE, armed.venue, armed.pair),
                kind=KIND_FEED_STALE,
                severity=SEVERITY_WARNING,
                code=FEED_STALE_CODE,
                venue=armed.venue,
                pair=armed.pair,
                count=freshness.stale_count,
                first_ts=freshness.stale_first_ts,
                last_ts=freshness.stale_last_ts,
                acknowledged=False,
            )
        )
    return out


def _collect_stop_price_unavailable(home: Path) -> list[Alert]:
    """Raise a critical alert for each pair whose stop repair had no rule price.

    ``run.tick`` journals ``stop_price_unavailable`` when a position it owns
    has no resting stop and the pack's stop rule gives no price on the tick's
    candles; it then re-placed the stop recorded at entry, or no stop when
    none was recorded. One occurrence runs from the first such tick of a
    (venue, pair) until a later tick of that pair reads a bar without the
    flag (a stop rests or was priced, or nothing is owned). A tick that read
    no bar, and a record that accounts a reconciled intent, neither starts
    nor ends it. The pair's latest occurrence stays listed after it ends,
    because a re-placed recorded stop ends it on the next tick and a critical
    alert must not vanish unseen; an ack retires it. ``first_ts`` dates the
    occurrence, so repeated ticks notify once, an ack holds, and only a new
    occurrence notifies again.
    """

    latest: dict[tuple[str, str], dict[str, int]] = {}
    ended: set[tuple[str, str]] = set()
    for record in _read_journal_dicts(home):
        ts = record.get("ts")
        venue = record.get("venue")
        detail = record.get("detail")
        if record.get("kind") != "tick" or not isinstance(ts, int) or not isinstance(venue, str):
            continue
        if not isinstance(detail, dict) or detail.get("reason") == _RECONCILED_REASON:
            continue
        pair = detail.get("pair")
        if not isinstance(pair, str) or not pair:
            continue
        key = (venue, pair)
        if detail.get(STOP_PRICE_UNAVAILABLE_KEY) is True:
            if key in ended or key not in latest:
                ended.discard(key)
                latest[key] = {"first_ts": ts, "last_ts": ts, "count": 0}
            occurrence = latest[key]
            occurrence["last_ts"] = max(occurrence["last_ts"], ts)
            occurrence["count"] += 1
        elif key in latest and _read_candle(record) is not None:
            ended.add(key)

    return [
        Alert(
            id=_alert_id(KIND_STOP_PRICE_UNAVAILABLE, KIND_STOP_PRICE_UNAVAILABLE, venue, pair),
            kind=KIND_STOP_PRICE_UNAVAILABLE,
            severity=SEVERITY_CRITICAL,
            code=KIND_STOP_PRICE_UNAVAILABLE,
            venue=venue,
            pair=pair,
            count=occurrence["count"],
            first_ts=occurrence["first_ts"],
            last_ts=occurrence["last_ts"],
            acknowledged=False,
        )
        for (venue, pair), occurrence in latest.items()
    ]


@dataclass(frozen=True)
class StopCancelHold:
    """One armed run its stop cancel record holds (``run.STOP_CANCEL_DIR``).

    ``order_ids`` are the stop orders the record names; none when it cannot be
    read. ``written_at`` is the record's last write (unix seconds), or None.
    """

    venue: str
    pair: str
    mode: str
    order_ids: tuple[str, ...]
    written_at: int | None

    def to_dict(self) -> dict[str, object]:
        return {"venue": self.venue, "pair": self.pair, "mode": self.mode, "order_ids": list(self.order_ids)}


def stop_cancel_holds(home: Path) -> list[StopCancelHold]:
    """Each armed run whose stop cancel record is there, sorted by venue, pair and mode.

    The record is the one ``run.tick`` and the close read for the run's
    identity (``run._stop_cancel_path``): while it is there they hold the
    run's exits, Close, stop repair, stop raises and new buys, or only its
    stop raises and new buys while the venue shows the stop still resting.
    A record no armed run owns holds nothing and is not listed. A record that
    cannot be read is listed naming no order, as the tick then holds the run.
    One whose presence cannot be checked is left out, so it costs no other
    run's row. Reads only: no file is created or changed.

    The armed runs come from ``config.load_config``, whose ``OSError`` or
    ``ValueError`` propagates: unknown is not empty.
    """

    from krellbot import config as kb_config
    from krellbot import run as kb_run

    home = Path(home)
    cfg = kb_config.load_config(home)
    out: list[StopCancelHold] = []
    for armed in cfg.armed:
        try:
            # A name that cannot be encoded has no record path, so no tick wrote one.
            path = kb_run._stop_cancel_path(home, kb_run._ownership_identity(armed, armed.venue))
            if not path.exists():
                continue
        except (OSError, ValueError):
            continue
        try:
            terms = kb_run._stop_cancel_terms(path)
        except (OSError, ValueError, RecursionError):
            terms = None
        try:
            written_at: int | None = int(path.stat().st_mtime)
        except (OSError, ValueError, OverflowError):
            written_at = None
        order_ids = tuple(terms[0]) if terms is not None else ()
        out.append(StopCancelHold(armed.venue, armed.pair, armed.mode, order_ids, written_at))
    return sorted(out, key=lambda hold: (hold.venue, hold.pair, hold.mode))


def _collect_stop_cancel_held(home: Path, *, now: int) -> list[Alert]:
    """Raise a critical alert for each armed run its stop cancel record holds.

    One occurrence per record write: ``first_ts`` is the record's last write,
    so polls notify once and an ack holds until the record is written again
    (an exit or a Close records a new cancel, or a tick or a check of the stop
    narrows it to the stops still resting). A write dated after the read (the
    clock moved back) is dated 0, an unknown time, until the clock passes it,
    so every poll until then is one occurrence too. The alert names the venue
    and pair only, never an order id or a path. A record that cannot be read
    still raises it; armed runs that cannot be read raise none.
    """

    try:
        holds = stop_cancel_holds(home)
    except (OSError, ValueError, RecursionError):
        return []
    out: list[Alert] = []
    for hold in holds:
        written_at = hold.written_at
        occurred_at = written_at if written_at is not None and written_at <= int(now) else 0
        out.append(
            Alert(
                id=_alert_id(KIND_STOP_CANCEL_HELD, STOP_CANCEL_HELD_CODE, hold.venue, hold.pair),
                kind=KIND_STOP_CANCEL_HELD,
                severity=SEVERITY_CRITICAL,
                code=STOP_CANCEL_HELD_CODE,
                venue=hold.venue,
                pair=hold.pair,
                count=1,
                first_ts=occurred_at,
                last_ts=int(now),
                acknowledged=False,
            )
        )
    return out


def collect(home: Path, *, now: int, read_license_cache: bool = True) -> list[Alert]:
    """Collect alerts from every read-only source and return them in a
    stable order.

    ``read_license_cache=False`` leaves out the broken license cache source
    and so never opens the cache. The diagnostic Operations section passes
    it: diagnostics do not read the license.

    Sources:

      * ``live_gate.kill_state`` (kill_switch)
      * ``<home>/ops.sqlite`` ``needs_reconcile`` rows (and one
        ``store_fault`` alert on a read failure)
      * ``<home>/journal/*.jsonl`` tick records with a refusal reason
        (``live_refused``, ``store_refused``, ``intent_refused``, or
        ``metadata_refusal``) or a paper entry skipped for cash or the
        pair's minimums (``entry_skipped``)
      * scheduler ``last_error`` (``tick_failure``) and stale last-tick
        gaps (``scheduler_stale``)
      * aged unresolved orders (``unresolved_order_aging``)
      * restore-fence kill reason (``restore_fence``)
      * armed feeds whose latest candle read was stale (``feed_stale``)
      * stop repairs the pack's stop rule could not price
        (``stop_price_unavailable``)
      * venue rate-limit stops, journaled as ``rate_limit`` records
        (``rate_limited``)
      * a license cache file the tick cannot read as one
        (``license_cache_broken``)
      * armed runs held by a stop cancel record (``stop_cancel_held``)
      * run records the tick cannot manage, or an unreadable config file
        (``run_record_unreadable``, ``config_unreadable``)

    The function never creates any file. An empty home yields ``[]``
    and leaves the filesystem untouched.
    """

    acks = _load_acks(Path(home))
    alerts: list[Alert] = []
    alerts.extend(_collect_kill_switch(Path(home), now=now))
    alerts.extend(_collect_restore_fence(Path(home), now=now))
    alerts.extend(_collect_needs_reconcile(Path(home)))
    alerts.extend(_collect_journal_refusals(Path(home)))
    alerts.extend(_collect_rate_limited(Path(home), acks))
    alerts.extend(_collect_stop_price_unavailable(Path(home)))
    alerts.extend(_collect_stop_cancel_held(Path(home), now=now))
    alerts.extend(_collect_skipped_packs(Path(home), now=now))
    alerts.extend(_collect_unread_runs(Path(home)))
    alerts.extend(_collect_unread_journal(Path(home)))
    alerts.extend(_collect_tick_failure(Path(home), now=now))
    alerts.extend(_collect_scheduler_stale(Path(home), now=now))
    alerts.extend(_collect_unresolved_order_aging(Path(home), now=now))
    alerts.extend(_collect_feed_stale(Path(home)))
    if read_license_cache:
        alerts.extend(_collect_license_cache_broken(Path(home), now=now))
    alerts.extend(_collect_watch_activity(Path(home), now=now))
    alerts = _apply_acks(alerts, acks)
    return _order(alerts)


def _collect_watch_activity(home: Path, *, now: int) -> list[Alert]:
    alerts = []
    held = None
    for venue, market, stamp in watch_activity.recent_activity(home, now):
        if held is None:
            held = watch_activity.held_back(home)  # The sealed split, read only when there is a move to show.
        if held(venue, market, stamp):
            continue
        kind = watch_activity.KIND
        code = "yes_midpoint_moved_10pp"
        alerts.append(
            Alert(
                _alert_id(kind, code, venue, market),
                kind,
                SEVERITY_WARNING,
                code,
                venue,
                market,
                1,
                stamp,
                stamp,
                False,
            )
        )
    return alerts


def collect_watch_activity(home: Path, *, now: int) -> list[Alert]:
    """The watchlist moves, as ``collect`` builds them: same ids, times and acknowledgements.

    Reads only the move records, the ack file and, when there is a move, the sealed forecast split, so the observation
    scheduler's delivery opens no other store or journal.
    """

    home = Path(home)
    return _order(_apply_acks(_collect_watch_activity(home, now=now), _load_acks(home)))


# The kinds the scheduler heartbeat (``krellbot service heartbeat``) checks.
SCHEDULER_KINDS = frozenset({KIND_TICK_FAILURE, KIND_SCHEDULER_STALE})


def collect_scheduler(home: Path, *, now: int) -> list[Alert]:
    """The ``tick_failure`` and ``scheduler_stale`` alerts, as ``collect`` builds them.

    Same ids, occurrence times and acknowledgements as ``collect``, so a
    notification pass over these and one over ``collect`` share each
    occurrence. Reads only the scheduler's ``last_error``, the armed venues,
    the journal and the ack file; it opens no store, venue or key and never
    creates a file.
    """

    home = Path(home)
    alerts = [*_collect_tick_failure(home, now=now), *_collect_scheduler_stale(home, now=now)]
    return _order(_apply_acks(alerts, _load_acks(home)))


def acknowledge(home: Path, alert_id: str, *, now: int) -> Alert:
    """Record an ack for ``alert_id`` at ``now`` and return the alert.

    A :class:`KeyError` is raised when ``alert_id`` is not in the
    current ``collect(...)`` output — callers cannot ack a phantom id.
    The ack file is written atomically with mode ``0o600``; a corrupt
    existing file is treated as empty and overwritten on this call.
    """

    home = Path(home)
    alerts = collect(home, now=now)
    for alert in alerts:
        if alert.id == alert_id:
            acks = _load_acks(home)
            acks[alert_id] = now
            _save_acks(home, acks)
            return Alert(
                id=alert.id,
                kind=alert.kind,
                severity=alert.severity,
                code=alert.code,
                venue=alert.venue,
                pair=alert.pair,
                count=alert.count,
                first_ts=alert.first_ts,
                last_ts=alert.last_ts,
                acknowledged=True,
            )
    raise KeyError(alert_id)


__all__ = [
    "ACK_FILE",
    "ENTRY_SKIPPED_KEY",
    "FEED_STALE_CODE",
    "KIND_FEED_STALE",
    "KIND_LICENSE_CACHE_BROKEN",
    "KIND_RATE_LIMITED",
    "KIND_RESTORE_FENCE",
    "KIND_SCHEDULER_STALE",
    "KIND_STOP_CANCEL_HELD",
    "KIND_STOP_PRICE_UNAVAILABLE",
    "KIND_TICK_FAILURE",
    "KIND_UNRESOLVED_ORDER_AGING",
    "RATE_LIMITED_CODE",
    "SCHEDULER_KINDS",
    "SEVERITY_CRITICAL",
    "SEVERITY_WARNING",
    "STALE_CANDLE_TIMEFRAMES",
    "STOP_CANCEL_HELD_CODE",
    "TIMEFRAME_SECONDS",
    "UNRESOLVED_AGING_SECONDS",
    "Alert",
    "ArmedFeed",
    "FeedFreshness",
    "StopCancelHold",
    "acknowledge",
    "candle_is_fresh",
    "collect",
    "collect_scheduler",
    "current_arm_ticks",
    "feed_freshness",
    "pack_timeframe_seconds",
    "stop_cancel_holds",
]
