"""A stored backtest beside a paged paper comparison, joined on exact bar time.

Reporting only. A paged comparison links the newest research run of the replayed pack
(``research_run``). When that run used the replayed dataset, the newest stored ``research.backtest``
job of that run id adds a third lane: what the run decided on each listed bar and the fills it
recorded there. A bar joins on its exact ``bar_ts``, never on its position in a list, and only when
the run's candle at that time is the replay's. A time the trace repeats, lacks or names with anything
but an int stays unknown, as does a bar inside the run's own declared holdout. A bar's fill list is
empty only when the run's fill archive is complete: its fills side-car names the job and holds every
leg its costs side-car counted for the run's receipt. Otherwise a bar with no recorded leg is unknown,
never "no fill". The lane names the run's pack, data, engine, first evaluated and first traded bar,
starting cash, fee and slippage beside the replay's, so a difference is shown, never compared in
silence: when all of them match, both step the same candles from the same state. The run's last bar
is given too. Its first and last bar count only when its coverage record and its trace agree. A
later end changes no earlier bar, and a listed bar after an earlier end has no bar of the run. A
lane that cannot be read says why and leaves the comparison as it is. Nothing is written.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

from krellbot.application.strategy import _read_regular_file

LANE_SHOWN = "shown"
LANE_UNAVAILABLE = "unavailable"

# Why the lane is unavailable.
REASON_RUNS_NOT_READ = "runs_not_read"
REASON_NO_RESEARCH_RUN = "no_research_run"
REASON_OTHER_DATASET = "other_dataset"
REASON_NO_STORED_TRACE = "no_stored_trace"
REASON_UNVERIFIED = "unverified"
REASON_UNREADABLE = "unreadable"

# Side-cars are read whole but bounded; a larger file reads as damaged. The fills cap is the one
# the agent's stored-job reader keeps (``agent.tools_read.MAX_STORED_JOB_BYTES``).
FILLS_MAX_BYTES = 32 * 1024 * 1024
COSTS_MAX_BYTES = 64 * 1024

_FIELDS = ("open", "high", "low", "close", "volume")
_REASONS = ("warmup", "entry", "exit", "flat")
# Plain decimal text, as ``research.fills_to_json`` and the costs block write amounts, bounded in length.
_AMOUNT = re.compile(r"[0-9]{1,32}(?:\.[0-9]{1,64})?")
# A bar time as the fills side-car keys it: the int's own digits, so no two keys name one bar.
_STAMP = re.compile(r"0|[1-9][0-9]{0,17}")

# ``JobManager.stored_backtest``: a run id to its stored backtest job's evidence, or ``None``.
HistoryReader = Callable[[str], dict | None]


def _unique(pairs: list[tuple[str, object]]) -> dict:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("repeated key")
    return dict(pairs)


def read_side_car(path: Path | None, max_bytes: int) -> object | None:
    """A JSON side-car of at most ``max_bytes`` with no repeated key; ``None`` when missing, damaged or larger."""
    if path is None:
        return None
    try:
        data = _read_regular_file(path, max_bytes)
        return None if data is None else json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return None


def _amount(value: object) -> str | None:
    return value if isinstance(value, str) and _AMOUNT.fullmatch(value) and Decimal(value) > 0 else None


def _legs(raw: object) -> list[dict] | None:
    """One bar's legs as the side-car records them, or ``None`` when any is malformed.

    A bar has one or two legs: the order filled at its open, and a stop (with the rebuilt buy of
    an entry-candle stop). The amounts stay the side-car's exact text.
    """
    if not isinstance(raw, list) or not 1 <= len(raw) <= 2:
        return None
    out = []
    for leg in raw:
        if not isinstance(leg, dict):
            return None
        side, stop = leg.get("side"), leg.get("is_stop")
        price, qty = _amount(leg.get("price")), _amount(leg.get("qty"))
        if side not in ("buy", "sell") or type(stop) is not bool or (stop and side != "sell") or not price or not qty:
            return None
        out.append({"side": side, "price": price, "qty": qty, "is_stop": stop})
    return out


def _fills(payload: object, stamps: frozenset[int]) -> tuple[dict[int, list[dict]], int] | None:
    """The fills side-car's legs on ``stamps`` and its whole leg count; ``None`` when it is damaged."""
    raw = payload.get("fills") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return None
    out: dict[int, list[dict]] = {}
    count = 0
    for key, value in raw.items():
        legs = _legs(value)
        if legs is None or not _STAMP.fullmatch(key):
            return None
        count += len(legs)
        if int(key) in stamps:
            out[int(key)] = legs
    return out, count


