"""Isolated, versioned variants of an active spot run's verified replay window."""

import hashlib
import json

from krellbot import __version__
from krellbot.application.paper_replay_compare import ReplayInputs
from krellbot.backtest.engine import MAX_MONEY, STOP_MODELS, Backtester, LoopState, NumericRangeExceeded
from krellbot.backtest.ledger import Ledger
from krellbot.domain.spot_fill_models import declaration
from krellbot.venues.paper import SLIPPAGE_BPS


def _encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(_encode(value)).hexdigest()


def stop_variant(replay: ReplayInputs, stop_model: str) -> dict:
    """Step the same pack and fee model on a new ledger. Only the stop rule varies."""
    if replay.starting_cash > MAX_MONEY:
        raise NumericRangeExceeded
    engine = Backtester(
        replay.pack,
        replay.candles,
        starting_cash=replay.starting_cash,
        fee_bps=replay.fee_bps,
        slippage_bps=SLIPPAGE_BPS,
        stop_model=stop_model,
    )
    targets = engine.prepare_targets()
    state = LoopState()
    ledger = Ledger(cash=replay.starting_cash)
    ordered = hashlib.sha256()
    first_stop = None
    stop_count = raises = 0
    for t in range(replay.start, len(replay.candles)):
        candle = replay.candles[t]
        before = state.stop_price
        legs = engine.step_bar(t, targets[t], ledger, state)
        if ledger.equity(candle.close) > MAX_MONEY:
            raise NumericRangeExceeded
        if ledger.qty > 0 and before is not None and state.stop_price is not None and state.stop_price > before:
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
        ordered.update(_encode([candle.ts_ms, targets[t].reason, state.stop_price, legs, ledger.qty]) + b"\n")
    equity = ledger.equity(replay.candles[-1].close)
    scenario = {
        "engine_version": __version__,
        "venue": replay.venue,
        "pair": replay.pair,
        "pack_id": replay.pack["id"],
        "pack_sha256": replay.pack_sha256,
        "data_manifest_sha256": replay.data_manifest_sha256,
        "stop_model": {"id": stop_model, "assumptions": STOP_MODELS[stop_model]},
        "fill_model": declaration("next_open", replay.pack["timeframe"]),
        "fee_bps": replay.fee_bps,
        "slippage_bps": SLIPPAGE_BPS,
        "starting_cash": str(replay.starting_cash),
        "history_bars": replay.start,
        "trade_from_ms": replay.candles[replay.start].ts_ms,
        "to_ms": replay.candles[-1].ts_ms,
    }
    return {
        "schema_version": "1",
        "status": "simulated",
        **scenario,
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
