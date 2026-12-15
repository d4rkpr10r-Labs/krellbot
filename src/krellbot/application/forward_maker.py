"""One quote account per spot instrument. Only local recorder inputs can fill an order."""

from __future__ import annotations

import json
from decimal import Context, Decimal, localcontext

from krellbot.application import forward, live_gate, market_maker
from krellbot.application.observation_store import ObservationStore
from krellbot.application.research_portfolio import market_identity
from krellbot.application.spot_capture import INTERVAL_MS
from krellbot.application.spot_depth import recorded_book
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.config import home_file_lock
from krellbot.data.spot_books import supported
from krellbot.execution.spot_depth import walk
from krellbot.paths import atomic_write
from krellbot.venues.paper import _fee_bps_for


def _text(value):
    return format(value, "f")


def _load(path):
    data = json.loads(path.read_bytes())
    if digest(data["steps"]) != data["receipt"] or digest(data["steps"][-1]["market"]) != path.stem:
        raise ValueError
    return data


def _pool(row):
    with localcontext(Context(prec=96)):
        venue, pair = row["market"]["venue"], row["market"]["pair"]
        base, quote = market_identity(venue, pair)
        qty, cash, cost = map(Decimal, (row["inventory"], row["cash"], row["cost"]))
        positions = (
            [
                {
                    "owner": "Maker",
                    "market": pair,
                    "side": base,
                    "quantity": row["inventory"],
                    "price": row["bid"],
                    "cost_basis": row["cost"],
                    "status": "open",
                }
            ]
            if qty
            else []
        )
        return {
            "pool_id": "forward:maker:" + digest(row["market"]),
            "venue": venue,
            "currency": quote,
            "status": "recorded",
            "cash": row["cash"],
            "reserved": row["reserved_cash"],
            "available": _text(cash - Decimal(row["reserved_cash"])),
            "open_cost": row["cost"],
            "positions": positions,
            "observed_ms": row["observed_ms"],
            "observed_value": _text(qty * Decimal(row["bid"])),
            "realized_after_fees": _text(cash + cost - Decimal(row["settings"]["cash"])),
        }


def maker_pools(home):
    root = home / "run" / "maker-v1"
    return (
        [_pool(_load(p)["steps"][-1]) for p in sorted(root.iterdir()) if p.suffix == ".json"] if root.exists() else []
    )


def _latest(home, market, steps, now):
    rows = ObservationStore(home, read_only=True).history("spot-" + market["venue"], market["pair"], limit=1)
    if not rows or not rows[0]["sample"]:
        raise forward.Conflict
    row = rows[0]
    book = recorded_book(row)
    source = market_maker.native_sequence(book["source_sequence"])
    stamp = row["observed_ms"]
    if not 0 < stamp <= now or now - stamp >= 2 * INTERVAL_MS:
        raise forward.Conflict
    gap = bool(row["gap"])
    if steps:
        prior = steps[-1]
        checked = prior["committed_ms"]
        if type(checked) is not int or type(prior["observed_ms"]) is not int:
            raise forward.Conflict
        # A legacy close could predate its own book after a clock rollback.
        # Only this reduction may continue, using a book later than both.
        if prior["status"] == "closing":
            checked = max(checked, prior["observed_ms"])
        if checked < prior["observed_ms"] or row["sequence"] <= prior["sequence"] or stamp <= checked:
            raise forward.Conflict
        # The last step can be an unnumbered stream book or a manual close.
        # Recover the comparable REST history without rewriting older receipts.
        legacy_close = (
            prior["status"] == "closing"
            and market["venue"] == "coinbase"
            and book["schema_version"] == "stream/1"
            and source is None
        )
        for step in steps:
            previous = market_maker.native_sequence(step["source_sequence"], legacy_close=legacy_close)
            if book["payload_sha256"] == step["book_sha256"] or (
                source is not None and previous is not None and source <= previous
            ):
                raise forward.Conflict
        gap = gap or row["sequence"] != prior["sequence"] + 1 or stamp - prior["observed_ms"] >= 2 * INTERVAL_MS
    walk(book, side="sell", quantity=Decimal(1), limit=None, fee_bps=0)
    return row, gap


def _stop(prior):
    events = [
        {
            "sequence": prior["sequence"],
            "order": o["number"],
            "side": o["side"],
            "price": o["price"],
            "remaining": o["left"],
            "status": "cancelled",
            "reason": "manual_exit",
        }
        for o in prior["orders"]
    ]
    return {
        **prior,
        "orders": [],
        "reserved_cash": "0",
        "reserved_units": "0",
        "events": events,
        "fills": [],
        "status": "closing" if Decimal(prior["inventory"]) else "closed",
    }


