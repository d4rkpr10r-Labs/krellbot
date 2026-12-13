"""Read recent, comparable YES quotes and trial a fixed scenario in the isolated replay engine.

While the forecast split is sealed, a market it withholds keeps its quote but offers no trial (ADR 0829).
"""

from __future__ import annotations

import json
import re
import time
from contextlib import closing, nullcontext
from decimal import Context, Decimal, localcontext

from krellbot.application import capture, watch_recording, watchlist
from krellbot.application.exposure import EVENT_UNITS
from krellbot.application.markets import PROVIDERS
from krellbot.application.observation_store import ObservationStore
from krellbot.domain.event_contract import PRODUCTION, EventContractId, settlement_evidence_error, trading_eligibility
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.predictions import replay
from krellbot.predictions.edge import MAX_AGE_MS

DAY = 86_400_000
WINDOW = 12
MOVE_POINTS = 5
# A scan waits this long for a capture pass to free the lock, then answers busy.
SCAN_WAIT_MS = 2_000
SCAN_RETRY_MS = 100
# The archive stores exactly these fields for every capture, from either provider.
_SAMPLE = frozenset({"format", "provider", "market_id", "source", "observations"})
_PIN = frozenset({"provider", "market_id", "sequence", "evidence_sha256"})
_LAST = 2**63 - 1
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MALFORMED = (ValueError, ArithmeticError, RecursionError, TypeError, AttributeError, KeyError, IndexError)
_sleep = time.sleep  # tests replace this


def _monotonic_ms():  # tests replace this
    return time.monotonic_ns() // 1_000_000


def _discovery_context() -> Context:
    context = replay_context()
    context.prec = 80
    return context


def _text(value):
    return format(value.normalize(), "f")


def _rows(db, key, upto):
    """The newest rows up to sequence upto, read in one statement."""
    if db is None:
        return []
    return list(
        db.execute(
            """SELECT sequence, observed_ms, sample, gap, rules_digest FROM observation_v1
        WHERE provider=? AND market_id=? AND sequence<=? ORDER BY sequence DESC LIMIT ?""",
            (*key, upto, WINDOW),
        )
    )


def _book(row, key):
    """Read one capture as the archive writes it. Anything else is damaged."""
    sample = json.loads(row["sample"])
    if not isinstance(sample, dict) or sample.keys() != _SAMPLE:
        raise ValueError
    stamp, _, rules = capture._terms(sample, key)
    provider, market = key
    (raw,) = sample["observations"]
    frame = replay._frame(raw, EventContractId(provider, PRODUCTION, market))
    if (
        stamp != row["observed_ms"]
        or rules != row["rules_digest"]
        or sample["format"] != replay.FORMAT
        or sample["source"] not in ("Fixture", PROVIDERS[provider] + " public data")
    ):
        raise ValueError
    if provider == "polymarket":
        replay._check_tokens([raw], market)
    return sample, frame


def _fresh(frame, now):
    """The capture, its market and any book are at most MAX_AGE_MS old at now."""
    book = frame.book
    return (
        0 <= now - frame.at_ms <= MAX_AGE_MS
        and now - frame.market.observed_at_ms <= MAX_AGE_MS
        and (book is None or now - book["observed_at_ms"] <= MAX_AGE_MS)
    )


def _prices(book, side):
    return [Decimal(level["price"]) for level in book[side]]


def _own_unit_after_open(market):
    """The market record names the provider's own settlement unit and was read at or after opening."""
    return market.observed_at_ms >= market.open_ts_ms and market.payoff.currency == EVENT_UNITS[market.id.provider]


def _quote(frame):
    """The best YES bid and ask of a book read at or after opening. No leg may be crossed, locked or off the grid."""
    book = frame.book
    if not book or book["observed_at_ms"] < frame.market.open_ts_ms:
        raise ValueError
    for leg in ("yes", "no"):
        bids, asks = _prices(book, leg + "_bids"), _prices(book, leg + "_asks")
        if bids and asks and max(bids) >= min(asks):
            raise ValueError
        for price in bids + asks:
            native = 1 - price if leg == "no" and frame.market.id.provider == "kalshi" else price
            if not frame.market.price_grid.check(native).ok:
                raise ValueError
    return max(_prices(book, "yes_bids")), min(_prices(book, "yes_asks"))


