"""Offline isolated linear contracts. Never credit short-sale proceeds as spendable cash."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext

from krellbot.application.research_portfolio import market_identity
from krellbot.application.venue_capabilities import coverage
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.data.candles import TF_MS
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.grid import ZERO, _number, recording_inputs
from krellbot.pack import evaluate
from krellbot.pack.lint import check_document
from krellbot.pack.spot_plan import signal_rules

_TERMS = {
    "venue",
    "pair",
    "product",
    "quote",
    "lot",
    "max_leverage",
    "maintenance_bps",
    "liquidation_fee_bps",
    "rate_period_bars",
    "first_rate_ms",
    "source",
}
_FIELDS = {"venue", "pair", "timeframe", "cash", "fee_bps", "frames", "marks", "instrument", "rates"}


def _text(x):
    return format(x, "f")


def _rates(terms, rows, marks, interval):
    first = terms["first_rate_ms"]
    step = terms["rate_period_bars"] * interval
    if not marks[0].ts_ms <= first < marks[0].ts_ms + step or (first - marks[0].ts_ms) % interval:
        raise ValueError("unaligned funding calendar")
    expected = range(first, marks[-1].ts_ms + 1, step)
    if not isinstance(rows, list) or len(rows) != len(expected) or not rows:
        raise ValueError("incomplete carrying rates")
    rates = {}
    for row, stamp in zip(rows, expected, strict=True):
        if (
            not isinstance(row, dict)
            or set(row) != {"ts_ms", "rate"}
            or type(row["ts_ms"]) is not int
            or row["ts_ms"] != stamp
        ):
            raise ValueError("missing or duplicate rate")
        raw = row["rate"]
        if not isinstance(raw, str) or not raw:
            raise ValueError("expected a signed decimal rate")
        absolute = _number(raw.removeprefix("-"), allow_zero=True)
        if absolute >= 1 or (raw.startswith("-") and terms["product"] == "spot_margin_short"):
            raise ValueError("invalid carry rate")
        rates[stamp] = Decimal(raw)
    return rates


def _prepare(pack, tape, *, reductions=False):
    if not isinstance(pack, dict) or check_document(pack) or "margin" not in pack.get("execution", {}):
        raise ValueError("expected an isolated margin pack")
    if not isinstance(tape, dict) or set(tape) - {"frozen_ms"} != _FIELDS:
        raise ValueError("invalid recording")
    terms = tape["instrument"]
    plan = pack["execution"]["margin"]
    if not isinstance(terms, dict) or set(terms) != _TERMS or terms["source"] != "public_recording":
        raise ValueError("missing public economics")
    subject = {key: tape[key] for key in ("venue", "pair", "timeframe", "cash", "fee_bps", "frames")}
    cash, fee, bars = recording_inputs(pack, subject, False, reductions=reductions)
    _, _, marks = recording_inputs(pack, {**subject, "frames": tape["marks"]}, False, reductions=reductions)
    market = market_identity(tape["venue"], tape["pair"])
    if (
        not market
        or market[1] != terms["quote"]
        or terms["product"] != plan["product"]
        or (terms["venue"], terms["pair"]) != (tape["venue"], tape["pair"])
    ):
        raise ValueError("wrong instrument")
    # Underlying market identity only. Spot availability never supplies a derivative rate.
    if tape["pair"] not in coverage()["spot"].get(tape["venue"], {}).get("instruments", {}):
        raise ValueError("unknown underlying")
    if any(
        type(terms[k]) is not int
        for k in ("first_rate_ms", "rate_period_bars", "max_leverage", "maintenance_bps", "liquidation_fee_bps")
    ):
        raise ValueError("expected integral contract terms")
    leverage = int(plan["leverage"])
    if not (
        1 <= terms["rate_period_bars"] <= 1000000
        and leverage <= terms["max_leverage"] <= 1000
        and 0 < terms["maintenance_bps"] * leverage < 10000
        and 0 <= terms["liquidation_fee_bps"] < 10000
        and fee < 1
    ):
        raise ValueError("invalid margin economics")
    if [row.ts_ms for row in bars] != [row.ts_ms for row in marks]:
        raise ValueError("missing mark")
    frozen = tape.get("frozen_ms", [])
    if (
        not isinstance(frozen, list)
        or any(type(ts) is not int for ts in frozen)
        or set(frozen) - {row.ts_ms for row in bars}
    ):
        raise ValueError("invalid frozen frames")
    rates = _rates(terms, tape["rates"], marks, TF_MS[tape["timeframe"]])
    return cash, fee, bars, marks, rates, set(frozen), _number(terms["lot"])


@dataclass
class Position:
    cash: Decimal
    sign: int
    qty: Decimal = ZERO
    entry: Decimal = ZERO
    margin: Decimal = ZERO
    stop: Decimal = ZERO
    carry: Decimal = ZERO
    uncovered: Decimal = ZERO
    liquidated: bool = False

    def collateral(self, mark):
        return self.margin + self.sign * self.qty * (mark - self.entry)

    def boundary(self, maintenance):
        if not self.qty:
            return None
        boundary = (self.sign * self.entry - self.margin / self.qty) / (self.sign - maintenance)
        return _text(boundary) if boundary > 0 else None


def replay_margin(pack, tape):
    with localcontext(replay_context()):
        return _simulate(pack, tape)


def _simulate(pack, tape, *, blocked=(), close_at=None):
    cash, fee, bars, marks, rates, frozen, lot = _prepare(pack, tape, reductions=close_at is not None)
    frozen.update(bars[i].ts_ms for i in blocked)
    terms = tape["instrument"]
    plan = pack["execution"]["margin"]
    perpetual = plan["product"] == "linear_perpetual"
    state = Position(cash, 1 if plan["side"] == "long" else -1)
    maintenance = Decimal(terms["maintenance_bps"]) / 10000
    penalty = Decimal(terms["liquidation_fee_bps"]) / 10000
    stop_pct = Decimal(str(pack["risk"]["stop"]["pct"])) / 100
    leverage = int(plan["leverage"])
    signals = evaluate.run_series(signal_rules(pack), bars)
    fills, decisions, funding = [], [], []

    def close(price, reason):
        state.liquidated = reason == "liquidation"
        cost = state.qty * price * (fee + (penalty if state.liquidated else ZERO))
        residual = state.collateral(price) - cost
        state.cash += max(ZERO, residual)
        state.uncovered += max(ZERO, -residual)
        fills.append(
            {
                "bar": i,
                "side": "sell" if state.sign == 1 else "buy",
                "qty": _text(state.qty),
                "price": _text(price),
                "fee": _text(cost),
                "reason": reason,
                "cash": _text(state.cash),
            }
        )
        state.qty = state.margin = ZERO

    def protect(mark, *, opening=False):
        if state.collateral(mark) <= state.qty * mark * maintenance:
            close(mark, "liquidation")
        elif state.sign * (mark - state.stop) <= 0:
            close(mark if opening else state.stop, "stop")

    for i, bar in enumerate(bars):
        mark = marks[i]
        signal = signals[i - 1].reason if i else "warmup"
        was_open = bool(state.qty)
        if was_open:
            if bar.ts_ms in rates:
                rate = rates[bar.ts_ms]
                movement = state.qty * mark.open * rate * (-state.sign if perpetual else -1)
                state.margin += movement
                state.carry += movement
                funding.append(
                    {"bar": i, "rate": _text(rate), "mark": _text(mark.open), "cash_change": _text(movement)}
                )
            protect(mark.open, opening=True)
            if state.qty and close_at is not None and i >= close_at:
                close(bar.open, "manual_exit")
            elif state.qty and signal == "exit":
                close(bar.open, "signal_exit")
        elif not state.liquidated and signal == "entry" and bar.ts_ms not in frozen:
            budget = state.cash * int(pack["risk"]["max_account_pct"]) / 100
            unit = bar.open * (1 + fee * leverage)
            quantity = (budget * leverage // (unit * lot)) * lot
            if quantity:
                state.entry = bar.open
                state.qty = quantity
                state.margin = quantity * bar.open / leverage
                cost = quantity * bar.open * fee
                state.cash -= state.margin + cost
                state.stop = bar.open * (1 - state.sign * stop_pct)
                fills.append(
                    {
                        "bar": i,
                        "side": "buy" if state.sign == 1 else "sell",
                        "qty": _text(quantity),
                        "price": _text(bar.open),
                        "fee": _text(cost),
                        "reason": "entry",
                        "cash": _text(state.cash),
                    }
                )
                protect(mark.open, opening=True)
        if state.qty:
            protect(mark.low if state.sign == 1 else mark.high)
        equity = state.cash + state.collateral(mark.close)
        decisions.append(
            {
                "bar": i,
                "signal": signal,
                "frozen": bar.ts_ms in frozen,
                "margin": _text(state.margin),
                "equity": _text(equity),
                "liquidation_price": state.boundary(maintenance),
                "maintenance": _text(state.qty * mark.close * maintenance),
                "signed_quantity": _text(state.sign * state.qty),
            }
        )
    ledger = {
        "cash": _text(state.cash),
        "equity": _text(equity),
        "margin": _text(state.margin),
        "signed_quantity": _text(state.sign * state.qty),
        "carrying_cash": _text(state.carry),
        "liquidated": state.liquidated,
        "uncovered": _text(state.uncovered),
    }
    return {
        "version": 1,
        "mode": "paper_replay",
        "model": declaration("isolated_mark", tape["timeframe"]),
        **ledger,
        "product": plan["product"],
        "venue": terms["venue"],
        "pair": terms["pair"],
        "side": plan["side"],
        "leverage": leverage,
        "quote": terms["quote"],
        "funding": funding,
        "fills": fills,
        "decisions": decisions,
        "sha256": {
            "pack": digest(pack),
            "recording": digest(tape),
            "decisions": digest({"decisions": decisions, "fills": fills, "funding": funding}),
            "cash": digest(ledger),
        },
    }
