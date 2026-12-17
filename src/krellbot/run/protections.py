"""Rebuild spot protections after a restart from the same fills used for daily loss."""

from decimal import Context, Decimal, localcontext

from krellbot.data.candles import TF_MS
from krellbot.domain.protections import Close, assess, unknown
from krellbot.run import daily_loss
from krellbot.run.reconcile import _qty


def paper_status(home, identity, pack, *, state, starting_cash, bar_ms, stop_qty, fills, fee_bps):
    if not state or state.get("equity") is None or starting_cash is None:
        return unknown()
    with localcontext(Context(prec=60)):
        try:
            flows = daily_loss.cached_cash_flows(state)
            closed = []
            net = qty = total = Decimal(0)
            stopped = False
            for key, record in daily_loss.attributed_records(home, identity):
                detail = record["detail"]
                entry = _qty(detail, "entry_qty")
                stop = _qty(detail, "stop_qty")
                sold = _qty(detail, "exit_qty") + stop
                change = Decimal(flows[key])
                if not change.is_finite() or sold > qty:
                    return unknown()
                # Before opt-in, a paper stop and re-entry can share one
                # journal row. Separate the named buy from the net cash flow.
                next_position = Decimal(0)
                buy = Decimal(0)
                if sold and entry:
                    if stop != qty:
                        return unknown()
                    buy = daily_loss._cash(
                        identity.pair,
                        "buy",
                        entry,
                        fills,
                        {detail["entry_coid"]},
                        set(),
                        lambda _: "",
                        Decimal(fee_bps) / 10000,
                        whole=True,
                    )
                    if buy is None:
                        return unknown()
                    next_position = entry
                qty += entry - sold - next_position
                net += change - buy
                total += change
                stopped |= bool(stop)
                if sold and not qty:
                    stamp = record["bar_ts"]
                    if stamp == 0:
                        stamp = int(record["ts"]) * 1000
                    if closed and stamp < closed[-1].at_ms:
                        return unknown()
                    closed.append(Close(stamp, net, stopped))
                    net = buy
                    qty = next_position
                    stopped = False
            if stop_qty:
                # A stop attributed on this tick is in equity but not yet in the journal.
                if stop_qty > qty:
                    return unknown()
                if stop_qty == qty:
                    proceeds = Decimal(state["equity"]) - starting_cash - total
                    closed.append(Close(bar_ms, net + proceeds, True))
            return assess(
                pack["risk"]["protections"],
                closed,
                bar_ms=bar_ms,
                period_ms=TF_MS[pack["timeframe"]],
                capital=starting_cash,
            )
        except (ArithmeticError, KeyError, TypeError, ValueError, OSError):
            return unknown()


def protection_ref(arm, rules):
    """Bind the recorded decision to one arm and the rules it actually checked."""
    import hashlib
    import json

    fields = [arm.venue, arm.pair, arm.pack_id, arm.arm_id, arm.armed_at_ts, arm.pack_version, rules]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
