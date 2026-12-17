"""An isolated, long-only paper basket with one spendable cash balance."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal, localcontext

from krellbot.application.research_portfolio import market_identity
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.grid import LOT, ZERO, recording_inputs
from krellbot.pack import evaluate
from krellbot.pack.lint import check_document
from krellbot.pack.spot_plan import signal_rules


def _text(value):
    return format(value, "f")


def _prepare(pack, tape, *, reductions=False):
    if not isinstance(pack, dict) or check_document(pack) or "basket" not in pack.get("execution", {}):
        raise ValueError("expected a validated basket")
    if not isinstance(tape, dict) or set(tape) - {"frozen_ms"} != {"venue", "timeframe", "cash", "fee_bps", "series"}:
        raise ValueError("invalid recording")
    raw = tape["series"]
    if not isinstance(raw, dict) or len(raw) != len(pack["markets"]):
        raise ValueError("expected one series per market")
    quote = signal = stamps = None
    series = {}
    for market in pack["markets"]:
        pair = market["pair"]
        identity = market_identity(market["venue"], pair)
        if not identity or pair not in raw:
            raise ValueError("unidentified market")
        asset, currency = identity
        if asset in series or asset == currency or (quote and quote != currency):
            raise ValueError("use distinct assets from one quote pool")
        quote = currency
        one = {key: tape[key] for key in ("venue", "timeframe", "cash", "fee_bps")}
        cash, fee, bars = recording_inputs(
            pack, {**one, "pair": pair, "frames": raw[pair]}, False, reductions=reductions
        )
        times = [bar.ts_ms for bar in bars]
        if stamps is not None and times != stamps:
            raise ValueError("unaligned timestamps")
        stamps = times
        series[asset] = bars
        if pair == pack["execution"]["basket"]["signal_pair"]:
            signal = asset
    if not series or not signal or fee >= 1:
        raise ValueError("incomplete basket or invalid fee")
    rows = pack["mode"]["targets"]
    goals = {row["symbol"]: Decimal(str(row["weight_pct"])) / 100 for row in rows}
    if len(goals) != len(rows) or sum(goals.values()) != 1:
        raise ValueError("use distinct exact weights totaling 100 percent")
    goals.setdefault(quote, ZERO)
    if set(goals) != set(series) | {quote} or (1 - goals[quote]) * 100 > int(pack["risk"]["max_account_pct"]):
        raise ValueError("weights must fit the named assets and account risk cap")
    frozen = tape.get("frozen_ms", [])
    if not isinstance(frozen, list) or any(type(stamp) is not int for stamp in frozen) or set(frozen) - set(stamps):
        raise ValueError("use exact frozen timestamps")
    return cash, fee, series, quote, goals, evaluate.run_series(signal_rules(pack), series[signal]), set(frozen)


def _after_fees(equity, balances, goals, fee):
    """Solve net equity + commission on the required turnover = current equity."""
    if not fee:
        return equity
    low, high = ZERO, equity
    for _ in range(112):
        net = (low + high) / 2
        commission = sum(abs(goals[asset] * net - value) for asset, value in balances.items()) * fee
        if net + commission <= equity:
            low = net
        else:
            high = net
    return low


def replay_basket(pack, tape):
    """No access to active arms, wallets or external markets."""
    with localcontext(replay_context()):
        return _simulate(pack, tape)


def _simulate(pack, tape, *, blocked=(), close_at=None):
    cash, fee, series, quote, goals, signals, frozen = _prepare(pack, tape, reductions=close_at is not None)
    threshold = Decimal(str(pack["mode"]["threshold_pct"]))
    protection = 1 - Decimal(str(pack["risk"]["stop"]["pct"])) / 100
    assets = sorted(series)
    holdings = dict.fromkeys(assets, ZERO)
    stops = dict.fromkeys(assets, None)
    fills, decisions = [], []

    def weights(prices):
        balances = {asset: holdings[asset] * prices[asset] for asset in assets}
        equity = cash + sum(balances.values())
        actual = {**balances, quote: cash}
        drift = max(abs(value / equity - goals[asset]) * 100 for asset, value in actual.items()) if equity else None
        return equity, balances, drift

    def trade(asset, side, qty, price, reason):
        nonlocal cash
        qty = qty.quantize(LOT, rounding=ROUND_DOWN)
        if not qty:
            return
        cost = qty * price
        commission = cost * fee
        if side == "sell":
            holdings[asset] -= qty
            cash += cost - commission
            if not holdings[asset]:
                stops[asset] = None
        else:
            holdings[asset] += qty
            cash -= cost + commission
            stops[asset] = max(stops[asset] or ZERO, price * protection)
        if cash < 0 or holdings[asset] < 0:
            raise ValueError("insufficient balance")
        fills.append(
            {
                "bar": i,
                "symbol": asset,
                "side": side,
                "qty": _text(qty),
                "price": _text(price),
                "fee": _text(commission),
                "cash": _text(cash),
                "reason": reason,
            }
        )

    for i in range(1, len(signals)):
        frames = {asset: series[asset][i] for asset in assets}
        prices = {asset: bar.open for asset, bar in frames.items()}
        ts = frames[assets[0]].ts_ms
        signal = signals[i - 1].reason
        equity, balances, drift = weights(prices)
        gap = [asset for asset in assets if holdings[asset] and prices[asset] <= stops[asset]]
        reason = signal
        if close_at is not None and i >= close_at:
            reason = "manual_exit"
            for asset in assets:
                trade(asset, "sell", holdings[asset], prices[asset], reason)
        elif signal == "exit" or gap:
            reason = "exit" if signal == "exit" else "stop"
            for asset in assets if signal == "exit" else gap:
                trade(asset, "sell", holdings[asset], prices[asset], reason)
        elif signal == "entry" and equity:
            reason = "within_band"
            if drift > threshold:
                reason = "frozen" if ts in frozen or i in blocked else "rebalance"
                net = _after_fees(equity, balances, goals, fee)
                for asset in assets:
                    excess = balances[asset] - net * goals[asset]
                    if excess > 0:
                        trade(asset, "sell", excess / prices[asset], prices[asset], "rebalance")
                if ts not in frozen and i not in blocked:
                    for asset in assets:
                        deficit = net * goals[asset] - balances[asset]
                        if deficit > 0:
                            trade(
                                asset, "buy", min(deficit, cash / (1 + fee)) / prices[asset], prices[asset], "rebalance"
                            )
        for asset in assets:
            if holdings[asset] and frames[asset].low <= stops[asset]:
                trade(asset, "sell", holdings[asset], stops[asset], "stop")
        closes = {asset: frame.close for asset, frame in frames.items()}
        final, _, after = weights(closes)
        decisions.append(
            {
                "bar": i,
                "signal": signal,
                "reason": reason,
                "max_drift_pct": _text(after) if after is not None else None,
                "cash": _text(cash),
                "equity": _text(final),
            }
        )
    assets.append(quote)
    holdings[quote] = cash
    closes[quote] = Decimal(1)
    status = [
        {
            "symbol": asset,
            "quantity": _text(holdings[asset]),
            "target_pct": _text(100 * goals[asset]),
            "weight_pct": _text(100 * holdings[asset] * closes[asset] / final) if final else None,
            "stop": _text(stops[asset]) if stops.get(asset) is not None else None,
        }
        for asset in assets
    ]
    ledger = {"cash": _text(cash), "quote": quote, "equity": _text(final), "weights": status}
    return {
        "version": 1,
        "mode": "paper_replay",
        "model": declaration("next_open", pack["timeframe"]),
        "within_tolerance": after is not None and after <= threshold,
        **ledger,
        "decisions": decisions,
        "fills": fills,
        "sha256": {
            "pack": digest(pack),
            "recording": digest(tape),
            "decisions": digest({"decisions": decisions, "fills": fills}),
            "cash": digest(ledger),
        },
    }