def _costs(payload: object, receipt: object) -> tuple[str | None, int | None]:
    """The run's starting cash and leg count from the costs side-car of its receipt; unknown otherwise."""
    if (
        not isinstance(payload, dict)
        or not isinstance(receipt, str)
        or payload.get("receipt_canonical_sha256") != receipt
    ):
        return None, None
    count = payload.get("fill_count")
    return _amount(payload.get("starting_cash")), count if type(count) is int and count >= 0 else None


def _decision(row: dict, stamp: int) -> dict | None:
    """The traced bar at ``stamp``: its decision and candle, or ``None`` when the row is malformed."""
    candle, target = row.get("input"), row.get("target")
    if not isinstance(candle, dict) or not isinstance(target, dict):
        return None
    reason, at = target.get("reason"), candle.get("ts_ms")
    values = [candle.get(key) for key in _FIELDS]
    if type(at) is not int or at != stamp or reason not in _REASONS:
        return None
    if not all(type(value) in (int, float) for value in values):
        return None
    return {"signal": reason, "candle": values}


def _trace(trace: object, stamps: frozenset[int]) -> tuple[dict[int, dict | None], int | None, int | None]:
    """The trace's rows at ``stamps`` (``None`` for one repeated or malformed), and its first and last bar time."""
    found: dict[int, dict | None] = {}
    first = last = None
    for row in trace if isinstance(trace, list) else ():
        stamp = row.get("bar_ts") if isinstance(row, dict) else None
        if type(stamp) is not int:
            continue
        first = stamp if first is None else min(first, stamp)
        last = stamp if last is None else max(last, stamp)
        if stamp in stamps:
            # Two rows at one time are two bars, and neither is the one compared.
            found[stamp] = None if stamp in found else _decision(row, stamp)
    return found, first, last


def _same_candle(replay: object, traced: list) -> bool:
    """Whether the traced candle is the replay's: each traced number is the replay's exact value as a float."""
    texts = [replay.get(key) for key in _FIELDS] if isinstance(replay, dict) else []
    return bool(texts) and all(
        isinstance(text, str) and float(Decimal(text)) == value for text, value in zip(texts, traced)
    )


def _settings(inputs: dict, cash: str | None, first: int | None, replay: dict) -> list[dict]:
    """The run's settings beside the replay's; ``same`` is ``None`` when either side is unknown.

    The replay evaluates up to ``REPLAY_HISTORY_BARS`` bars before its first traded bar and steps none
    of them. A research run evaluates and steps every bar from its first: a warmup bar queues
    nothing, and a run that starts earlier can trade before the replay's first traded bar. Both must
    match: the first evaluated bar decides the signals, the first traded bar the state each bar
    starts from.
    """
    history = replay.get("history_from_ms")
    pairs = [
        ("pack", inputs.get("pack_sha256"), replay.get("pack_sha256")),
        ("data", inputs.get("data_manifest_sha256"), replay.get("data_manifest_sha256")),
        ("engine_version", inputs.get("engine_version"), replay.get("engine_version")),
        ("first_evaluated_ms", first, replay.get("trade_from_ms") if history is None else history),
        ("first_traded_ms", first, replay.get("trade_from_ms")),
        ("starting_cash", cash, replay.get("starting_cash")),
        ("fee_bps", inputs.get("fee_bps"), replay.get("fee_bps")),
        ("slippage_bps", inputs.get("slippage_bps"), replay.get("slippage_bps")),
        ("slippage_mult", inputs.get("slippage_mult"), replay.get("slippage_mult")),
    ]
    out = []
    for name, backtest, other in pairs:
        if backtest is None or other is None:
            same = None
        else:
            # Cash is compared exactly, never through a float: the replay writes it in fixed point.
            same = Decimal(backtest) == Decimal(other) if name == "starting_cash" else backtest == other
        out.append({"name": name, "backtest": backtest, "replay": other, "same": same})
    return out


