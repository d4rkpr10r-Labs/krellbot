"""Rerun a v1 experiment on local data and report the first step that differs.

A spot experiment runs main's research loop (`Backtester.run` and `record_legs`). An event experiment
runs main's exact prediction replay. Both run in the manifest's fixed Decimal settings. Nothing is
written to a home, no run, arm, order or receipt is restored, and no network is used. The home is
read only for its holdout locks and, for an event experiment, its sealed forecast holdout (ADR 0829).
`csv_attachment` reads a Research CSV as the spot attachment it stands for (ADR 0716).
"""

from __future__ import annotations

import re
from decimal import Decimal, DecimalException, localcontext
from itertools import zip_longest

from krellbot.application import watch_recording
from krellbot.application.research import CODE_NUMERIC_OUT_OF_RANGE, NUMERIC_OUT_OF_RANGE_MESSAGE, holdout_lock_key
from krellbot.backtest.engine import Backtester
from krellbot.backtest.trades import record_legs
from krellbot.data.cache import CSV_HEADER
from krellbot.data.candles import TF_MS
from krellbot.data.spot_public import validated_candle
from krellbot.pack import indicators, lint
from krellbot.pack.event_contract import check_event
from krellbot.pack.formats import pack_format
from krellbot.predictions import replay as prediction_replay
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockRefusal, check_holdout_lock, refusal_message
from krellbot.strategy_ir.v1 import prepare_v1

CANDLES_FORMAT = "krellbot.candles.v1"
_FIELDS = ("open", "high", "low", "close", "volume")
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,16})?")
_LAST_MS = 253402300799999
# A Research CSV row, as `data.cache` writes it: the time as `str()` of an int, then each amount as `str()` of its
# Decimal. That writes an amount below 0.000001, or one held with a positive exponent, with an exponent: 1E-8, 1E+2.
# The exponent form is bounded, so writing one out stays short. Past the bound, a zero with a positive exponent is
# still 0. Any other amount there is longer than v1 holds, as is a time of more than 15 digits: each stays text,
# unconverted, and `_candles` refuses it as it does in JSON.
_CSV_STAMP = re.compile(r"0|[1-9][0-9]*")
_CSV_PLAIN = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_CSV_EXPONENT = re.compile(r"[0-9](?:\.[0-9]{1,32})?E[+-][0-9]{1,2}")
_CSV_LONG_EXPONENT = re.compile(r"(?:[1-9](?:\.[0-9]+)?|0)E[+-][1-9][0-9]*")
_CSV_LAYOUT = (
    "Use the CSV exactly as Research saved it: its first line ts_ms,open,high,low,close,volume, then one row per bar,"
    " each ending in a line break."
)
_CSV_ONE_MARKET = (
    "A CSV names no market, so its pack must list exactly one. Use a krellbot.candles.v1 file with this pack."
)
_UNRECONCILED = "Experiment fills do not reconcile with the ledger."
# A spot run's work grows with its bars times what each bar evaluates. A unit is about one element of
# an indicator window. A bar costs 200 units, an indicator its window plus 64, a condition leaf 16. The
# limit admits 100,000 bars with four indicators at lint's longest window. It also bounds the memory the
# indicator series take. The check runs before any strategy does.
_BAR_UNITS, _INDICATOR_UNITS, _LEAF_UNITS = 200, 64, 16
MAX_SPOT_WORK = 300_000_000
# What names the input. Its count and first and last times only summarise the steps, compared one by one.
_INPUT_IDENTITY = ("provider", "market_id", "timeframe", "sha256")
_GROUPS = {
    "time": ("at_ms",),
    "decision": ("status", "reason", "intent", "limit", "requested", "stop"),
    "fill": ("fills",),
    "fees": ("fees",),
    "settlement": ("payout",),
    "quantity": ("quantity",),
    "cash": ("cash",),
}


