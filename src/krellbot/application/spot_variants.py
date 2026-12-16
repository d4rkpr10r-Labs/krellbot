"""Isolated, versioned variants of an active spot run's verified replay window."""

import hashlib
import json
from decimal import Decimal
from itertools import pairwise

from krellbot import __version__
from krellbot.application.paper_replay_compare import ReplayInputs
from krellbot.backtest.engine import MAX_MONEY, RATCHETED_STOP, STOP_MODELS, Backtester, LoopState, NumericRangeExceeded
from krellbot.backtest.ledger import Ledger
from krellbot.data.candles import TF_MS
from krellbot.domain.spot_fill_models import declaration
from krellbot.venues.paper import SLIPPAGE_BPS


def _encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(_encode(value)).hexdigest()


def stop_variant(replay: ReplayInputs, stop_model: str, *, selected_ms: int | None = None) -> dict:
    """Step the same pack and fee model on a new ledger. Only the stop rule varies."""
    return _simulate(replay, stop_model, "next_open", replay.fee_bps, SLIPPAGE_BPS, selected_ms=selected_ms)


def variant_settings(replay: ReplayInputs, stop_model: str, timing: str, fee: int, slip: int) -> dict:
    scenario = {
        "engine_version": __version__,
        "venue": replay.venue,
        "pair": replay.pair,
        "pack_id": replay.pack["id"],
        "pack_sha256": replay.pack_sha256,
        "data_manifest_sha256": replay.data_manifest_sha256,
        "stop_model": {"id": stop_model, "assumptions": STOP_MODELS[stop_model]},
        "fill_model": declaration(timing, replay.pack["timeframe"]),
        "fee_bps": fee,
        "slippage_bps": slip,
        "starting_cash": str(replay.starting_cash),
        "history_bars": replay.start,
        "trade_from_ms": replay.candles[replay.start].ts_ms,
        "to_ms": replay.candles[-1].ts_ms,
    }
    if timing == "bar_close":
        scenario["pricing_note"] = "Only closed bars. Signals fill at their own close. Protection begins next bar."
        scenario["fill_model"]["assumptions"] = scenario["pricing_note"]
        scenario["fill_model"]["execution_variant"] = "closed_bar_next_bar_protection_v1"
    return scenario