def _shown(body: dict, listed: dict[int, dict], stored: dict) -> str | None:
    """Fill the lane from a verified stored run; the reason it is unavailable, else ``None``."""
    inputs, replay, lane = stored["inputs"], body["replay"], body["comparison"]["backtest"]
    market = (inputs.get("venue"), inputs.get("pair"), inputs.get("tf"))
    if market != (body["venue"], body["pair"], body["timeframe"]) or any(
        inputs.get(key) != replay[key] for key in ("pack_sha256", "data_manifest_sha256")
    ):
        return REASON_UNVERIFIED
    stamps = frozenset(listed)
    found, first, last = _trace(stored["trace"], stamps)
    covered = stored.get("coverage") if isinstance(stored.get("coverage"), dict) else {}
    if (first, last) != (covered.get("first_bar_ms"), covered.get("last_bar_ms")):
        # Where the run starts and ends is known only when its coverage record and its trace agree.
        first = last = None
    cash, counted = _costs(stored["costs"], stored["receipt_canonical_sha256"])
    fills = _fills(stored["fills"], stamps)
    complete = fills is not None and counted is not None and fills[1] == counted
    held = (inputs.get("holdout_from_ms"), inputs.get("holdout_to_ms"))
    for stamp, row in listed.items():
        bar = found.get(stamp)
        if bar is None or not _same_candle(row["input"], bar["candle"]):
            continue
        if all(type(bound) is int for bound in held) and held[0] <= stamp <= held[1]:
            # In this lane the run's own declared holdout is never shown, whatever the lock store says.
            continue
        legs = fills[0].get(stamp) if fills is not None else None
        row["backtest"] = {"signal": bar["signal"], "fills": legs if legs is not None else ([] if complete else None)}
    lane.update(
        status=LANE_SHOWN,
        fills_complete=complete,
        settings=_settings(inputs, cash, first, replay),
        # The run queues nothing on its last bar and closes nothing there, so its end only decides
        # which listed bars it has.
        last_bar_ms=last,
    )
    return None


def attach_history(body: dict, listed: dict[int, dict], read_history: HistoryReader | None) -> None:
    """Give a paged comparison its stored backtest lane (``comparison.backtest``) and each listed row its bar.

    ``listed`` maps each listed row's ``bar_ts`` to the row, whose ``input`` already holds the replay
    candle. Every listed row gets ``backtest``: ``{"signal", "fills"}``, or ``None`` when unknown.
    ``read_history(run_id)`` is ``JobManager.stored_backtest``. Only the listed bars are kept from
    what it returns. Whatever it raises leaves the lane unavailable and every other field as it was.
    """
    lane: dict = {
        "status": LANE_UNAVAILABLE,
        "reason": None,
        "fills_complete": False,
        "settings": [],
        "last_bar_ms": None,
    }
    body["comparison"]["backtest"] = lane
    for row in listed.values():
        row["backtest"] = None
    link = body.get("research_run")
    if read_history is None:
        lane["reason"] = REASON_RUNS_NOT_READ
    elif link is None:
        lane["reason"] = REASON_NO_RESEARCH_RUN
    elif link.get("same_dataset") is not True:
        lane["reason"] = REASON_OTHER_DATASET
    else:
        try:
            stored = read_history(link["run_id"])
            if stored is None:
                lane["reason"] = REASON_NO_STORED_TRACE
            elif stored.get("verified") is not True:
                lane["reason"] = REASON_UNVERIFIED
            else:
                lane["reason"] = _shown(body, listed, stored)
        except Exception:  # noqa: BLE001 — a lane that cannot be read leaves the comparison as it is
            lane.update(
                status=LANE_UNAVAILABLE, reason=REASON_UNREADABLE, fills_complete=False, settings=[], last_bar_ms=None
            )
            for row in listed.values():
                row["backtest"] = None