def _move(start, end):
    """Points the bid and ask both moved: the smaller move when they went the same way, otherwise zero."""
    bid, ask = ((after - before) * 100 for before, after in zip(start, end, strict=True))
    if bid > 0 and ask > 0:
        return min(bid, ask)
    if bid < 0 and ask < 0:
        return max(bid, ask)
    return Decimal(0)


def _withheld(home):
    """Why the home's sealed forecast holdout lets a market offer no trial, or None, read once for one answer.

    The rule is watch export's: the market, or an event one of its window's readings names, is withheld (ADR 0829).
    While the records cannot be read, no market offers a trial.
    """
    try:
        withholding = watch_recording._holdout(home)
    except watch_recording.Refused as exc:
        code = exc.code
        return lambda key, events: code
    return lambda key, events: "forecast_withheld" if watch_recording.withholds(withholding, key, events) else None


def _project(db, key, now, withheld, upto=_LAST):
    """Explain one market from its newest window that ends at or before sequence upto."""
    provider, market = key
    item = {
        "provider": provider,
        "market_id": market,
        "title": market,
        "matches": [],
        "reason": "no_observations",
        "midpoint": None,
        "bid": None,
        "ask": None,
        "change_points": None,
        "trial": None,
        "at_ms": None,
        "market_observed_ms": None,
        "book_ms": None,
        "from_ms": None,
        "from_bid": None,
        "from_ask": None,
        "open_ms": None,
        "close_ms": None,
        "source": None,
    }
    rows = _rows(db, key, upto)
    if not rows:
        return item, None
    # A gap is recorded on the first observation after it. A failed read has no sample at all.
    gap = rows[0]["gap"]
    if gap and rows[0]["sample"] is None:
        return {**item, "reason": "capture_gap"}, None
    try:
        current, frame = _book(rows[0], key)
    except _MALFORMED:
        return {**item, "reason": "invalid_observation"}, None
    contract = frame.market
    item.update(
        title=contract.title[:512] if contract.title else market,
        at_ms=frame.at_ms,
        market_observed_ms=contract.observed_at_ms,
        open_ms=contract.open_ts_ms,
        close_ms=contract.close_ts_ms,
        source=current["source"],
    )
    if not _fresh(frame, now):
        return {**item, "reason": "stale"}, None
    # A replay refuses a capture whose settlement fields contradict it, so a trial never offers one.
    if (
        not trading_eligibility(contract, now_ms=now).eligible
        or settlement_evidence_error(contract)
        or not _own_unit_after_open(contract)
    ):
        return {**item, "reason": "not_open"}, None
    if now - contract.open_ts_ms <= DAY:
        item["matches"].append("new")
    if contract.close_ts_ms - now <= DAY:
        item["matches"].append("closing_soon")
    try:
        quote = _quote(frame)
    except _MALFORMED:
        return {**item, "reason": "depth_unknown"}, None
    item.update(
        midpoint=_text((quote[0] + quote[1]) / 2),
        bid=_text(quote[0]),
        ask=_text(quote[1]),
        book_ms=frame.book["observed_at_ms"],
    )
    accepted = [current["observations"][0]]
    frames = [frame]
    older, start = frame, quote
    for index, row in enumerate(rows[1:], 1):
        # The window never spans a gap. An observation that follows one can still open it.
        if gap:
            break
        gap = row["gap"]
        try:
            if (
                rows[0]["rules_digest"] != row["rules_digest"]
                or row["sequence"] != rows[0]["sequence"] - index
                or not 0 < older.at_ms - row["observed_ms"] < 2 * capture.INTERVAL_MS
            ):
                break
            sample, candidate = _book(row, key)
            if not _fresh(candidate, candidate.at_ms):
                break
            earlier = _quote(candidate)
            replay._fee_identity(provider, [*frames, candidate])
            if (
                sample["source"] != current["source"]
                or candidate.book["observed_at_ms"] >= older.book["observed_at_ms"]
                or not trading_eligibility(candidate.market, now_ms=candidate.at_ms).eligible
                or settlement_evidence_error(candidate.market)
                or not _own_unit_after_open(candidate.market)
            ):
                break
        except _MALFORMED:
            break
        older, start = candidate, earlier
        accepted.append(sample["observations"][0])
        frames.append(candidate)
    # A withheld market keeps its quote, but no window, mover or trial: a trial would replay its readings.
    reason = withheld(key, {reading.market.event_ticker for reading in frames})
    if reason is not None:
        return {**item, "reason": reason}, None
    if len(accepted) < 2:
        return {**item, "reason": "capture_gap" if gap else "need_comparable_book"}, None
    move = _move(start, quote)
    if abs(move) >= MOVE_POINTS:
        item["matches"].insert(0, "mover")
    recording = {**current, "observations": accepted[::-1]}
    item.update(
        from_ms=older.at_ms,
        from_bid=_text(start[0]),
        from_ask=_text(start[1]),
        change_points=_text(move),
        reason=None,
        trial={
            "provider": provider,
            "market_id": market,
            "sequence": rows[0]["sequence"],
            "evidence_sha256": replay._digest(recording),
        },
    )
    return item, recording


