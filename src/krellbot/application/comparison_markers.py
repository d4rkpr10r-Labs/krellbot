"""Decision markers for a paged paper comparison: each on the bar it is recorded on, linked to its input bar.

Reporting only, built from what the comparison already read: the paper tick with its verified
supplement, the paper wallet's fills and the backtest replay. A signal, an intent, a stop change and a
refusal sit on the bar that decided them. A paper fill sits on the tick that accounted it, and a replay
fill on the bar the backtest executed it. ``input_index`` is the absolute index of the decision a marker
answers and ``rule`` the pack rule (``entry``, ``exit``, ``stop``) or the gate behind it. A stop fill also
names the bar that crossed its trigger (``crossed_index``) and the decision that set the trigger
(``stop_set_index``), each ``None`` when the evidence cannot say. Nothing is inferred: a bar with no
marker records no event, which does not prove nothing happened.
"""

from __future__ import annotations

from decimal import Decimal


def _marker(source: str, kind: str, action: str, rule: str, index: int, **fields: object) -> dict:
    return {"source": source, "kind": kind, "action": action, "rule": rule, "input_index": index, **fields}


def _readable(paper: dict | None) -> bool:
    """A paper tick read as one evaluation; a duplicate or unreadable tick has no position."""
    return paper is not None and paper["position"] is not None


def _paper_setter(rows: list[dict], index: int, trigger: str | None) -> int | None:
    """The row whose recorded raise left the trigger a paper stop fill on row ``index`` fired at.

    A tick fills stops before it decides, so its own raise comes after and the walk starts one row
    back. The latest raise found must have left exactly ``trigger``. A buy, a sale or an earlier stop
    fill ends the walk, since before it the stop belonged to another position or to its entry, and so
    does a tick that cannot be read. A raise no evidence kept, from a tick written before raises were
    recorded, left a higher stop than any recorded before it, so the match fails and none is named.
    """
    if trigger is None:
        return None
    for k in range(index - 1, -1, -1):
        paper = rows[k]["paper"]
        if paper is None:
            continue
        if not _readable(paper):
            return None
        change = paper["stop_change"]
        if change is not None:
            return k if Decimal(change["to"]) == Decimal(trigger) else None
        if paper["stops"] or paper["action"] != "none":
            return None
    return None


def _replay_setter(rows: list[dict], index: int) -> int | None:
    """The replay entry decision whose buy set the stop a replay stop fill for row ``index`` fired at.

    The comparison replays the engine's default static stop model (``MODEL_DIFFERENCES`` ``stop_raise``):
    the stop its entry set is kept until it fills or the position exits. A sale, an earlier stop or an
    unfunded entry between them means no open position, so there is no setter.
    """
    for k in range(index - 1, -1, -1):
        replay = rows[k]["replay"]
        if replay is None:
            continue
        fill = replay["fill"]
        if fill is not None and fill["kind"] == "entry":
            return k
        if fill is not None or replay["stop"] is not None or replay["action"] == "entry_not_funded":
            return None
    return None


def _refused(index: int, refusals: list[dict], source: str) -> list[dict]:
    return [
        _marker(source, "refusal", item["action"], item["rule"], index, text=item["text"])
        for item in refusals
        if item["source"] == source
    ]


def _paper(rows: list[dict], at: dict[int, int], index: int, refusals: list[dict]) -> list[dict]:
    """The readable paper tick's events on row ``index``, in the order the tick made them."""
    paper = rows[index]["paper"]
    if not _readable(paper):
        return []
    out = [
        _marker(
            "paper",
            "fill",
            "stop",
            "stop",
            index,
            price=stop["price"],
            qty=stop["qty"],
            trigger=stop["trigger"],
            trigger_bar_ts=stop["trigger_bar_ts"],
            crossed_index=at.get(stop["trigger_bar_ts"]),
            stop_set_index=_paper_setter(rows, index, stop["trigger"]),
        )
        for stop in paper["stops"]
    ]
    if paper["signal"] in ("entry", "exit"):
        out.append(_marker("paper", "signal", paper["signal"], paper["signal"], index))
    out += _refused(index, refusals, "paper")
    fill = paper["fill"]
    if fill is not None:
        # A sale made because the stop could not be placed answers the stop rule, not the exit rule.
        rule = "stop" if paper["action"] == "sold_stop_unplaced" else fill["kind"]
        # Only a tick that recorded the market order it sent shows the order apart from its fill.
        if paper["modeled_px"] is not None:
            out.append(_marker("paper", "intent", fill["kind"], rule, index))
        out.append(_marker("paper", "fill", fill["kind"], rule, index, price=fill["price"], qty=fill["qty"]))
    change = paper["stop_change"]
    if change is not None:
        out.append(
            _marker("paper", "stop_change", "raise", "stop", index, **{"from": change["from"], "to": change["to"]})
        )
    return out


def _replay(rows: list[dict], index: int, refusals: list[dict]) -> list[dict]:
    """The backtest's own events on row ``index``: a stop of this bar, then the decision at its close."""
    replay = rows[index]["replay"]
    if replay is None:
        return []
    out = []
    if replay["stop"] is not None:
        out.append(
            _marker(
                "replay",
                "fill",
                "stop",
                "stop",
                index,
                price=replay["stop"]["price"],
                qty=replay["stop"]["qty"],
                crossed_index=index,
                stop_set_index=_replay_setter(rows, index),
            )
        )
    if replay["signal"] in ("entry", "exit"):
        out.append(_marker("replay", "signal", replay["signal"], replay["signal"], index))
    fill = replay["fill"]
    if fill is not None or replay["action"] == "entry_not_funded":
        side = "entry" if fill is None or fill["kind"] == "entry" else "exit"
        out.append(_marker("replay", "intent", side, side, index))
    return out + _refused(index, refusals, "replay")


def attach_markers(rows: list[dict], refusals: list[list[dict]], start: int, stop: int) -> None:
    """Give each listed row, ``rows[start:stop]``, the markers placed on its bar.

    ``refusals[i]`` lists what each side recorded as held on row ``i``, as ``source``, ``action`` (the
    journaled code), ``rule`` and ``text``: the comparison owns its gates.
    """
    at = {row["bar_ts"]: index for index, row in enumerate(rows)}
    executed: dict[int, list[dict]] = {index: [] for index in range(start, stop)}
    # A replay fill executes on a later bar than its decision, which can be on an earlier page.
    for index, row in enumerate(rows):
        fill = row["replay"]["fill"] if row["replay"] is not None else None
        target = at.get(fill["bar_ts"]) if fill is not None else None
        if target not in executed:
            continue
        fields: dict[str, object] = {"price": fill["price"], "qty": fill["qty"]}
        if fill["kind"] == "stop":
            # It filled before the sale queued at the decision's close could.
            fields.update(crossed_index=target, stop_set_index=_replay_setter(rows, index))
        executed[target].append(_marker("replay", "fill", fill["kind"], fill["kind"], index, **fields))
    for index in range(start, stop):
        rows[index]["markers"] = [
            *_paper(rows, at, index, refusals[index]),
            *executed[index],
            *_replay(rows, index, refusals[index]),
        ]