class ExperimentRefused(ValueError):
    """The rerun refused, as a research run would. ``code`` and ``message`` name why, never a path or a result."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


# The sealed forecast holdout's refusals of an event experiment, in watch export's words (ADR 0829).
_WITHHELD = {
    "forecast_withheld": "The frozen forecast evaluation withholds this market until it is revealed.",
    "forecasts_unavailable": "The local forecast records could not be read.",
}


def _text(value):
    return None if value is None else manifest.amount(Decimal(value))


def _kind(pack):
    kind = pack_format(pack)
    if (
        kind not in ("spot", "event_contract")
        or type(pack["schema_version"]) is not int
        or len(manifest.canonical(pack)) > manifest.MAX_PACK_BYTES
        or (check_event(pack) if kind == "event_contract" else lint.check(pack))
    ):
        raise ValueError("Unsupported experiment pack.")
    return kind


def _candles(pack, data):
    """The attached candles, validated and bounded before any strategy runs."""
    if (
        not isinstance(data, dict)
        or set(data) != {"format", "venue", "pair", "timeframe", "candles"}
        or data["format"] != CANDLES_FORMAT
        or data["timeframe"] not in TF_MS
        or {"venue": data["venue"], "pair": data["pair"]} not in pack["markets"]
        or not isinstance(data["candles"], list)
        or not 1 <= len(data["candles"]) <= manifest.MAX_STEPS
    ):
        raise ValueError("Invalid experiment data.")
    step = TF_MS[data["timeframe"]]
    candles = []
    for row in data["candles"]:
        if (
            not isinstance(row, dict)
            or set(row) != {"ts_ms", *_FIELDS}
            or type(row["ts_ms"]) is not int
            or not 0 <= row["ts_ms"] <= _LAST_MS
            or (candles and row["ts_ms"] - candles[-1].ts_ms != step)
            or any(not isinstance(row[k], str) or not _PRICE.fullmatch(row[k]) for k in _FIELDS)
        ):
            raise ValueError("Invalid experiment candle.")
        candles.append(validated_candle(row["ts_ms"], *(row[k] for k in _FIELDS)))
    return candles


def _csv_amount(text):
    """An amount's attachment text: plain digits as written, or the writer's exponent written out in full."""
    if _CSV_PLAIN.fullmatch(text):
        return text
    if _CSV_EXPONENT.fullmatch(text):
        value = Decimal(text)
        # Only a spelling `str()` writes, such as 1E-8 but never 1E-08 or 1.5E+1. `_candles` then checks its size.
        if str(value) == text:
            return format(value, "f")
    elif _CSV_LONG_EXPONENT.fullmatch(text):
        return "0" if text.startswith("0E+") else text
    raise ValueError(_CSV_LAYOUT)


def csv_attachment(pack, text: str):
    """The spot attachment a complete Research CSV's text stands for, read without dropping, sorting or rounding a row.

    The file names no market or interval, so the attachment takes the pack's market and the pack's timeframe,
    and a pack with several markets is refused. Each row keeps its time and its amounts' text, with an exponent
    written out, so the same candles as JSON have the same digest. Lines end in LF or CRLF, one kind throughout,
    the last line too. The lines are counted before any row is read. `record` and `verify` then check the pack
    and the rows as they check any attachment, and a time or amount too long for v1 stays text for them to refuse.
    Raises ValueError in fixed words. Reads no path and runs nothing.
    """
    pack = pack if isinstance(pack, dict) else {}
    markets = pack.get("markets")
    if isinstance(markets, list) and len(markets) > 1:
        raise ValueError(_CSV_ONE_MARKET)
    # A pack that lists its market wrongly gets no market here, so it is refused for itself, as with JSON.
    market = markets[0] if isinstance(markets, list) and markets and isinstance(markets[0], dict) else {}
    end = "\r\n" if text.startswith(CSV_HEADER + "\r\n") else "\n"
    start = len(CSV_HEADER) + len(end)
    if not text.startswith(CSV_HEADER + end) or not text.endswith(end):
        raise ValueError(_CSV_LAYOUT)
    if text.count("\n") > manifest.MAX_STEPS + 1:
        raise ValueError("Invalid experiment data.")
    rows = text[start : -len(end)].split(end) if len(text) > start else []
    candles = []
    # `str()` spells an exponent by the context's capitals, so the caller's settings cannot change a verdict.
    with localcontext(manifest.decimal_context()):
        for row in rows:
            stamp, *amounts = row.split(",", len(_FIELDS))
            if len(amounts) != len(_FIELDS) or not _CSV_STAMP.fullmatch(stamp):
                raise ValueError(_CSV_LAYOUT)
            ts_ms = int(stamp) if len(stamp) <= 15 else stamp
            candles.append({"ts_ms": ts_ms, **dict(zip(_FIELDS, map(_csv_amount, amounts)))})
    return {
        "format": CANDLES_FORMAT,
        "venue": market.get("venue"),
        "pair": market.get("pair"),
        "timeframe": pack.get("timeframe"),
        "candles": candles,
    }


def _leaves(condition):
    if isinstance(condition, dict):
        return sum(_leaves(child) for key in ("all", "any") for child in condition.get(key, ()))
    return 1


def _units(pack):
    """The work of one bar of this pack."""
    windows = [indicators.lookback(params) for params in pack["indicators"].values()]
    stop = pack["risk"]["stop"]
    if stop["type"] == "atr":
        windows.append(int(stop["len"]))
    units = _BAR_UNITS + sum(w + _INDICATOR_UNITS for w in windows)
    return units + _LEAF_UNITS * (_leaves(pack["entry"]) + _leaves(pack["exit"]))


def _check_work(pack, steps):
    if steps * _units(pack) > MAX_SPOT_WORK:
        raise ValueError("Experiment needs more work than v1 allows.")


def _holdout(home, pack, data, candles, declared):
    """The receiving home's lock, checked as a research run checks it. Read-only."""
    key = holdout_lock_key(pack, venue=data["venue"], pair=data["pair"], timeframe=data["timeframe"])
    if key is None:
        return None
    try:
        lock = check_holdout_lock(
            home,
            key,
            declared=declared,
            scored_from_ms=candles[0].ts_ms,
            scored_to_ms=candles[-1].ts_ms,
            confirmation=False,
        )
    except HoldoutLockRefusal as exc:
        raise ExperimentRefused(exc.code, refusal_message(exc.code, key)) from None
    if lock is None:
        return None
    return {"from_ms": lock.holdout_from_ms, "to_ms": lock.holdout_to_ms, "lock_sha256": lock.lock_sha256}


