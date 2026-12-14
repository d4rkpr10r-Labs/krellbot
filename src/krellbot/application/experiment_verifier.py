"""Explicit, isolated experiment reproduction. No imported account or receipt is restored."""

from __future__ import annotations

import re
from decimal import Decimal
from itertools import zip_longest

from krellbot.backtest.engine import MAX_MONEY, Backtester, LoopState
from krellbot.backtest.ledger import Ledger
from krellbot.data.cache import CSV_HEADER
from krellbot.data.candles import TF_MS
from krellbot.data.spot_public import validated_candle
from krellbot.pack import lint
from krellbot.pack.event_contract import check_event
from krellbot.pack.formats import pack_format
from krellbot.predictions.replay import replay
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, check_holdout_lock

_FIELDS = ("open", "high", "low", "close", "volume")
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,16})?")


def _value(n):
    return None if n is None else format(n, "f")


def _csv_decimal(value):
    # The Research cache writes Decimal using str, e.g. 1E-8. Bound the
    # exponent and require the writer's spelling before fixed expansion.
    if re.fullmatch(r"(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,16})?E[+-][0-9]{1,2}", value):
        number = Decimal(value)
        if str(number) == value:
            value = format(number, "f")
    if not _PRICE.fullmatch(value):
        raise ValueError("Invalid experiment CSV.")
    return value


@manifest.arithmetic()
def csv_attachment(pack, market, text):
    """Convert one complete Research file to v1 candles, without dropping or sorting rows.

    The experiment digest identifies canonical candles. No filenames, cache
    lookups or user-supplied formulas enter the verifier. spot_inputs still
    validates OHLC, time coverage and the receiving workstation's holdout.
    """
    if (
        pack_format(pack) != "spot"
        or not isinstance(market, dict)
        or set(market) != {"venue", "pair"}
        or not all(isinstance(value, str) and value for value in market.values())
        or market not in pack["markets"]
        or not isinstance(text, str)
        or len(text) > manifest.MAX_BYTES
        or not text.isascii()
        or text.count("\n") > manifest.MAX_STEPS + 1
    ):
        raise ValueError("Invalid experiment CSV.")
    newline = "\r\n" if "\r" in text else "\n"
    header, *lines = text.removesuffix(newline).split(newline)
    if header != CSV_HEADER or not 1 <= len(lines) <= manifest.MAX_STEPS:
        raise ValueError("Invalid experiment CSV.")
    candles = []
    for line in lines:
        if len(line) > 224:
            raise ValueError("Invalid experiment CSV.")
        stamp, *values = line.split(",", 6)
        if not re.fullmatch(r"0|[1-9][0-9]{0,14}", stamp) or len(values) != len(_FIELDS):
            raise ValueError("Invalid experiment CSV.")
        candles.append({"ts_ms": int(stamp), **dict(zip(_FIELDS, map(_csv_decimal, values), strict=True))})
    return {"format": "krellbot.candles.v1", **market, "timeframe": pack["timeframe"], "candles": candles}


def spot_inputs(home, pack, source):
    if (
        not isinstance(source, dict)
        or set(source) != {"format", "venue", "pair", "timeframe", "candles"}
        or source["format"] != "krellbot.candles.v1"
        or source["timeframe"] != pack["timeframe"]
        or {"venue": source["venue"], "pair": source["pair"]} not in pack["markets"]
        or not isinstance(source["candles"], list)
        or not 1 <= len(source["candles"]) <= manifest.MAX_STEPS
    ):
        raise ValueError("Invalid experiment data.")
    candles = []
    tf = source["timeframe"]
    for row in source["candles"]:
        if (
            not isinstance(row, dict)
            or set(row) != {"ts_ms", *_FIELDS}
            or type(row["ts_ms"]) is not int
            or not 0 <= row["ts_ms"] <= 253402300799999
            or (candles and row["ts_ms"] - candles[-1].ts_ms != TF_MS[tf])
            or any(not isinstance(row[k], str) or not _PRICE.fullmatch(row[k]) for k in _FIELDS)
        ):
            raise ValueError("Invalid experiment candle.")
        candles.append(validated_candle(row["ts_ms"], *(row[k] for k in _FIELDS)))
    lock = check_holdout_lock(
        home,
        HoldoutLockKey(pack["id"], source["venue"], source["pair"], tf),
        declared=None,
        scored_from_ms=candles[0].ts_ms,
        scored_to_ms=candles[-1].ts_ms,
        confirmation=False,
    )
    return candles, None if not lock else {
        "from_ms": lock.holdout_from_ms,
        "to_ms": lock.holdout_to_ms,
        "lock_sha256": lock.lock_sha256,
    }