def _reduce(prior, row):
    sale = walk(row["sample"], side="sell", quantity=Decimal(prior["inventory"]), limit=None, fee_bps=prior["fee_bps"])
    cash = Decimal(prior["cash"])
    fills = []
    for leg in sale["legs"]:
        cash += Decimal(leg["quantity"]) * Decimal(leg["price"]) - Decimal(leg["fee"])
        fills.append({**leg, "side": "sell", "cash": _text(cash), "sequence": row["sequence"]})
    return {
        **prior,
        "inventory": sale["remaining"],
        "cash": _text(cash),
        "fills": fills,
        "events": [],
        "status": "closing" if Decimal(sale["remaining"]) else "closed",
        "sequence": row["sequence"],
        "observed_ms": row["observed_ms"],
        "equity_at_bid": _text(cash + Decimal(sale["remaining"]) * Decimal(row["sample"]["bids"][0][0])),
    }


def _step(market, settings, prior, row, gap, frozen):
    fee = prior["fee_bps"] if prior else _fee_bps_for(market["venue"])
    book = row["sample"]
    if prior and prior["status"] == "closing":
        step = _reduce(prior, row)
    else:
        plan = {**market, **settings, "inventory": "0", "frozen": [row["sequence"]] if frozen else []}
        step = market_maker._execute(plan, [row], fee, continuing=prior or {}, gap=gap)
        step["status"] = "active"
    cost = Decimal(prior["cost"]) if prior else Decimal(0)
    qty = Decimal(prior["inventory"]) if prior else Decimal(0)
    for fill in step["fills"]:
        size = Decimal(fill["quantity"])
        if fill["side"] == "buy":
            cost += size * Decimal(fill["price"])
            qty += size
        else:
            cost = cost * (qty - size) / qty
            qty -= size
    if qty != Decimal(step["inventory"]) or cost < 0:
        raise ValueError
    return {
        **step,
        "market": market,
        "settings": settings,
        "fee_bps": fee,
        "frozen": frozen,
        "cost": _text(cost),
        "book_sha256": book["payload_sha256"],
        "source_sequence": book["source_sequence"],
        "bid": book["bids"][0][0],
    }


def command(home, body, snapshot):
    action = body["action"]
    fields = {"read": set(), "start": {"settings"}, "advance": {"receipt"}, "close": {"receipt"}}
    market = {"venue": body["venue"], "pair": body["pair"]}
    if (
        set(body) != set(market) | {"action"} | fields[action]
        or not supported(**market)
        or not market_identity(**market)
    ):
        raise ValueError
    path = home / "run" / "maker-v1" / (digest(market) + ".json")
    with home_file_lock(home, ".maker-v1.lock") as acquired, localcontext(Context(prec=80)):
        if not acquired:
            raise forward.Conflict
        now = forward.clock_ms() if action != "read" else None
        history = _load(path) if path.exists() else {"steps": []}
        steps = history["steps"]
        prior = steps[-1] if steps else None
        if action == "start":
            if prior:
                raise forward.Conflict
            settings = body["settings"]
            if set(settings) != {"cash", "max_inventory", "quantity", "lifetime", "reprice_bps"}:
                raise ValueError
            market_maker.validate({**market, **settings, "first": 1, "last": 2, "inventory": "0", "frozen": []})
        else:
            if not prior:
                raise forward.Conflict
            if action == "read":
                return {**prior, "receipt": history["receipt"]}
            if prior["status"] == "closed" or body["receipt"] != history["receipt"]:
                raise forward.Conflict
            settings = prior["settings"]
        generation = snapshot.generation if not snapshot.engaged else None
        if action == "close":
            if (
                prior["status"] != "active"
                or now < prior["observed_ms"]
                or (type(prior["committed_ms"]) is int and now < prior["committed_ms"])
            ):
                raise forward.Conflict
            candidate = _stop(prior)
        else:
            row, gap = _latest(home, market, steps, now)
            if prior and (not forward.same_generation(prior["generation"], generation) or prior["status"] == "closing"):
                generation = None
            candidate = _step(market, settings, prior, row, gap, True)
        with live_gate.entry_decision(home, generation) as allowed:
            deadline = None
            # Keep the independently priced reduction until the entry passes both clock checks.
            proposal = None
            sampled = forward.clock_ms(now)
            if action != "close":
                book_until = row["observed_ms"] + 2 * INTERVAL_MS
                entry_until = forward.safe_pool(home, _pool(candidate), book_until) if allowed else None
                sampled = forward.clock_ms(sampled)
                if entry_until is not None and sampled < entry_until:
                    proposal = _step(market, settings, prior, row, gap, False)
            checked = forward.clock_ms(sampled)
            if action != "close":
                if proposal is not None and checked < entry_until:
                    candidate = proposal
                    deadline = entry_until
                elif action == "start":
                    raise forward.Conflict
                elif checked < book_until:
                    # A fresh reduction must still survive serialization.
                    deadline = book_until
            candidate.update(
                generation=forward.latest_generation(prior and prior["generation"], snapshot.generation),
                committed_ms=checked,
            )
            steps.append(candidate)
            receipt = digest(steps)
            path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps({"steps": steps, "receipt": receipt}).encode()
            forward.clock_ms(checked, deadline)
            atomic_write(path, data, mode=0o600)
            live_gate.check_paper_loss(home)
            return {**candidate, "receipt": receipt}