def _settings(costs):
    """The cost settings a research run passes to the loop and to its fill legs."""
    mult = float(costs["slippage_mult"])
    if Decimal(str(mult)) != Decimal(costs["slippage_mult"]):
        # A research run passes the multiplier as a float. Record only one it keeps exactly.
        raise ValueError("Invalid spot settings.")
    return {"fee_bps": costs["fee_bps"], "slippage_bps": costs["slippage_bps"], "slippage_mult": mult}


def _simulate(pack, candles, cash, costs, runner=Backtester):
    """Main's research loop on these candles. Returns each bar's record, target, legs and status, and the runner.

    ``runner`` is `Backtester`, or builds a subclass of it that only observes the loop.
    """
    settings = _settings(costs)
    runners = []

    def evaluate(stripped):
        # The research run's own construction and loop.
        engine = runner(stripped, candles, starting_cash=Decimal(cash), **settings)
        runners.append(engine)
        return engine.run()

    try:
        records = prepare_v1(pack, [], len(candles) - 1, evaluate)
    except (DecimalException, OverflowError):
        raise ExperimentRefused(CODE_NUMERIC_OUT_OF_RANGE, NUMERIC_OUT_OF_RANGE_MESSAGE) from None
    engine = runners[0]
    legs = record_legs(records, starting_cash=Decimal(cash), **settings)
    if legs is None:
        raise ValueError(_UNRECONCILED)
    reports = engine.protections or [None] * len(records)
    steps = []
    for record, target, bar, report in zip(records, engine.targets, legs, reports, strict=True):
        if report is not None and report["status"] != "clear":
            status = report["status"]
        elif bar:
            status = "filled"
        elif record.fill is not None:
            status = "unfunded"
        else:
            status = "observed"
        steps.append((record, target, bar, status))
    return steps, engine


