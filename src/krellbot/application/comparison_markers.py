"""Time-aligned simulated events, each linked to its input row, without guessing missing fills."""

from __future__ import annotations

from krellbot.application.comparison_refusals import PROTECTIONS
from krellbot.application.paper import _wallet_decimal


def attach_markers(
    rows: list[dict],
    visible: dict[int, dict],
    ticks: dict[int, list[dict]],
    *,
    paper_blockers: dict[int, str] | None = None,
) -> None:
    for row in visible.values():
        row["markers"] = []

    def emit(source: str, kind: str, action: str, index: int, stamp: int, **fields) -> None:
        if stamp in visible:
            visible[stamp]["markers"].append(
                {"source": source, "kind": kind, "action": action, "input_index": index, "at_ms": stamp, **fields}
            )

    for index, row in enumerate(rows):
        stamp = row["bar_ts"]
        replay, paper = row["replay"], row["paper"]
        if replay:
            fill = replay["fill"]
            if fill:
                # The fill may be in view although its input was on a previous page.
                emit("replay", "fill", fill["kind"], index, fill["bar_ts"], price=fill["price"], qty=fill["qty"])
        if stamp not in visible:
            continue
        if replay:
            if replay["signal"] in ("entry", "exit"):
                emit("replay", "signal", replay["signal"], index, stamp)
            if replay["fill"] or replay["action"] == "entry_not_funded":
                emit("replay", "intent", replay["signal"], index, stamp)
            if replay["stop"]:
                emit("replay", "fill", "stop", index, stamp, **replay["stop"])
            if replay["action"] == "entry_not_funded":
                emit("replay", "refusal", "entry_not_funded", index, stamp)
            if replay["held_by"] == "stop_bar" or replay["held_by"] in PROTECTIONS:
                emit("replay", "refusal", replay["held_by"], index, stamp)
        if not paper or len(ticks[stamp]) != 1:
            continue
        if paper["signal"] in ("entry", "exit"):
            emit("paper", "signal", paper["signal"], index, stamp)
        if paper["modeled_px"] is not None and paper["fill"]:
            emit("paper", "intent", paper["fill"]["kind"], index, stamp)
        if paper["fill"]:
            fill = paper["fill"]
            emit("paper", "fill", fill["kind"], index, stamp, price=fill["price"], qty=fill["qty"])
        for stop in paper["stops"]:
            # This tick accounted the stop. The triggering candle can be different.
            emit("paper", "fill", "stop", index, stamp, **stop)
        change = paper.get("stop_change")
        if isinstance(change, dict):
            prior, after = (_wallet_decimal(change.get(key)) for key in ("from", "to"))
            if prior is not None and after is not None and 0 < prior < after:
                emit("paper", "stop_change", "raise", index, stamp, **{"from": str(prior), "to": str(after)})
        gate = row["gate"]
        if paper_blockers is not None:
            if index in paper_blockers:
                emit("paper", "refusal", paper_blockers[index], index, stamp)
        elif gate and row["side"] == "paper":
            emit("paper", "refusal", gate["journaled"] or gate["code"], index, stamp)
