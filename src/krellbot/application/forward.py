"""Revision-bound paper accounts advanced by individual closed observations."""

from __future__ import annotations

import json
import re
import time
from decimal import Context, Decimal, localcontext

from krellbot.application import basket, global_loss, live_gate, margin_replay
from krellbot.application.research_portfolio import market_identity
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.config import home_file_lock
from krellbot.data.candles import TF_MS
from krellbot.execution.grid import _replay
from krellbot.paths import atomic_write

MAX_BARS = 100000


class Conflict(ValueError):
    """This command has lost its right to change an account."""


def _root(home):
    return home / "run" / "forward-v1"


def _load(path):
    row = json.loads(path.read_bytes())
    receipt = row.pop("receipt")
    if digest(row) != receipt or digest(row["pack"]) != path.stem:
        raise ValueError("damaged forward ledger")
    return row, receipt


def _frames(tape):
    if "series" in tape:
        return next(iter(tape["series"].values()), [])
    return tape["frames"]


def _close_ms(tape):
    return _frames(tape)[-1]["ts_ms"] + TF_MS[tape["timeframe"]]


def _append(tape, obs):
    if not isinstance(obs, dict) or set(obs) != set(tape) - {"cash", "fee_bps", "instrument"}:
        raise ValueError("one new observation required")
    for key in ("venue", "timeframe", "pair"):
        if tape.get(key) != obs.get(key):
            raise ValueError("market changed")
    if "series" in tape:
        if not isinstance(obs["series"], dict) or set(tape["series"]) != set(obs["series"]):
            raise ValueError("basket changed")
        for pair, bars in tape["series"].items():
            _extend(bars, obs["series"][pair])
    else:
        _extend(tape["frames"], obs["frames"])
        if "marks" in tape:
            _extend(tape["marks"], obs["marks"])
            if not isinstance(obs["rates"], list) or len(obs["rates"]) > 1:
                raise ValueError("one rate only when due")
            tape["rates"].extend(obs["rates"])


def _extend(rows, new):
    if not isinstance(new, list) or len(new) != 1:
        raise ValueError("single bar required")
    rows.extend(new)


def _run(row):
    tape = row["tape"]
    with localcontext(Context(prec=60)):
        plan = row["pack"]["execution"]
        run = margin_replay._simulate if "margin" in plan else basket._simulate if "basket" in plan else _replay
        result = run(row["pack"], tape, blocked=set(row["blocked"]), close_at=row["close_at"])
    result["mode"] = "forward_paper"
    return result


def _basket_account(tape, result):
    # Average execution cost excludes fees. Net cash accounts for them once.
    bases = {}
    quantities = {}
    for fill in result["fills"]:
        symbol, qty = fill["symbol"], Decimal(fill["qty"])
        if fill["side"] == "buy":
            bases[symbol] = bases.get(symbol, 0) + qty * Decimal(fill["price"])
            quantities[symbol] = quantities.get(symbol, 0) + qty
        else:
            remaining = quantities[symbol] - qty
            bases[symbol] = bases[symbol] * remaining / quantities[symbol]
            quantities[symbol] = remaining
    positions = []
    for pair, rows in sorted(tape["series"].items()):
        base, _ = market_identity(tape["venue"], pair)
        if qty := quantities.get(base):
            positions.append(
                {
                    "market": pair,
                    "side": base,
                    "quantity": format(qty, "f"),
                    "price": rows[-1]["close"],
                    "cost_basis": format(bases[base], "f"),
                }
            )
    # Bound recurring average prices before addition in the exact loss projection.
    with localcontext(Context(prec=60)):
        basis = sum(bases.values(), Decimal(0))
    cash = Decimal(result["cash"])
    return result["quote"], positions, basis, cash + basis - Decimal(tape["cash"]), Decimal(result["equity"]) - cash


def _account(row):
    tape, result = row["tape"], row["result"]
    if "weights" in result:
        return _basket_account(tape, result)
    base, quote = market_identity(tape["venue"], tape["pair"])
    if "funding" in result:
        qty = abs(Decimal(result["signed_quantity"]))
        positions = (
            [
                {
                    "market": tape["pair"],
                    "side": result["side"] + " " + base,
                    "quantity": format(qty, "f"),
                    "price": tape["marks"][-1]["close"],
                }
            ]
            if qty
            else []
        )
        # Margin is collateral, never the short sale proceeds. Position value
        # is net equity less spendable cash. Funding already changed collateral.
        cost = Decimal(result["margin"])
        cash = Decimal(result["cash"])
        return quote, positions, cost, cash + cost - Decimal(tape["cash"]), Decimal(result["equity"]) - cash
    levels = result["levels"]
    qty = sum(Decimal(level["held"]) for level in levels)
    price = _frames(tape)[-1]["close"]
    # Each grid level reports unrealized P&L after entry fees. Recover its
    # remaining basis before fees, including after a partial depth sale.
    inclusive = sum(
        Decimal(level["held"]) * Decimal(price) - Decimal(level["unrealized"])
        for level in levels
        if Decimal(level["held"])
    )
    with localcontext(Context(prec=60)):
        cost = inclusive / (1 + Decimal(tape["fee_bps"]) / 10000)
    realized = Decimal(result["cash"]) + cost - Decimal(tape["cash"])
    positions = [{"market": tape["pair"], "side": base, "quantity": format(qty, "f"), "price": price}] if qty else []
    return quote, positions, cost, realized, qty * Decimal(price)


