"""Window a stored research trace and its separate fill file by actual candle timestamps."""

import hashlib
import json
import math
import re

_FIELDS = ("open", "high", "low", "close", "volume")
_DECIMAL = re.compile(r"[0-9]{1,96}(?:\.[0-9]{1,96})?(?:[eE][+-]?[0-9]{1,3})?")


def _finite(value) -> bool:
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def _fills(raw) -> list[dict] | None:
    if not isinstance(raw, list) or len(raw) > 2:
        return None
    result = []
    for leg in raw:
        if (
            not isinstance(leg, dict)
            or leg.get("side") not in ("buy", "sell")
            or type(leg.get("is_stop")) is not bool
            or (leg["is_stop"] and leg["side"] != "sell")
            or not all(isinstance(leg.get(key), str) and _DECIMAL.fullmatch(leg[key]) for key in ("price", "qty"))
            or not all(0 < float(leg[key]) < math.inf for key in ("price", "qty"))
        ):
            return None
        result.append({k: leg[k] for k in ("price", "qty", "side", "is_stop")})
    return result


def fill_inventory_digest(job_id: str, fills: dict) -> bytes:
    """Witness the complete sparse map without changing the pinned job or fill payload."""
    encoded = json.dumps([job_id, fills], sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest().encode("ascii")


def recorded_bars(trace, fills, stamps: frozenset[int], *, complete: bool = False) -> dict[int, dict]:
    if not isinstance(trace, list):
        return {}
    output: dict[int, dict] = {}
    seen: set[int] = set()
    for bar in trace:
        ts = bar.get("bar_ts") if isinstance(bar, dict) else None
        if type(ts) is not int or ts not in stamps:
            continue
        if ts in seen:
            output.pop(ts, None)
            continue
        seen.add(ts)
        data, target = bar.get("input"), bar.get("target")
        if (
            not isinstance(data, dict)
            or data.get("ts_ms") != ts
            or not isinstance(target, dict)
            or target.get("reason") not in ("warmup", "entry", "exit", "flat")
            or any(not _finite(data.get(k)) for k in _FIELDS)
        ):
            continue
        legs = _fills(fills.get(str(ts), [])) if isinstance(fills, dict) else None
        # A surviving leg is direct evidence. Absence needs the complete inventory.
        if not complete and legs == []:
            legs = None
        output[ts] = {
            "bar_ts": ts,
            "signal": target["reason"],
            "input": {k: data[k] for k in _FIELDS},
            "fills": legs,
        }
    return output


def attach_history(rows: dict[int, dict], link: dict | None, read_history) -> None:
    records = {}
    if link and link["same_dataset"] and read_history and rows:
        records = read_history(link["run_id"], frozenset(rows))
    for stamp, row in rows.items():
        candidate = records.get(stamp)
        row["backtest"] = None
        if candidate and row["input"] and all(float(row["input"][k]) == candidate["input"][k] for k in _FIELDS):
            row["backtest"] = {k: candidate[k] for k in ("bar_ts", "signal", "fills")}
