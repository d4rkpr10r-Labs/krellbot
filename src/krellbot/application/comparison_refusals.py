"""The blocked entries and exits of a paged paper comparison, across its whole interval (V-10). Read-only.

Built from the holds the comparison already found for its decision markers, one list per bar, never from a second
reading of the journal: a paper tick's journaled gate on the entry or exit it was due to send and did not, and the
replay's own holds (no entry on its stop's bar, an entry it could not fund). A missing fill with no journaled gate
is not a hold. Each item names its source, the signal it held, its code, the gate or rule behind it, the rule the
code stands for, and the absolute index, time and class of its input bar. A code this build does not know reads
``unknown``. Two holds on one bar are two items.

The answer stays bounded at any interval: counts by source, signal and code (unknown codes count together), and at
most ``REFUSALS_LISTED`` items of the filtered list from its ``start``.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass

from krellbot.journal import Skipped

VERSION = "1"
REFUSALS_LISTED = 20
SOURCES = ("paper", "replay")
SIGNALS = ("entry", "exit")
UNKNOWN = "unknown"
_CODE = re.compile(r"[a-z0-9_]{1,64}")
_NUMBER = re.compile(r"[0-9]{1,10}")
_MONTH = re.compile(r"([0-9]{4}-[0-9]{2})\.jsonl")


@dataclass(frozen=True)
class RefusalQuery:
    """Which held decisions to list: ``None`` keeps every source, signal or code. ``start`` counts the filtered list."""

    source: str | None = None
    signal: str | None = None
    code: str | None = None
    start: int = 0

    def __post_init__(self) -> None:
        if self.source is not None and self.source not in SOURCES:
            raise ValueError("Invalid refusal source")
        if self.signal is not None and self.signal not in SIGNALS:
            raise ValueError("Invalid refusal signal")
        if self.code is not None and (type(self.code) is not str or not _CODE.fullmatch(self.code)):
            raise ValueError("Invalid refusal code")
        if type(self.start) is not int or self.start < 0:
            raise ValueError("Invalid refusal start")


def refusal_query(sources: list[str], signals: list[str], codes: list[str], starts: list[str]) -> RefusalQuery | None:
    """Validate the list's query fields without opening any paper evidence; ``None`` when none is given."""
    fields = (sources, signals, codes, starts)
    if not any(fields):
        return None
    if any(len(values) > 1 for values in fields):
        raise ValueError("Repeated refusal parameter")
    if starts and not _NUMBER.fullmatch(starts[0]):
        raise ValueError("Invalid refusal start")
    return RefusalQuery(
        sources[0] if sources else None,
        signals[0] if signals else None,
        codes[0] if codes else None,
        int(starts[0]) if starts else 0,
    )


def unreadable_since(skipped: Skipped, armed_at_ts: int) -> dict[str, int]:
    """Journal lines and files the read skipped that could hold ticks of a run armed at ``armed_at_ts``.

    The journal files a record by its own time's UTC month, and the comparison reads only ticks made at or after
    the arm, so a month file before the arm's cannot hold one. A file named otherwise counts.
    """
    try:
        since = datetime.datetime.fromtimestamp(max(0, armed_at_ts), tz=datetime.timezone.utc).strftime("%Y-%m")
    except (OverflowError, OSError, ValueError):
        since = ""  # an arm time no month can name: every skipped line and file counts

    def counts(name: str) -> bool:
        month = _MONTH.fullmatch(name)
        return month is None or month.group(1) >= since

    return {
        "lines": sum(count for name, count in skipped.lines.items() if counts(name)),
        "files": sum(1 for name in skipped.files if counts(name)),
    }


def list_refusals(rows: list[dict], holds: list[list[dict]], query: RefusalQuery, journal: dict[str, int]) -> dict:
    """The held decisions on ``rows`` (``holds[i]`` for row ``i``) that ``query`` selects, one page of them.

    One pass that keeps only the counts and the listed items, so the work grows with the interval and the answer
    does not.
    """
    facets: dict[str, dict[str, int]] = {"source": dict.fromkeys(SOURCES, 0), "signal": dict.fromkeys(SIGNALS, 0)}
    codes: dict[str, int] = {}
    total = bars = matching = 0
    items: list[dict] = []
    for index, held in enumerate(holds):
        bars += 1 if held else 0
        for hold in held:
            code = hold["action"]  # ``unknown`` for a code its field cannot record in this build
            total += 1
            facets["source"][hold["source"]] += 1
            facets["signal"][hold["signal"]] += 1
            codes[code] = codes.get(code, 0) + 1
            if query.source not in (None, hold["source"]) or query.signal not in (None, hold["signal"]):
                continue
            if query.code not in (None, code):
                continue
            if query.start <= matching < query.start + REFUSALS_LISTED:
                row = rows[index]
                items.append(
                    {
                        "index": index,
                        "bar_ts": row["bar_ts"],
                        "class": row["class"],
                        "source": hold["source"],
                        "signal": hold["signal"],
                        "code": code,
                        "rule": hold["rule"],
                        "text": hold["text"],
                    }
                )
            matching += 1
    facets["code"] = dict(sorted(codes.items()))
    start = min(matching, query.start)
    return {
        "version": VERSION,
        "total": total,
        "bars": bars,
        "facets": facets,
        "filter": {"source": query.source, "signal": query.signal, "code": query.code},
        "matching": matching,
        "page": {
            "start": start,
            "limit": REFUSALS_LISTED,
            "previous": max(0, start - REFUSALS_LISTED) if start else None,
            "next": start + REFUSALS_LISTED if start + REFUSALS_LISTED < matching else None,
        },
        "items": items,
        "journal": journal,
    }
