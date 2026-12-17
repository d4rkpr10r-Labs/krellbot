"""Counterfactual trades at recorded Polymarket books in a fresh local paper ledger."""

from bisect import bisect_right
from collections import Counter
from contextlib import closing
from decimal import Decimal, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from krellbot.application import discovery
from krellbot.application.markets import _MARKET_IDS
from krellbot.application.wallet_research import Conflict, address, digest, snapshot
from krellbot.domain.event_contract import LOCAL_PAPER, AccountRef, OrderProvenance, strategy_owner, trading_eligibility
from krellbot.domain.event_prices import EventContractBook
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.execution.event_contracts import OutcomeBooks, PredictionPaperLedger, estimate_buy_reserve
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.storage.database import OperationalStore

_BOUNDS = {"delay_seconds": (0, 3600), "limit_cents": (0, 25), "fraction_percent": (1, 100), "capital": (1, 1000000)}
_OWNER = strategy_owner("wallet-research")
_KNOWN = {"other_leg_held", "insufficient_owned_contracts", "insufficient_available_cash", "off_grid_depth"}


def _inputs(home, query, now):
    if (
        set(query) != {"address", "market_id", "history_sha256", "timing", *_BOUNDS}
        or query["timing"] not in ("observed", "historical")
        or not isinstance(query["market_id"], str)
        or not _MARKET_IDS["polymarket"].fullmatch(query["market_id"])
        or any(type(query[k]) is not int or not low <= query[k] <= high for k, (low, high) in _BOUNDS.items())
    ):
        raise ValueError
    key = address(query["address"])
    for item in snapshot(home)["wallets"]:
        if (
            item["address"] == key
            and item["history_sha256"] == query["history_sha256"]
            and item["trades"]
            and item["last_read_ms"] <= now
        ):
            return item["trades"]
    raise Conflict


def _records(home, market_id, now):
    with discovery._archive(home) as db:
        if db is None:
            return []
        rows = list(
            db.execute(
                """SELECT sequence,observed_ms,sample,rules_digest,gap FROM observation_v1
        WHERE provider='polymarket' AND market_id=? ORDER BY sequence DESC LIMIT 500""",
                (market_id,),
            )
        )
    rows = [dict(row) for row in reversed(rows)]
    stamps = [r["observed_ms"] for r in rows]
    if stamps != sorted(set(stamps)) or any(type(t) is not int or not 0 < t <= now for t in stamps):
        raise Conflict
    return rows


def _time(trade, query):
    # Public event time has only second precision. Never act inside the source second.
    available = trade["timestamp"] * 1000 + 999
    if query["timing"] == "observed":
        available = max(available, trade["first_seen_ms"])
    return available + query["delay_seconds"] * 1000


def _native(frame):
    def leg(name):
        def levels(side):
            rows = frame.book[name + "_" + side]
            prices = [Decimal(r["price"]) for r in rows]
            if prices != sorted(set(prices), reverse=side == "bids") or any(
                not frame.market.price_grid.check(p).ok for p in prices
            ):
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


def _attempt(trade, query, records, times, account, revision, ambiguous, accepted, fills):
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
            or market.payoff.currency != "pUSD"
            or market.payoff.notional != 1
        ):
            return skip("market_unavailable")
        if not frame.fees:
            return skip("fees_unknown")
        if not frame.book:
            return skip("missing_depth")
        stamp = frame.book["observed_at_ms"]
        result["book_ms"] = stamp
        if not ready < stamp <= frame.at_ms or frame.at_ms - stamp > MAX_AGE_MS:
            return skip("stale_book")
        books = _native(frame)
        quantity = market.quantity_rule.floor(Decimal(trade["size"]) * query["fraction_percent"] / 100)
        result["requested"] = discovery._text(quantity)
        if market.quantity_rule.check(quantity):
            return skip("below_minimum")
        buy = trade["side"] == "BUY"
        price = Decimal(trade["price"])
        tolerance = Decimal(query["limit_cents"]) / 100
        grid = market.price_grid
        limit = grid.floor(price + tolerance) if buy else grid.ceil(price - tolerance)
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
        raise Conflict
    accepted.add(identity)
    return {
        **result,
        **{k: order[k] for k in ("status", "filled", "fee", "cash_change", "fills", "fee_model")},
        "reason": "insufficient_depth" if order["status"] == "partial" else None,
    }


def experiment(home, query, now):
    arithmetic = replay_context()
    arithmetic.prec = 80  # Preserve the paper_copy_v1 precision.
    with localcontext(arithmetic), TemporaryDirectory() as folder:
        trades = _inputs(home, query, now)
        records = _records(home, query["market_id"], now)
        times = [row["observed_ms"] for row in records]
        config = {k: v for k, v in query.items() if k != "address"}
        config.update(basis="paper_copy_v1", cash_currency="pUSD", recording_sha256=digest(records))
        revision = digest(config)
        counts = Counter((t["timestamp"], t["conditionId"]) for t in trades)
        trades.sort(key=lambda t: (_time(t, query), t["timestamp"], t["sha256"]))
        store = OperationalStore(Path(folder) / "ops.sqlite")
        accepted = set()
        fills = []
        with closing(store.connect()):
            account = PredictionPaperLedger(store, AccountRef(LOCAL_PAPER, "polymarket", "wallet-research"))
            account.fund(_OWNER, Decimal(query["capital"]))
            events = [
                _attempt(
                    t,
                    query,
                    records,
                    times,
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
            "receipts": events,
            "cash": final["cash"],
            "fees": final["fees"],
            "position": next(iter(final["positions"]), None),
        }
        return {**result, "result_sha256": digest(result)}