def _pool(row):
    tape = row["tape"]
    revision = digest(row["pack"])
    with localcontext(Context(prec=128)):
        quote, positions, cost, realized, value = _account(row)
        for position in positions:
            position.update(owner=row["pack"]["id"], status="open")
            position.setdefault("cost_basis", format(cost, "f"))
        cash = row["result"]["cash"]
        # Project the current bid plan, never held offers. A close cancels
        # remaining bids. Actual entry still needs a fresh gate decision.
        reserved = Decimal(0)
        for level in row["result"].get("levels", []):
            order = level["resting"]
            if order and order["side"] == "buy":
                reserved += Decimal(order["qty"]) * Decimal(order["price"]) * (1 + Decimal(tape["fee_bps"]) / 10000)
        available = Decimal(cash) - reserved
        if available < 0 or reserved < 0:
            raise ValueError("invalid_forward_reservation")
        return {
            "pool_id": "forward:"
            + ("margin" if "marks" in tape else "basket" if "series" in tape else "grid")
            + ":"
            + revision,
            "venue": tape["venue"],
            "currency": quote,
            "cash": cash,
            "available": format(available, "f"),
            "reserved": format(reserved, "f"),
            "positions": positions,
            "open_cost": format(cost, "f"),
            "realized_after_fees": format(realized, "f"),
            "status": "recorded",
            "observed_ms": _close_ms(tape),
            "observed_value": format(value, "f"),
        }


def pools(home):
    from krellbot.application.forward_maker import maker_pools

    root = _root(home)
    accounts = maker_pools(home)
    if root.exists():
        accounts.extend(_pool(_load(path)[0]) for path in sorted(root.iterdir()) if path.suffix == ".json")
    return accounts


def valuation(pool, now_ms, age):
    stamp = pool["observed_ms"]
    fresh = 0 if age is None else stamp + age * 1000 - now_ms
    state = (
        "unknown"
        if age is None or not 0 < stamp <= now_ms
        else "stale"
        if pool["positions"] and fresh <= 0
        else "fresh"
    )
    for position in pool["positions"]:
        position["valuation"] = {
            "source": "spot_bid"
            if pool["pool_id"].startswith("forward:maker:")
            else "submitted_mark"
            if pool["pool_id"].startswith("forward:margin:")
            else "submitted_close",
            "state": state,
            "observed_ms": stamp,
            "price": position["price"] if state == "fresh" else None,
            "fresh_for_ms": max(0, fresh),
        }
    if state != "fresh":
        return {"state": state, "open_value": None, "net_after_fees": None}
    value = pool["observed_value"]
    pnl = Decimal(pool["realized_after_fees"]) + Decimal(value) - Decimal(pool["open_cost"])
    return {"state": state, "open_value": value, "net_after_fees": format(pnl, "f")}


def _view(row, receipt):
    tape = row["tape"]
    closing = row["close_at"] is not None or row["result"].get("liquidated", False)
    status = "closing" if closing and _pool(row)["positions"] else "closed" if closing else "active"
    return {
        "revision_id": digest(row["pack"]),
        "status": status,
        "receipt": receipt,
        "next_close_ms": _close_ms(tape) + TF_MS[tape["timeframe"]],
        "result": row["result"],
        "blocked": len(_frames(tape)) - 1 in row["blocked"],
    }


def clock_ms(lower=1, upper=None):
    """A backward clock or an elapsed exclusive deadline invalidates this commit."""
    ns = time.time_ns()
    if type(ns) is not int:
        raise Conflict
    stamp = ns // 1_000_000
    if not lower <= stamp < 8_640_000_000_000_000 or (upper is not None and stamp >= upper):
        raise Conflict
    return stamp


def same_generation(recorded, expected):
    return type(recorded) is int and recorded >= 0 and recorded == expected


def latest_generation(recorded, observed):
    # Reductions must not teach an established account to trust a restored, older home.
    return max((n for n in (recorded, observed) if type(n) is int and n >= 0), default=None)


