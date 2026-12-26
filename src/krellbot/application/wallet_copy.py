"""Counterfactual trades at recorded Polymarket books in a fresh local paper ledger.

An experiment reads only the saved wallet history and the local capture archive. It never reads the network,
and it never touches the workstation's paper ledger, runs, limits or freezes.
"""

import json
import re
import sqlite3
from bisect import bisect_right
from collections import Counter
from contextlib import closing
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, Decimal, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from krellbot.application import discovery
from krellbot.application.markets import _MARKET_IDS
from krellbot.application.wallet_research import _clock_error, address, digest, snapshot
from krellbot.domain.event_contract import LOCAL_PAPER, AccountRef, OrderProvenance, strategy_owner, trading_eligibility
from krellbot.domain.event_prices import MAX_PLACES, EventContractBook
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.execution.event_contracts import OutcomeBooks, PredictionPaperLedger, estimate_buy_reserve
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.public_http import PredictionReadError
from krellbot.storage.database import OperationalStore

MAX_CAPTURES = 500
LABEL = "Simulated paper copy at recorded books. This is not market performance or advice."
# How each timing decides when a trade is known. Historical timing is an assumption no local read supports.
VISIBILITY = {"observed": "first_local_read", "historical": "assumed_end_of_source_second"}
_BOUNDS = {"delay_seconds": (0, 3600), "limit_cents": (0, 25), "fraction_percent": (1, 100), "capital": (1, 1000000)}
_FIELDS = frozenset({"address", "market_id", "history_sha256", "timing", *_BOUNDS})
_SHA256 = re.compile(r"[0-9a-f]{64}")
_PLACE = Decimal(f"1e-{MAX_PLACES}")
_OWNER = strategy_owner("wallet-research")
_KNOWN = {"other_leg_held", "insufficient_owned_contracts", "insufficient_available_cash", "off_grid_depth"}


def _unavailable():
    return PredictionReadError(503, "wallet_copy_unavailable", "The paper copy experiment could not run.")


def _inputs(home, query, clock_ms):
    """The saved trades the request names, and the clock read after them.

    A malformed request raises a 400 and a changed history a 409.
    """
    if (
        set(query) != _FIELDS
        or not isinstance(query["timing"], str)
        or query["timing"] not in VISIBILITY
        or not isinstance(query["market_id"], str)
        or not _MARKET_IDS["polymarket"].fullmatch(query["market_id"])
        or not isinstance(query["history_sha256"], str)
        or not _SHA256.fullmatch(query["history_sha256"])
        or any(type(query[k]) is not int or not low <= query[k] <= high for k, (low, high) in _BOUNDS.items())
    ):
        raise PredictionReadError(400, "invalid_copy_request", "Check the copy experiment settings.")
    try:
        key = address(query["address"])
    except ValueError:
        raise PredictionReadError(
            400, "invalid_wallet_address", "Use a public address: 0x and 40 hexadecimal characters."
        ) from None
    wallet = next((item for item in snapshot(home)["wallets"] if item["address"] == key), None)
    if wallet is None:
        raise PredictionReadError(409, "wallet_not_tracked", "Track this address first.")
    if wallet["history_sha256"] != query["history_sha256"]:
        raise PredictionReadError(409, "wallet_history_changed", "The wallet history changed. Read it again.")
    if not wallet["trades"]:
        raise PredictionReadError(409, "wallet_history_empty", "This address has no saved trades. Refresh it first.")
    # The clock is read after the history, so a refresh that lands meanwhile is not taken for a clock error.
    now = clock_ms()
    if wallet["last_read_ms"] > now:
        raise _clock_error()
    return wallet["trades"], now


def _records(home, market_id, now):
    """The newest captures of one contract at or before now, oldest first.

    A capture stamped after now, such as one that lands while the experiment starts, is not evidence for it.
    """
    try:
        with discovery._archive(home) as db:
            if db is None:
                return []
            rows = db.execute(
                """SELECT sequence,observed_ms,sample,rules_digest,gap FROM observation_v1
        WHERE provider='polymarket' AND market_id=? AND observed_ms<=? ORDER BY sequence DESC LIMIT ?""",
                (market_id, now, MAX_CAPTURES),
            ).fetchall()
    except (OSError, sqlite3.Error):
        raise PredictionReadError(
            503, "capture_unavailable", "The local capture archive could not be read or written."
        ) from None
    rows = [dict(row) for row in reversed(rows)]
    stamps = [r["observed_ms"] for r in rows]
    # The archive writes whole numbers and text. Any other stored type is damage, not evidence.
    if (
        any(type(t) is not int or t <= 0 for t in stamps)
        or any(type(r["sequence"]) is not int for r in rows)
        or any(r[k] is not None and type(r[k]) is not str for r in rows for k in ("sample", "rules_digest", "gap"))
        or stamps != sorted(set(stamps))
    ):
        raise PredictionReadError(503, "capture_unavailable", "The local capture archive could not be read or written.")
    return rows


