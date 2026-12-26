"""Replay a target-weight paper basket over local recordings with one spendable cash balance.

The local basket-replay route (`api/grid.py`) and forward paper accounts (`application.forward`) call it. It reads
no wallet, arms nothing and sends nothing.
"""

from __future__ import annotations

import math
from decimal import ROUND_FLOOR, Decimal, Inexact, localcontext
from fractions import Fraction

from krellbot.application.research_portfolio import market_identity
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.domain.spot_fill_models import BASKET_MODELS, declaration
from krellbot.execution.grid import CONTEXT, ZERO, _inputs, _text
from krellbot.pack import evaluate
from krellbot.pack.formats import pack_format
from krellbot.pack.lint import check_document
from krellbot.pack.spot_plan import signal_rules

# A result stays within tens of megabytes, as a grid replay's does.
MAX_FILLS = 100_000
# Stops keep the recording's twelve decimal places and round down to them.
TICK = Decimal("0.000000000001")
TAPE_KEYS = {"venue", "timeframe", "cash", "fee_bps", "series"}
# A stop never sits above the pack's distance from its purchase price.
FLOOR = CONTEXT.copy()
FLOOR.rounding = ROUND_FLOOR
# The ledger never rounds: an amount that needs more digits is refused.
EXACT = CONTEXT.copy()
EXACT.traps[Inexact] = True
TOO_PRECISE = "amounts exceed exact decimal precision"


def replay_basket(pack: dict, tape: dict, *, close_ms: int | None = None) -> dict:
    """Replay a validated 1.1 basket over one recording per market. Malformed input raises ValueError.

    Only a forward paper account passes ``close_ms``. From the first bar opening at or after it nothing buys, and
    every holding that a stop has not sold at the open sells there as a manual exit.
    """
    try:
        with localcontext(CONTEXT):
            return _replay(pack, tape, close_ms)
    except RecursionError:
        raise ValueError("plan or recording nests too deeply") from None
    except Inexact:
        raise ValueError(TOO_PRECISE) from None


def _lots(amount: Fraction) -> Decimal:
    """Whole lots of 0.00000001 at or below an exact amount: no sale exceeds holdings and no purchase exceeds cash."""
    return Decimal(f"{math.floor(amount * 100_000_000)}E-8")


def check_plan(pack: dict) -> None:
    """Refuse a basket whose markets, targets and account cap cannot run together, whatever its recording."""
    with localcontext(CONTEXT):
        _terms(pack)


def _terms(pack):
    """The plan's own checks: one quote, an asset for each market, targets for exactly those, within the cap."""
    try:
        invalid = pack_format(pack) != "spot_plan" or check_document(pack) or "basket" not in pack["execution"]
    except OverflowError:  # The mode rules read numbers as floats, so a huge integer cannot be checked.
        invalid = True
    if invalid:
        raise ValueError("expected a validated basket")
    try:
        identity = digest(pack)
    except (TypeError, ValueError):  # Only JSON values have a digest.
        raise ValueError("expected a validated basket") from None
    quote, assets = None, {}
    for market in pack["markets"]:
        pair = market_identity(market["venue"], market["pair"])
        if pair is None:
            raise ValueError("unreadable market pair")
        asset, currency = pair
        if asset in assets or asset == currency or quote not in (None, currency):
            raise ValueError("use distinct assets from one quote pool")
        quote, assets[asset] = currency, market["pair"]
    written = {row["symbol"]: Decimal(str(row["weight_pct"])) for row in pack["mode"]["targets"]}
    written.setdefault(quote, ZERO)
    if set(written) != {*assets, quote}:
        raise ValueError("targets must name every market asset and nothing but the quote")
    if 100 - written[quote] > int(pack["risk"]["max_account_pct"]):
        raise ValueError("asset weights exceed the account cap")
    return identity, quote, assets, written