def _archive(home):
    if not ObservationStore.exists(home):
        return nullcontext(None)
    return closing(ObservationStore(home, read_only=True)._connect())


def feed(home, now, *, items=None):
    if items is None:
        items = watchlist.saved_markets(home)["items"]
    withheld = _withheld(home)
    # Each market reads its own rows in one statement, so markets share no snapshot or lock.
    with _archive(home) as db, localcontext(_discovery_context()):
        rows = [_project(db, watchlist._identity(item), now, withheld)[0] for item in items]
        rows.sort(
            key=lambda r: (
                -abs(Decimal(r["change_points"] or 0)),
                r["close_ms"] or 10**16,
                r["provider"],
                r["market_id"],
            )
        )
    # The screen ages each row against the same limit _fresh applies here and at the trial.
    return {"version": 1, "now_ms": now, "max_age_ms": MAX_AGE_MS, "items": rows}


def trial_key(body):
    """The market and pinned sequence a trial names. A malformed request raises ValueError, KeyError or TypeError."""
    if not isinstance(body, dict) or body.keys() != _PIN:
        raise ValueError
    key = watchlist._identity(body)
    sequence, digest = body["sequence"], body["evidence_sha256"]
    if (
        type(sequence) is not int
        or not 0 < sequence <= _LAST
        or type(digest) is not str
        or not _SHA256.fullmatch(digest)
    ):
        raise ValueError
    return key, sequence


def trial(home, now, body):
    key, sequence = trial_key(body)
    withheld = _withheld(home)
    with _archive(home) as db, localcontext(_discovery_context()):
        # Later captures cannot change the pinned window. Its freshness is still judged at now. A market the sealed
        # holdout withholds names no trial, so its pin no longer matches and nothing is replayed.
        item, tape = _project(db, key, now, withheld, upto=sequence)
        if tape is None or item["trial"] != body:
            raise ValueError("evidence_changed")
        start = item["from_ms"]
        strategy = {
            "source": "Discovery neutral scenario v1",
            "capital": "10",
            "quantity": "5",
            "minimum_edge": "0.02",
            "probability_yes": "0.5",
            "as_of_ms": start,
            "expires_at_ms": start + 3600000,
        }
        try:
            report = replay.replay(tape, strategy, home=home, recording_sha256=body["evidence_sha256"])
            # A freeze can be recorded while a trial scores. Check again before releasing its result.
            events = {row["market"].get("event_ticker") for row in tape["observations"]}
            watch_recording.refuse_withheld(home, key, events)
        except watch_recording.Refused:
            raise ValueError("evidence_changed") from None
    return {"version": 1, "strategy": strategy, "report": report}


def scan_keys(body):
    """Up to five distinct markets of one provider. A malformed request raises ValueError, KeyError or TypeError."""
    ids = body["market_ids"]
    if (
        body.keys() != {"market_ids", "provider"}
        or not isinstance(ids, list)
        or not 1 <= len(ids) <= 5
        or len(set(ids)) != len(ids)
    ):
        raise ValueError
    return [watchlist._identity({"provider": body["provider"], "market_id": market}) for market in ids]


def scan(home, keys, *, clock_ms, transport):
    """Capture the named markets once and explain them. Wait briefly for a pass that holds the capture lock."""
    provider = keys[0][0]

    def reader(root, provider, market):
        return replay.capture(root, provider, market, transport=transport)

    deadline = _monotonic_ms() + SCAN_WAIT_MS
    while True:
        try:
            service = capture.CaptureService(home, reader=reader, clock_ms=clock_ms)
            result = service.run_once({provider: len(keys)}, keys=keys)
            break
        except BlockingIOError:
            left = deadline - _monotonic_ms()
            if left <= 0:
                raise
            _sleep(min(SCAN_RETRY_MS, left) / 1000)
    items = [{"provider": p, "market_id": m} for p, m in keys]
    return {**feed(home, clock_ms(), items=items), **result}