def _conditions(records):
    """The condition IDs these captures name. A trade on any other condition is not this contract's."""
    known = set()
    for row in records:
        try:
            known.add(json.loads(row["sample"])["observations"][0]["instrument"]["condition_id"])
        except discovery._MALFORMED:
            continue
    return known


def _time(trade, query):
    # Public event time has only second precision. Never act inside the source second.
    available = trade["timestamp"] * 1000 + 999
    if query["timing"] == "observed":
        available = max(available, trade["first_seen_ms"])
    return available + query["delay_seconds"] * 1000


def _native(frame):
    """Both outcome books as recorded, best first. The ledger refuses an off-grid level it would trade."""

    def leg(name):
        def levels(side):
            rows = frame.book[name + "_" + side]
            prices = [Decimal(r["price"]) for r in rows]
            if prices != sorted(set(prices), reverse=side == "bids"):
                raise ValueError
            return [(p, Decimal(r["quantity"])) for p, r in zip(prices, rows)]

        book = EventContractBook.from_yes_coordinate(bids=levels("bids"), asks=levels("asks"))
        if book.crossed:
            raise ValueError
        return book

    return OutcomeBooks(leg("yes"), leg("no"))


def _depends_on_pending(fills, ready, capital, buy, leg, reserve, quantity):
    if not fills or fills[-1][0] <= ready:
        return False
    cash = Decimal(capital)
    owned = {"yes": Decimal(0), "no": Decimal(0)}
    for at, previous_leg, was_buy, held, order in fills:
        if at <= ready:
            cash += Decimal(order["cash_change"])
            owned[previous_leg] += Decimal(order["filled"]) * (1 if was_buy else -1)
        elif was_buy:
            cash -= held
            if previous_leg != leg:
                return True
        elif previous_leg != leg:
            return True
        else:
            owned[previous_leg] -= Decimal(order["requested"])
    return cash < reserve if buy else owned[leg] < quantity