def _simulate(
    replay: ReplayInputs,
    stop_model: str,
    timing: str,
    fee: int,
    slip: int,
    decisions: list[tuple] | None = None,
    *,
    selected_ms: int | None = None,
) -> dict:
    if replay.starting_cash > MAX_MONEY:
        raise NumericRangeExceeded
    engine = Backtester(
        replay.pack,
        replay.candles,
        starting_cash=replay.starting_cash,
        fee_bps=fee,
        slippage_bps=slip,
        fill_model=timing,
        stop_model=stop_model,
    )
    targets = engine.prepare_targets()
    state = LoopState()
    ledger = Ledger(cash=replay.starting_cash)
    ordered = hashlib.sha256()
    first_stop = selected = None
    stop_count = raises = 0
    for t in range(replay.start, len(replay.candles)):
        candle = replay.candles[t]
        before = state.stop_price
        held_at_open = ledger.qty > 0
        legs = engine.step_bar(t, targets[t], ledger, state)
        if ledger.equity(candle.close) > MAX_MONEY:
            raise NumericRangeExceeded
        # A fresh close entry sets its first stop. Ignore the previous long's stale stop.
        if (
            stop_model == RATCHETED_STOP
            and (held_at_open or timing == "next_open")
            and ledger.qty > 0
            and before is not None
            and state.stop_price is not None
            and state.stop_price > before
        ):
            raises += 1
        for leg in legs:
            if leg["is_stop"]:
                stop_count += 1
                if first_stop is None:
                    first_stop = {
                        "index": t - replay.start,
                        "bar_ts": candle.ts_ms,
                        "trigger": str(before),
                        "price": str(leg["price"]),
                    }
        if candle.ts_ms == selected_ms:
            # Inspect the requested candle in the original sequence. A pending
            # order can carry a future stop, but a flat ledger has no resting stop.
            selected = {
                "bar_ts": candle.ts_ms,
                "index": t - replay.start,
                "signal": targets[t].reason,
                "queued": state.pending.side if state.pending else None,
                "position_before": "long" if held_at_open else "flat",
                "position_after": "long" if ledger.qty > 0 else "flat",
                "stop_before": str(before) if held_at_open and before is not None else None,
                "stop_after": str(state.stop_price) if ledger.qty > 0 and state.stop_price is not None else None,
                "fills": [
                    {
                        "kind": "stop" if leg["is_stop"] else leg["side"],
                        "trigger": str(before) if leg["is_stop"] and before is not None else None,
                        "price": str(leg["price"]),
                        "qty": str(leg["qty"]),
                    }
                    for leg in legs
                    if leg["qty"] > 0
                ],
                "unfunded": any(leg["qty"] == 0 for leg in legs),
            }
        if decisions is not None:
            # Count changed actions and position direction separately from prices or quantity changes.
            actions = tuple((leg["side"], leg["is_stop"], leg["qty"] > 0) for leg in legs)
            decisions.append((actions, ledger.qty > 0))
        ordered.update(_encode([candle.ts_ms, targets[t].reason, state.stop_price, legs, ledger.qty]) + b"\n")
    if selected_ms is not None and selected is None:
        return {
            "schema_version": "1",
            "status": "unavailable",
            "unavailable": {
                "code": "selected_bar_unavailable",
                "message": "The selected bar is missing from the verified replay window.",
            },
        }
    equity = ledger.equity(replay.candles[-1].close)
    scenario = variant_settings(replay, stop_model, timing, fee, slip)
    return {
        "schema_version": "1",
        "status": "simulated",
        **scenario,
        **({"selected": selected} if selected is not None else {}),
        "scenario_sha256": _digest(scenario),
        "ordered_decision_sha256": ordered.hexdigest(),
        "cash_sha256": _digest([ledger.cash, ledger.qty, equity]),
        "bar_count": len(replay.candles) - replay.start,
        "stop_count": stop_count,
        "first_stop": first_stop,
        "raise_count": raises,
        "final_equity": str(equity),
        "pnl": str(equity - replay.starting_cash),
    }


def bar_sensitivity(replay: ReplayInputs, stop_model: str) -> dict:
    """Cross two execution timings with nominal, zero and doubled costs."""
    period = TF_MS[replay.pack["timeframe"]]
    if any(b.ts_ms - a.ts_ms != period for a, b in pairwise(replay.candles)):
        return {
            "status": "unavailable",
            "schema_version": "1",
            "unavailable": {
                "code": "incomplete_bars",
                "message": "The sensitivity sweep needs consecutive candles, including indicator history.",
            },
        }
    variants = []
    reference = []
    for timing in ("next_open", "bar_close"):
        for factor in (1, 0, 2):
            decisions = []
            row = _simulate(replay, stop_model, timing, replay.fee_bps * factor, SLIPPAGE_BPS * factor, decisions)
            if not variants:
                reference = decisions
                baseline_pnl = Decimal(row["pnl"])
            changes = 0
            first = None
            for i, (nominal, variant) in enumerate(zip(reference, decisions, strict=True)):
                if nominal != variant:
                    changes += 1
                    if first is None:
                        first = {"index": i, "bar_ts": replay.candles[replay.start + i].ts_ms}
            variants.append(
                {
                    **row,
                    "decision_changes": changes,
                    "first_change": first,
                    "pnl_delta": str(Decimal(row["pnl"]) - baseline_pnl),
                }
            )
    return {
        "schema_version": "1",
        "status": "simulated",
        "baseline_sha256": variants[0]["scenario_sha256"],
        "variants": variants,
    }