def _spot(pack, data, candles, cash, costs, holdout):
    steps, _ = _simulate(pack, candles, cash, costs)
    rows, fees = [], Decimal(0)
    for record, target, bar, status in steps:
        for leg in bar:
            # Leg by leg, in the order a research run totals them.
            fees += leg["fee"]
        rows.append(
            {
                "at_ms": record.ts_ms,
                "status": status,
                "reason": target.reason,
                "intent": None,
                "stop": None if target.stop_price is None else manifest.amount(target.stop_price),
                "limit": None,
                "requested": None,
                "fills": [
                    {
                        "side": leg["side"],
                        "quantity": manifest.amount(leg["qty"]),
                        "price": manifest.amount(leg["price"]),
                        "fee": manifest.amount(leg["fee"]),
                        "is_stop": leg["is_stop"],
                    }
                    for leg in bar
                ],
                "cash": manifest.amount(record.cash_after),
                "quantity": manifest.amount(record.qty_after),
                "fees": manifest.amount(fees),
                "payout": "0",
            }
        )
    final = {key: rows[-1][key] for key in ("cash", "quantity", "fees")}
    return manifest.build(
        pack=pack,
        provider=data["venue"],
        market_id=data["pair"],
        timeframe=data["timeframe"],
        input_sha256=manifest.digest(data),
        starting_cash=cash,
        costs=costs,
        sequence=rows,
        ledger_sha256=manifest.digest(final),
        holdout=holdout,
    )


def _event(home, pack, data, execution):
    rows = []

    def step(at_ms, decision, account):
        positions = account["positions"]
        if len(positions) > 1:
            raise ValueError("Experiment holds more than one position.")
        position = positions[0] if positions else {}
        order = decision.get("order") or {}
        rows.append(
            {
                "at_ms": at_ms,
                "status": decision["status"],
                "reason": decision["reason"],
                "intent": decision.get("intent"),
                "stop": None,
                "limit": _text(decision.get("limit_price")),
                "requested": _text(decision.get("quantity")),
                "fills": [
                    {
                        "side": order["intent"],
                        "quantity": _text(fill["quantity"]),
                        "price": _text(fill["price"]),
                        "fee": _text(fill["fee"]),
                        "is_stop": False,
                    }
                    for fill in order.get("fills", ())
                ],
                "cash": _text(account["cash"]),
                "quantity": _text(position.get("quantity", "0")),
                "fees": _text(account["fees"]),
                "payout": _text(position.get("payout", "0")),
            }
        )

    strategy = {"pack": pack, "pack_revision": manifest.digest(pack)}
    try:
        # With a home, its sealed forecast holdout refuses a withheld market before the replay runs (ADR 0829).
        report = prediction_replay.replay(data, strategy, home=home, execution=execution, _step=step)
    except watch_recording.Refused as exc:
        raise ExperimentRefused(exc.code, _WITHHELD[exc.code]) from None
    return manifest.build(
        pack=pack,
        provider=report["provider"],
        market_id=report["market_id"],
        input_sha256=report["sha256"],
        starting_cash=_text(report["account"]["funding"]),
        costs={
            "fill_model": report["fill_model"],
            "fee_model": report["fee_model"],
            "execution": report.get("execution"),
        },
        sequence=rows,
        ledger_sha256=report["evidence"]["cash_sha256"],
    )


def _event_data(data):
    if len(manifest.canonical(data)) > prediction_replay.MAX_BYTES:
        raise ValueError("Invalid experiment data.")


