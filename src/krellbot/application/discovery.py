"""Read recent, comparable YES quotes and trial a fixed scenario in the isolated replay engine."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, nullcontext
from decimal import Context, Decimal, localcontext

from krellbot.application import capture, watchlist
from krellbot.application.forecast_holdout import withheld_events
from krellbot.application.markets import PROVIDERS
from krellbot.application.observation_store import ObservationStore
from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.execution.family_risk import UNITS
from krellbot.predictions import replay
from krellbot.predictions.edge import MAX_AGE_MS

DAY = 86_400_000
WINDOW = 12
_MALFORMED = (ValueError, ArithmeticError, RecursionError, TypeError, AttributeError, KeyError, IndexError)


def _discovery_context() -> Context:
    context = replay_context()
    context.prec = 80
    return context


def _text(value):
    return format(value.normalize(), "f")


def _rows(db, key):
    if db is None:
        return []
    return list(
        db.execute(
            """SELECT sequence, observed_ms, sample, gap, rules_digest FROM observation_v1
        WHERE provider=? AND market_id=? ORDER BY sequence DESC LIMIT ?""",
            (*key, WINDOW),
        )
    )


def _book(row, key):
    sample = json.loads(row["sample"])
    stamp, _, rules = capture._terms(sample, key)
    provider, market = key
    (raw,) = sample["observations"]
    frame = replay._frame(raw, EventContractId(provider, PRODUCTION, market))
    if (
        stamp != row["observed_ms"]
        or rules != row["rules_digest"]
        or sample["format"] != replay.FORMAT
        or sample["source"] not in ("Fixture", PROVIDERS[provider] + " public data")
        or frame.at_ms - frame.market.observed_at_ms > MAX_AGE_MS
    ):
        raise ValueError
    if provider == "polymarket":
        replay._check_tokens([raw], market)
    return sample, frame


def _eligible_market(frame):
    """Validate the observed terms at capture. Depth has its own availability and age checks."""
    market = frame.market
    return (
        trading_eligibility(market, now_ms=frame.at_ms).eligible
        and market.observed_at_ms >= market.open_ts_ms
        and market.payoff.currency == UNITS[market.id.provider]
        and market.payoff.notional == 1
        and not market.result
        and market.settled_ts_ms is None
        and market.settlement_value is None
    )


def _midpoint(frame):
    book = frame.book
    if (
        not book
        or book["observed_at_ms"] < frame.market.open_ts_ms
        or frame.at_ms - book["observed_at_ms"] > MAX_AGE_MS
    ):
        raise ValueError
    for leg in ("yes", "no"):
        levels = [[Decimal(level["price"]) for level in book[leg + "_" + side]] for side in ("bids", "asks")]
        bids, asks = levels
        if bids and asks and max(bids) >= min(asks):
            raise ValueError
        for price in bids + asks:
            native = 1 - price if leg == "no" and frame.market.id.provider == "kalshi" else price
            if not frame.market.price_grid.check(native).ok:
                raise ValueError
        if leg == "yes":
            mid = (max(bids) + min(asks)) / 2
    return mid


def _project(db, key, now):
    provider, market = key
    item = {
        "provider": provider,
        "market_id": market,
        "title": market,
        "matches": [],
        "reason": "no_observations",
        "midpoint": None,
        "change_points": None,
        "trial": None,
        "at_ms": None,
        "market_observed_ms": None,
        "book_ms": None,
        "from_ms": None,
        "open_ms": None,
        "close_ms": None,
    }
    rows = _rows(db, key)
    if not rows:
        return item, None
    if rows[0]["gap"]:
        return {**item, "reason": "capture_gap"}, None
    try:
        current, frame = _book(rows[0], key)
    except _MALFORMED:
        return {**item, "reason": "invalid_observation"}, None
    market = frame.market
    item.update(
        title=market.title[:512] if market.title else key[1],
        at_ms=frame.at_ms,
        market_observed_ms=market.observed_at_ms,
        open_ms=market.open_ts_ms,
        close_ms=market.close_ts_ms,
        source=current["source"],
    )
    if not 0 <= now - frame.at_ms <= MAX_AGE_MS or now - market.observed_at_ms > MAX_AGE_MS:
        return {**item, "reason": "stale"}, None
    if not trading_eligibility(market, now_ms=now).eligible:
        return {**item, "reason": "not_open"}, None
    if not _eligible_market(frame):
        return {**item, "reason": "invalid_observation"}, None
    if now - market.open_ts_ms <= DAY:
        item["matches"].append("new")
    if market.close_ts_ms - now <= DAY:
        item["matches"].append("closing_soon")
    try:
        mid = _midpoint(frame)
    except _MALFORMED:
        return {**item, "reason": "depth_unknown"}, None
    if now - frame.book["observed_at_ms"] > MAX_AGE_MS:
        return {**item, "reason": "stale"}, None
    item.update(midpoint=_text(mid), book_ms=frame.book["observed_at_ms"])
    accepted = [current["observations"][0]]
    frames = [frame]
    older = frame
    for index, row in enumerate(rows[1:], 1):
        if (
            row["gap"]
            or rows[0]["rules_digest"] != row["rules_digest"]
            or row["sequence"] != rows[0]["sequence"] - index
            or not 0 < older.at_ms - row["observed_ms"] < 2 * capture.INTERVAL_MS
        ):
            break
        try:
            sample, candidate = _book(row, key)
            price = _midpoint(candidate)
            replay._fee_identity(provider, [*frames, candidate])
            if (
                sample["source"] != current["source"]
                or candidate.book["observed_at_ms"] >= older.book["observed_at_ms"]
                or not _eligible_market(candidate)
            ):
                break
        except _MALFORMED:
            break
        older, first = candidate, price
        accepted.append(sample["observations"][0])
        frames.append(candidate)
    if len(accepted) < 2:
        return {**item, "reason": "need_comparable_book"}, None
    change = (mid - first) * 100
    if abs(change) >= 5:
        item["matches"].insert(0, "mover")
    recording = {**current, "observations": accepted[::-1]}
    item.update(
        from_ms=older.at_ms,
        change_points=_text(change),
        reason=None,
        trial={"provider": provider, "market_id": key[1], "evidence_sha256": replay._digest(recording)},
    )
    return item, recording


def _archive(home):
    if not ObservationStore.exists(home):
        return nullcontext(None)
    return closing(ObservationStore(home, read_only=True)._connect(read_only=True))


def feed(home, now, *, items=None):
    if items is None:
        items = watchlist.saved_markets(home)["items"]
    with _archive(home) as db, localcontext(_discovery_context()):
        if db:
            db.execute("BEGIN")
        try:
            blocked = withheld_events(home)
        except (sqlite3.Error, OSError, *_MALFORMED):
            # Public quotes remain available. No trial is eligible with an unreadable seal.
            blocked = None
        rows = []
        for item in items:
            key = watchlist._identity(item)
            row, tape = _project(db, key, now)
            if tape is not None:
                event = tape["observations"][0]["market"]["event_ticker"]
                if blocked is None or blocked({"provider": key[0], "market_id": key[1], "event_ticker": event}):
                    row.update(trial=None, reason="trial_unavailable")
            rows.append(row)
        rows.sort(
            key=lambda r: (
                -abs(Decimal(r["change_points"] or 0)),
                r["close_ms"] or 10**16,
                r["provider"],
                r["market_id"],
            )
        )
    return {"version": 1, "now_ms": now, "items": rows}


def trial(home, now, body):
    key = watchlist._identity(body)
    with _archive(home) as db, localcontext(_discovery_context()):
        item, tape = _project(db, key, now)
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
        report = replay.replay(tape, strategy, home=home, recording_sha256=body["evidence_sha256"])
    return {"version": 1, "strategy": strategy, "report": report}


def scan(home, body, *, clock_ms, transport):
    ids = body["market_ids"]
    if (
        set(body) != {"market_ids", "provider"}
        or not isinstance(ids, list)
        or not 1 <= len(ids) <= 5
        or len(set(ids)) != len(ids)
    ):
        raise ValueError
    items = [{"provider": body["provider"], "market_id": market} for market in ids]
    keys = [watchlist._identity(item) for item in items]

    def reader(root, provider, market):
        return replay.capture(root, provider, market, transport=transport)

    service = capture.CaptureService(home, reader=reader, clock_ms=clock_ms)
    result = service.run_once({body["provider"]: len(keys)}, keys=keys)
    return {**feed(home, clock_ms(), items=items), **result}
