"""Inspect a hypothetical long bracket against untrusted, finer OHLCV bars."""

import hashlib
import re
from decimal import Decimal, localcontext

from krellbot.application.paper_replay_compare import ReplayInputs
from krellbot.application.spot_variants import _digest, variant_settings
from krellbot.data.candles import TF_MS
from krellbot.pack.model import Candle
from krellbot.venues.paper import SLIPPAGE_BPS

NUMBER = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,18})?")
# Engine stops keep up to 28 significant digits, so a sub-dollar stop can carry more decimals than a candle.
LEVEL = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,40})?")


def _children(parent: Candle, period: int, csv: str) -> list[Candle]:
    lines = csv.splitlines()
    n = len(lines) - 1
    if not 2 <= n <= 1440 or lines[0] != "ts_ms,open,high,low,close,volume" or period % (60000 * n):
        return []
    rows = []
    for i, line in enumerate(lines[1:]):
        ts = parent.ts_ms + period // n * i
        stamp, *cells = line.split(",")
        if stamp != str(ts) or len(cells) != 5 or not all(NUMBER.fullmatch(cell) for cell in cells):
            return []
        row = Candle(ts, *(Decimal(cell) for cell in cells))
        if not (0 < row.low <= row.open <= row.high and row.low <= row.close <= row.high):
            return []
        rows.append(row)
    with localcontext() as context:
        context.prec = 36  # Exact addition for at most 1,440 thirty-digit inputs.
        if (
            rows[0].open != parent.open
            or rows[-1].close != parent.close
            or max(r.high for r in rows) != parent.high
            or min(r.low for r in rows) != parent.low
            or sum(r.volume for r in rows) != parent.volume
        ):
            return []
    return rows


def first_touch(rows: list[Candle], stop: Decimal, take_profit: Decimal) -> tuple[str, int | None]:
    """The opening print is known. The order of a candle's high and low is not."""
    for row in rows:
        if row.open <= stop:
            return "stop", row.ts_ms
        if row.open >= take_profit:
            return "take_profit", row.ts_ms
        if row.low <= stop and row.high >= take_profit:
            return "unknown", row.ts_ms
        if row.low <= stop:
            return "stop", row.ts_ms
        if row.high >= take_profit:
            return "take_profit", row.ts_ms
    return "none", None


def inspect_bar(
    replay: ReplayInputs, *, stop_model: str, scenario_sha256: str, index: int, stop: str, take_profit: str, csv: str
) -> dict:
    settings = variant_settings(replay, stop_model, "next_open", replay.fee_bps, SLIPPAGE_BPS)
    if _digest(settings) != scenario_sha256 or not 0 <= index < len(replay.candles) - replay.start:
        return {
            "schema_version": "1",
            "status": "unavailable",
            "unavailable": {"code": "stale_scenario", "message": "Check the bar index and run the stop replay again."},
        }
    parent = replay.candles[replay.start + index]
    period = TF_MS[replay.pack["timeframe"]]
    rows = _children(parent, period, csv)
    if not rows:
        return {
            "schema_version": "1",
            "status": "unavailable",
            "unavailable": {
                "code": "invalid_detail",
                "message": (
                    f"Check the candles. Include every interval from {parent.ts_ms} ms, 2 to 1,440 candles in all, "
                    "and match the full bar’s OHLCV. Write each price and volume as a plain number with up to 12 "
                    "digits before the decimal point and 18 after."
                ),
            },
        }
    first, ts = first_touch(rows, Decimal(stop), Decimal(take_profit))
    receipt = {
        "schema_version": "1",
        "status": "inspected",
        "scenario_sha256": scenario_sha256,
        "index": index,
        "bar_ts_ms": parent.ts_ms,
        "interval_ms": period // len(rows),
        "source": "unverified_csv",
        "csv_sha256": hashlib.sha256(csv.encode()).hexdigest(),
        "stop": stop,
        "take_profit": take_profit,
        "first": first,
        "child_ts_ms": ts,
        "size": "unknown",
    }
    return {**receipt, "inspection_sha256": _digest(receipt)}