def _attempt(trade, query, records, times, known, account, revision, ambiguous, accepted, fills):
    ready = _time(trade, query)
    result = {
        "trade_sha256": trade["sha256"],
        "side": trade["side"],
        "source_price": trade["price"],
        "source_quantity": trade["size"],
        "source_ms": trade["timestamp"] * 1000,
        "first_seen_ms": trade["first_seen_ms"],
        "eligible_ms": ready,
        "status": "skipped",
        "filled": "0",
        "fee": "0",
        "leg": None,
        "book_ms": None,
    }

    def skip(reason):
        return {**result, "reason": reason}

    # A trade on another contract is that, whatever its timing.
    if known and trade["conditionId"] not in known:
        return skip("different_condition")
    if ambiguous:
        return skip("ambiguous_sequence")
    boundary = bisect_right(times, ready)
    if not boundary:
        return skip("no_history")
    if boundary == len(records):
        return skip("no_later_book")
    before, after = records[boundary - 1 : boundary + 1]
    if (
        before["gap"]
        or after["gap"]
        or after["sequence"] != before["sequence"] + 1
        or times[boundary] - times[boundary - 1] >= 2 * discovery.capture.INTERVAL_MS
    ):
        return skip("gap")
    if before["rules_digest"] != after["rules_digest"]:
        return skip("rule_change")
    try:
        key = ("polymarket", query["market_id"])
        previous, _ = discovery._book(before, key)
        sample, frame = discovery._book(after, key)
        identity = (after["rules_digest"], sample["source"])
        if previous["source"] != sample["source"] or (accepted and identity not in accepted):
            return skip("rule_change")
        result["source"] = sample["source"]
        instrument = sample["observations"][0]["instrument"]
        if instrument["condition_id"] != trade["conditionId"]:
            return skip("different_condition")
        leg = next((s for s in ("yes", "no") if instrument[s + "_asset_id"] == trade["asset"]), None)
        if leg is None:
            return skip("unknown_token")
        result["leg"] = leg
        market = frame.market
        if (
            not trading_eligibility(market, now_ms=frame.at_ms).eligible
            or market.result
            or market.settled_ts_ms is not None
            or market.settlement_value is not None
            or not discovery._own_unit_after_open(market)
            or market.payoff.notional != 1
            # The copy decides at ready. A later book cannot fill a decision made before opening.
            or ready < market.open_ts_ms
        ):
            return skip("market_unavailable")
        if not frame.fees:
            return skip("fees_unknown")
        if not frame.book:
            return skip("missing_depth")
        stamp = frame.book["observed_at_ms"]
        result["book_ms"] = stamp
        # The book and its market observation must both be fresh when captured, and the book later than the trade.
        if not ready < stamp <= frame.at_ms or not discovery._fresh(frame, frame.at_ms):
            return skip("stale_book")
        books = _native(frame)
        # The ledger takes at most MAX_PLACES decimals. Rounding down first keeps the floor to the step exact.
        share = (Decimal(trade["size"]) * query["fraction_percent"] / 100).quantize(_PLACE, rounding=ROUND_DOWN)
        quantity = market.quantity_rule.floor(share)
        result["requested"] = discovery._text(quantity)
        if market.quantity_rule.check(quantity):
            return skip("below_minimum")
        buy = trade["side"] == "BUY"
        price = Decimal(trade["price"])
        tolerance = Decimal(query["limit_cents"]) / 100
        # A saved price can have more decimals than the grid takes, and no grid price has more than MAX_PLACES.
        # Rounding a buy's bound down and a sale's up first leaves the grid limit exactly as the rule gives it.
        if buy:
            bound = (price + tolerance).quantize(_PLACE, rounding=ROUND_FLOOR)
        else:
            bound = (price - tolerance).quantize(_PLACE, rounding=ROUND_CEILING)
        grid = market.price_grid
        limit = grid.floor(bound) if buy else grid.ceil(bound)
        intent = trade["side"].lower() + "_" + leg
        levels = books.executable(intent)
        if not levels:
            return skip("missing_depth")
        if limit is None or (levels[0].price > limit if buy else levels[0].price < limit):
            return skip("limit_exceeded")
        result["limit_price"] = discovery._text(limit)
        levels_count = sum(level.price <= limit for level in levels)
        reserve = estimate_buy_reserve(frame.fees, limit, quantity, levels_count) if buy else Decimal(0)
        if _depends_on_pending(fills, ready, query["capital"], buy, leg, reserve, quantity):
            return skip("pending_fill")
        order = account.execute(
            market=market,
            book=books,
            book_observed_ms=stamp,
            created_ms=ready,
            now_ms=frame.at_ms,
            max_age_ms=MAX_AGE_MS,
            provenance=OrderProvenance(_OWNER, "wallet-research", revision, trade["sha256"], trade["sha256"]),
            intent=intent,
            quantity=quantity,
            limit_price=limit,
            fees=frame.fees,
        )
    except discovery._MALFORMED as exc:
        return skip(str(exc) if str(exc) in _KNOWN else "invalid_book")
    fills.append((frame.at_ms, leg, buy, reserve, order))
    if order["status"] == "cancelled":
        return skip("depth_exhausted")
    if order["status"] not in {"filled", "partial"}:
        raise _unavailable()
    accepted.add(identity)
    return {
        **result,
        **{k: order[k] for k in ("status", "filled", "fee", "cash_change", "fills", "fee_model")},
        "reason": "insufficient_depth" if order["status"] == "partial" else None,
    }


def experiment(home, query, clock_ms):
    """One receipt per saved trade. Refusals raise PredictionReadError; a temporary ledger fault, OSError."""
    arithmetic = replay_context()
    arithmetic.prec = 80  # Preserve the paper_copy_v1 precision.
    with localcontext(arithmetic):
        trades, now = _inputs(home, query, clock_ms)
        records = _records(home, query["market_id"], now)
        times = [row["observed_ms"] for row in records]
        known = _conditions(records)
        config = {k: v for k, v in query.items() if k != "address"}
        config.update(basis="paper_copy_v1", cash_currency="pUSD", recording_sha256=digest(records))
        revision = digest(config)
        counts = Counter((t["timestamp"], t["conditionId"]) for t in trades)
        trades.sort(key=lambda t: (_time(t, query), t["timestamp"], t["sha256"]))
        accepted = set()
        fills = []
        with TemporaryDirectory(prefix="krellbot-wallet-copy-") as folder:
            store = OperationalStore(Path(folder) / "ops.sqlite")
            with closing(store.connect()):
                account = PredictionPaperLedger(store, AccountRef(LOCAL_PAPER, "polymarket", "wallet-research"))
                account.fund(_OWNER, Decimal(query["capital"]))
                events = [
                    _attempt(
                        t,
                        query,
                        records,
                        times,
                        known,
                        account,
                        revision,
                        counts[t["timestamp"], t["conditionId"]] > 1,
                        accepted,
                        fills,
                    )
                    for t in trades
                ]
                final = account.snapshot(_OWNER)
        result = {
            **config,
            "label": LABEL,
            "visibility": VISIBILITY[query["timing"]],
            "receipts": events,
            "cash": final["cash"],
            "fees": final["fees"],
            "position": next(iter(final["positions"]), None),
        }
        return {**result, "result_sha256": digest(result)}