def _spot(home, pack, data, cash, costs):
    manifest.validate_spot_settings(cash, costs)
    candles, holdout = spot_inputs(home, pack, data)
    engine = Backtester(
        pack,
        candles,
        starting_cash=Decimal(cash),
        fee_bps=costs["fee_bps"],
        slippage_bps=costs["slippage_bps"],
        slippage_mult=costs["slippage_mult"],
    )
    ledger, state = Ledger(Decimal(cash)), LoopState()
    rows = []
    fees = Decimal(0)
    for i, target in enumerate(engine.prepare_targets()):
        legs = engine.step_bar(i, target, ledger, state)
        if ledger.cash < 0 or ledger.equity(candles[i].close) > MAX_MONEY:
            raise ValueError("Experiment exceeds supported money range.")
        fills = []
        for leg in legs:
            fees += leg["fee"]
            fills.append(
                {
                    "side": leg["side"],
                    "is_stop": leg["is_stop"],
                    "fee": _value(leg["fee"]),
                    "quantity": _value(leg["qty"]),
                    "price": _value(leg["price"]),
                }
            )
        balance = {"cash": _value(ledger.cash), "quantity": _value(ledger.qty), "fees": _value(fees)}
        rows.append(
            {
                "at_ms": candles[i].ts_ms,
                "status": "filled" if any(leg["qty"] for leg in legs) else "observed",
                "reason": target.reason,
                "intent": state.pending.side if state.pending else None,
                "stop": _value(target.stop_price),
                "limit": None,
                "requested": None,
                "fills": fills,
                **balance,
                "payout": "0",
            }
        )
    return manifest.build(
        pack=pack,
        provider=data["venue"],
        market_id=data["pair"],
        input_sha256=manifest.digest(data),
        starting_cash=cash,
        costs=costs,
        sequence=rows,
        ledger_sha256=manifest.digest(balance),
        holdout=holdout,
    )


def _event(home, pack, data, execution):
    rows = []

    def step(at, decision, account):
        order = decision.get("order") or {}
        position = next(iter(account["positions"]), {})
        rows.append(
            {
                "at_ms": at,
                "status": decision["status"],
                "reason": decision["reason"],
                "intent": decision.get("intent"),
                "stop": None,
                "limit": decision.get("limit_price"),
                "requested": decision.get("quantity"),
                "fills": [
                    {
                        "side": order["intent"],
                        "quantity": fill["quantity"],
                        "price": fill["price"],
                        "fee": fill["fee"],
                        "is_stop": False,
                    }
                    for fill in order.get("fills", ())
                ],
                "cash": account["cash"],
                "quantity": position.get("quantity", "0"),
                "fees": account["fees"],
                "payout": position.get("payout", "0"),
            }
        )

    report = replay(
        data, {"pack": pack, "pack_revision": manifest.digest(pack)}, home=home, execution=execution, _step=step
    )
    return manifest.build(
        pack=pack,
        provider=report["provider"],
        market_id=report["market_id"],
        input_sha256=report["sha256"],
        starting_cash=report["account"]["funding"],
        costs={k: report.get(k) for k in ("fill_model", "fee_model", "execution")},
        sequence=rows,
        ledger_sha256=report["evidence"]["cash_sha256"],
    )


@manifest.arithmetic()
def record(home, pack, data, *, starting_cash=None, costs=None, execution=None):
    """Run only the validated declarative strategy against the supplied local data."""
    kind = pack_format(pack)
    if (
        kind not in ("event_contract", "spot")
        or type(pack["schema_version"]) is not int
        or len(manifest.canonical(pack)) > 256 * 1024
        or (check_event(pack) if kind == "event_contract" else lint.check(pack))
    ):
        raise ValueError("Unsupported experiment pack.")
    if kind == "spot" and execution is None:
        return _spot(home, pack, data, starting_cash, costs)
    if kind == "event_contract" and starting_cash is None and costs is None:
        return _event(home, pack, data, execution)
    raise ValueError("Invalid experiment settings.")


_GROUPS = {
    "time": ("at_ms",),
    "decision": ("status", "reason", "intent", "limit", "requested", "stop"),
    "fill": ("fills",),
    "fees": ("fees",),
    "settlement": ("payout",),
    "quantity": ("quantity",),
    "cash": ("cash",),
}


def _mismatch(reason, index=None, expected=None, actual=None):
    return {"status": "mismatch", "reason": reason, "index": index, "expected": expected, "actual": actual}


@manifest.arithmetic()
def verify(home, body, data):
    """Compare the first divergent step before the final ledger. Preserve receiving-home holdouts."""
    manifest.validate(body)
    if body["engine"] != manifest.engine_identity():
        return _mismatch("engine")
    if body["input"]["sha256"] != manifest.digest(data):
        return _mismatch("input")
    if body["input"]["kind"] == "spot":
        current = record(home, body["pack"], data, starting_cash=body["initial_state"]["cash"], costs=body["costs"])
    else:
        current = record(home, body["pack"], data, execution=body["costs"]["execution"])
    for key in ("input", "costs", "initial_state"):
        if current[key] != body[key]:
            return _mismatch(key)
    for index, (expected, actual) in enumerate(zip_longest(body["sequence"], current["sequence"])):
        if expected is None or actual is None:
            return _mismatch("count", index, expected, actual)
        for group, fields in _GROUPS.items():
            if any(expected[k] != actual[k] for k in fields):
                return _mismatch(group, index, expected, actual)
    if body["ledger_sha256"] != current["ledger_sha256"]:
        return _mismatch("ledger")
    return {
        "status": "verified",
        "count": len(current["sequence"]),
        "sequence_sha256": current["sequence_sha256"],
        "ledger_sha256": current["ledger_sha256"],
    }