def _prepare(pack, tape):
    """Check the plan and every frame before any bar is replayed."""
    identity, quote, assets, written = _terms(pack)
    if not isinstance(tape, dict) or not TAPE_KEYS <= set(tape) <= TAPE_KEYS | {"frozen_ms"}:
        raise ValueError("invalid basket recording")
    series = tape["series"]
    if not isinstance(series, dict) or set(series) != {market["pair"] for market in pack["markets"]}:
        raise ValueError("expected one series per market")
    bars, stamps = {}, None
    for asset, name in assets.items():
        one = {key: tape[key] for key in ("venue", "timeframe", "cash", "fee_bps")}
        cash, fee, bars[asset] = _inputs(pack, {**one, "pair": name, "frames": series[name]}, False)
        times = [bar.ts_ms for bar in bars[asset]]
        if stamps is not None and times != stamps:
            raise ValueError("unaligned timestamps")
        stamps = times
    if fee >= 1:  # A sale would return nothing, and the funding solve needs a positive slope.
        raise ValueError("invalid fee")
    frozen = tape.get("frozen_ms", [])
    if (
        not isinstance(frozen, list)
        or len(frozen) > len(stamps)
        or any(type(stamp) is not int for stamp in frozen)
        or len(set(frozen)) != len(frozen)
        or not set(frozen) <= set(stamps)
    ):
        raise ValueError("invalid frozen timestamps")
    signal = next(asset for asset, name in assets.items() if name == pack["execution"]["basket"]["signal_pair"])
    return identity, cash, fee, bars, quote, written, set(frozen), signal


def _net(equity, values, goals, fee):
    """The net equity N that pays every fee: N + fee * sum(|goal * N - value|) = equity. All exact fractions.

    The left side rises with N and bends only where an asset's target meets its value,
    so N is solved on the segment that holds it.
    """
    if not fee:
        return equity

    def cost(net):
        return net + fee * sum(abs(goals[asset] * net - value) for asset, value in values.items())

    low, buying = Fraction(0), set()
    for bend, asset in sorted((value / goals[asset], asset) for asset, value in values.items()):
        if cost(bend) > equity:
            break
        low = bend
        buying.add(asset)
    slope = 1 + fee * sum(goals[asset] if asset in buying else -goals[asset] for asset in values)
    return low + (equity - cost(low)) / slope