def safe_pool(home, pool, expires_ms):
    """Return the exclusive entry deadline, or None when the reduction must stand."""
    if not global_loss.enabled(home):
        return expires_ms
    try:
        # Anchor before the report so time spent reading wallets cannot extend a mark.
        anchor = clock_ms()
        report = global_loss.report(home, candidate=pool)
        if any(item["state"] != "clear" for item in report["usage"].values()):
            return None
        if pool["currency"] in report["limits"]:
            # Even a flat reduction could become a first purchase.
            expires_ms = min(expires_ms, pool["observed_ms"] + report["max_age_seconds"] * 1000)
        for remaining in report["fresh_for_ms"].values():
            if remaining is not None:
                expires_ms = min(expires_ms, anchor + remaining)
        return expires_ms
    except (OSError, ValueError, ArithmeticError, TypeError):
        return None


def command(home, revision, body, snapshot):
    if not re.fullmatch("[a-f0-9]{64}", revision) or not isinstance(body, dict):
        raise ValueError
    path = _root(home) / (revision + ".json")
    action = body["action"]
    fields = {"start": {"observation"}, "read": set(), "advance": {"receipt", "observation"}, "close": {"receipt"}}
    if set(body) != fields[action] | {"action"}:
        raise ValueError
    with home_file_lock(home, ".forward.lock") as locked:
        if not locked:
            raise Conflict
        now = clock_ms() if action != "read" else None
        generation = snapshot.generation if not snapshot.engaged else None
        if action == "start":
            draft = StrategyDraftService(home).get(revision)
            if path.exists() or not draft or draft["state"] != "validated" or digest(draft["pack"]) != revision:
                raise Conflict
            tape = body["observation"]
            if (
                not isinstance(tape, dict)
                or "frozen_ms" in tape
                or len(_frames(tape)) > 2048
                or not _close_ms(tape) <= now < _close_ms(tape) + TF_MS[tape["timeframe"]]
            ):
                raise ValueError
            row = {
                "pack": draft["pack"],
                "started_ms": now,
                "tape": tape,
                "blocked": list(range(len(_frames(tape)))),
                "close_at": None,
            }
        else:
            if not path.exists():
                raise Conflict
            row, receipt = _load(path)
            prior = row["result"]["fills"]
            if action == "read":
                return _view(row, receipt)
            if receipt != body["receipt"] or _view(row, receipt)["status"] == "closed":
                raise Conflict
            tape = row["tape"]
            if action == "close":
                if row["close_at"] is not None:
                    raise Conflict
                interval = TF_MS[tape["timeframe"]]
                # A close request cannot trade at an opening price already in the past.
                row["close_at"] = len(_frames(tape)) + max(0, (now - _close_ms(tape) + interval - 1) // interval)
            else:
                _append(tape, body["observation"])
                if len(_frames(tape)) >= MAX_BARS and row["close_at"] is None:
                    row["close_at"] = len(_frames(tape)) - 1
                if _close_ms(tape) > now:
                    raise ValueError
                start = row["started_ms"]
                floor = row.get("resumed_ms", start)
                # Legacy nonzero generations have no evidence of the first check after release.
                reset = not same_generation(row["generation"], generation) or (
                    generation != 0 and "resumed_ms" not in row
                )
                if (
                    reset
                    or type(start) is not int
                    or type(floor) is not int
                    or not 0 < start <= floor <= _frames(tape)[-1]["ts_ms"]
                    or now - _close_ms(tape) >= TF_MS[tape["timeframe"]]
                ):
                    generation = None
        # Price the frame with and without new exposure before the short commit lock.
        if action == "advance":
            reductions = {**row, "blocked": [*row["blocked"], len(_frames(tape)) - 1]}
            reductions["result"] = _run(reductions)
        if action != "advance" or (generation is not None and row["close_at"] is None):
            row["result"] = _run(row)
        with live_gate.entry_decision(home, generation) as allowed:
            deadline = None
            if action == "start":
                if not allowed:
                    raise Conflict
                deadline = _close_ms(tape) + TF_MS[tape["timeframe"]]
            elif action == "advance" and allowed and row["close_at"] is None:
                deadline = safe_pool(home, _pool(reductions), _close_ms(tape) + TF_MS[tape["timeframe"]])
            checked = clock_ms(now)
            if action == "start":
                row["started_ms"] = checked
                if generation:
                    row["resumed_ms"] = checked
            elif action == "advance":
                if deadline is None or checked >= deadline:
                    row = reductions
                    deadline = None
                if reset:
                    # This check may process an old bar. Its close is not the release time.
                    row["resumed_ms"] = max(checked, floor) if type(floor) is int else checked
            if action != "start" and row["result"]["fills"][: len(prior)] != prior:
                raise Conflict
            row["generation"] = latest_generation(row.get("generation"), snapshot.generation)
            receipt = digest(row)
            view = _view(row, receipt)
            _pool(row)
            path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps({**row, "receipt": receipt}, allow_nan=False).encode()
            clock_ms(checked, deadline)
            atomic_write(path, data, mode=0o600)
            live_gate.check_paper_loss(home)
            return view