def record(home, pack, data, *, starting_cash=None, costs=None, execution=None):
    """Run a supported experiment on local data and return its sealed v1 document.

    A spot run takes ``starting_cash`` and ``costs`` and meets the home's holdout lock. An event run
    takes an optional queue ``execution`` and meets the home's sealed forecast holdout, unless ``home`` is None.
    Raises ValueError, or `ExperimentRefused` for a refusal.
    """
    with localcontext(manifest.decimal_context()):
        try:
            kind = _kind(pack)
            if kind == "spot" and execution is None:
                manifest.check_spot_settings(starting_cash, costs)
                candles = _candles(pack, data)
                _check_work(pack, len(candles))
                holdout = _holdout(home, pack, data, candles, None)
                return _spot(pack, data, candles, starting_cash, costs, holdout)
            if kind == "event_contract" and starting_cash is None and costs is None:
                _event_data(data)
                return _event(home, pack, data, execution)
        except (RecursionError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError("Invalid experiment inputs.") from exc
    raise ValueError("Invalid experiment settings.")


def _result(status, group=None, index=None, expected=None, actual=None, **extra):
    return {"status": status, "group": group, "index": index, "expected": expected, "actual": actual, **extra}


def verify(home, body, data):
    """Rerun ``body`` on ``data``. Compare the input's identity, costs and starting state, each step, then the ledger.

    Returns ``verified``, ``mismatch`` with the first differing group and step, or ``refused`` when the
    home's holdout lock, its sealed forecast holdout or the numeric range stops the rerun. A refusal carries no step
    or result.
    Raises ValueError for a malformed or tampered document or data.
    """
    with localcontext(manifest.decimal_context()):
        manifest.validate(body)
        engine = manifest.engine_identity()
        if body["engine"] != engine:
            return _result("mismatch", "engine", None, body["engine"], engine)
        pack, window = body["pack"], body["input"]
        try:
            if window["kind"] == "spot":
                candles = _candles(pack, data)
                _check_work(pack, len(candles))
            else:
                _event_data(data)
            digest = manifest.digest(data)
        except (RecursionError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError("Invalid experiment data.") from exc
        if digest != window["sha256"]:
            return _result("mismatch", "input", None, window["sha256"], digest)
        try:
            if window["kind"] == "spot":
                lock = body["holdout"]
                # The sender's lock counts as declared bounds: a different local lock refuses, as in research.
                declared = None if lock is None else (lock["from_ms"], lock["to_ms"])
                holdout = _holdout(home, pack, data, candles, declared)
                current = _spot(pack, data, candles, body["initial_state"]["cash"], body["costs"], holdout)
            else:
                current = _event(home, pack, data, body["costs"]["execution"])
        except ExperimentRefused as exc:
            return _result("refused", reason=exc.code, message=exc.message)
        except (RecursionError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError("Invalid experiment data.") from exc
        named = {key: window[key] for key in _INPUT_IDENTITY}
        ran = {key: current["input"][key] for key in _INPUT_IDENTITY}
        if ran != named:
            return _result("mismatch", "input", None, named, ran)
        for key in ("costs", "initial_state"):
            if current[key] != body[key]:
                return _result("mismatch", key, None, body[key], current[key])
        # The reader tied the document's count and first and last times to its own steps, so an added,
        # removed or retimed step is reported here, at its index.
        for index, (expected, actual) in enumerate(zip_longest(body["sequence"], current["sequence"])):
            if expected is None or actual is None:
                return _result("mismatch", "count", index, expected, actual)
            for group, fields in _GROUPS.items():
                if any(expected[k] != actual[k] for k in fields):
                    return _result("mismatch", group, index, expected, actual)
        if body["ledger_sha256"] != current["ledger_sha256"]:
            return _result("mismatch", "ledger", None, body["ledger_sha256"], current["ledger_sha256"])
        return _result(
            "verified",
            count=len(current["sequence"]),
            sequence_sha256=current["sequence_sha256"],
            ledger_sha256=current["ledger_sha256"],
        )