def _replay(pack, tape, close_ms=None):
    """Signals come from the signal pair's preceding closed bar. Each bar runs in time order: its open, then its low."""
    identity, cash, fee, bars, quote, written, frozen, signal = _prepare(pack, tape)
    starting_cash = cash
    goals = {symbol: weight / 100 for symbol, weight in written.items()}
    shares = {symbol: Fraction(weight) / 100 for symbol, weight in written.items()}
    targets = evaluate.run_series(signal_rules(pack), bars[signal])
    threshold = Decimal(str(pack["mode"]["threshold_pct"]))
    with localcontext(FLOOR):
        protection = 1 - Decimal(str(pack["risk"]["stop"]["pct"])) / 100
    if not protection:  # A 100% stop: 1 - 1 is negative zero under ROUND_FLOOR. Its stops sit at zero.
        protection = protection.copy_abs()
    assets = sorted(bars)
    holdings = dict.fromkeys(assets, ZERO)
    stops = dict.fromkeys(assets)
    fills, decisions = [], []

    def drift(prices):
        """Equity and the largest gap between a weight and its target, in percentage points."""
        values = {asset: holdings[asset] * prices[asset] for asset in assets}
        equity = cash + sum(values.values())
        values[quote] = cash
        return equity, max(abs(value / equity - goals[asset]) for asset, value in values.items()) * 100

    def trade(index, asset, side, qty, price, reason):
        nonlocal cash
        if not qty:
            return
        if len(fills) >= MAX_FILLS:
            raise ValueError(f"expected at most {MAX_FILLS} fills")
        with localcontext(EXACT):
            amount = qty * price
            charge = amount * fee
            if side == "buy":
                cash = cash - amount - charge
                holdings[asset] = holdings[asset] + qty
            else:
                cash = cash + amount - charge
                holdings[asset] = holdings[asset] - qty
        if side == "buy":
            with localcontext(FLOOR):
                stop = price * protection
                stop = stop.quantize(TICK) if stop.as_tuple().exponent < -12 else stop
            stops[asset] = stop if stops[asset] is None else max(stops[asset], stop)  # A lower buy never lowers it.
        elif not holdings[asset]:
            holdings[asset], stops[asset] = ZERO, None
        fills.append(
            {
                "bar": index,
                "symbol": asset,
                "side": side,
                "qty": _text(qty),
                "price": _text(price),
                "fee": _text(charge),
                "cash": _text(cash),
                "reason": reason,
            }
        )

    def rebalance(index, prices, buys_allowed):
        """Sell every excess first, then buy each shortfall from the cash on hand. Whether a buy was refused.

        Targets are exact fractions: only the final quantities round, down to whole lots.
        """
        price = {asset: Fraction(prices[asset]) for asset in assets}
        values = {asset: Fraction(holdings[asset]) * price[asset] for asset in assets}
        net = _net(Fraction(cash) + sum(values.values()), values, shares, Fraction(fee))
        goal = {asset: shares[asset] * net for asset in assets}
        for asset in assets:
            if values[asset] > goal[asset]:
                qty = min(holdings[asset], _lots((values[asset] - goal[asset]) / price[asset]))
                trade(index, asset, "sell", qty, prices[asset], "rebalance")
        refused = False
        for asset in assets:
            if goal[asset] > values[asset]:
                qty = _lots(min(goal[asset] - values[asset], Fraction(cash) / (1 + Fraction(fee))) / price[asset])
                if buys_allowed:
                    trade(index, asset, "buy", qty, prices[asset], "rebalance")
                else:
                    refused = refused or bool(qty)
        return refused

    for i in range(1, len(targets)):
        frame = {asset: bars[asset][i] for asset in assets}
        opens = {asset: bar.open for asset, bar in frame.items()}
        signal = targets[i - 1].reason
        reason, first, opening = signal, len(fills), None
        # At the open only the open is known. A holding that opens at or below its stop sells there.
        gapped = [asset for asset in assets if holdings[asset] and opens[asset] <= stops[asset]]
        for asset in gapped:
            trade(i, asset, "sell", holdings[asset], opens[asset], "stop")
        if close_ms is not None and frame[assets[0]].ts_ms >= close_ms:
            for asset in assets:
                trade(i, asset, "sell", holdings[asset], opens[asset], "manual_exit")
            reason = "close"
        elif signal == "exit":
            for asset in assets:
                trade(i, asset, "sell", holdings[asset], opens[asset], "signal_exit")
        elif gapped:
            reason = "stop"  # Nothing is bought back on the bar a stop sold.
        elif signal == "entry":
            _, opening = drift(opens)
            reason = "within_band"
            if opening > threshold:
                reason = "frozen" if rebalance(i, opens, frame[assets[0]].ts_ms not in frozen) else "rebalance"
        # During the bar, a low at or below a stop, including one a purchase at this open set, sells there.
        for asset in assets:
            if holdings[asset] and frame[asset].low <= stops[asset]:
                trade(i, asset, "sell", holdings[asset], stops[asset], "stop")
                if reason in ("warmup", "flat", "within_band"):  # A bar that held at its open reads as its stop.
                    reason = "stop"
        closes = {asset: bar.close for asset, bar in frame.items()}
        equity, closing = drift(closes)
        decisions.append(
            {
                "bar": i,
                "signal": signal,
                "reason": reason,
                "first_fill": first,
                "open_drift_pct": None if opening is None else _text(opening),
                "max_drift_pct": _text(closing),
                "cash": _text(cash),
                "equity": _text(equity),
            }
        )
    weights = [
        {
            "symbol": asset,
            "quantity": _text(holdings[asset]),
            "target_pct": _text(written[asset]),
            "weight_pct": _text(holdings[asset] * closes[asset] * 100 / equity),
            "stop": None if stops[asset] is None else _text(stops[asset]),
        }
        for asset in assets
    ]
    weights.append(
        {
            "symbol": quote,
            "quantity": _text(cash),
            "target_pct": _text(written[quote]),
            "weight_pct": _text(cash * 100 / equity),
            "stop": None,
        }
    )
    ledger = {
        "starting_cash": _text(starting_cash),
        "quote": quote,
        "cash": _text(cash),
        "equity": _text(equity),
        "weights": weights,
    }
    return {
        "version": 1,
        "mode": "paper_replay",
        "model": declaration(pack["execution"]["basket"]["model"], pack["timeframe"], BASKET_MODELS),
        "within_tolerance": closing <= threshold,
        **ledger,
        "fills": fills,
        "decisions": decisions,
        "sha256": {
            "pack": identity,
            "recording": digest(tape),
            "cash": digest(ledger),
            "decisions": digest({"signals": decisions, "fills": fills}),
        },
    }
