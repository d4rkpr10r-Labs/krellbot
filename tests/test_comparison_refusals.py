"""Blocked entries and exits across a paged paper comparison, each with its input bar and the rule its code stands for.

The list is built from the holds the decision markers show, never from a second reading of the journal. Every
candle is synthetic fixture data and every fill a local simulation: none of it is live results or market
performance.
"""

import ast
import datetime
import inspect
import json
from decimal import Decimal
from pathlib import Path

import pytest

import krellbot.run as kb_run
from krellbot import config as kb_config
from krellbot.application import paper_replay_compare as compare
from krellbot.application.comparison_refusals import REFUSALS_LISTED, RefusalQuery
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import (
    CODE_TEXT,
    GATE_TEXT,
    UNKNOWN_CODE_TEXT,
    ComparisonPage,
    project_replay_compare,
)
from krellbot.application.strategy_review import review
from krellbot.data import instruments
from krellbot.domain import protections
from krellbot.run import daily_loss
from krellbot.storage import live_marker  # noqa: F401 (its store errors are journaled codes too)
from krellbot.storage.database import StoreError
from krellbot.venues.base import VENUE_REFUSAL_CODES
from tests.test_ns06_api import _build_app
from tests.test_paper_run_fills_route import _seed_rules
from tests.test_paper_vs_replay_attribution import (
    HOUR_MS,
    J10_BARS,
    J10_ROWS,
    SUI_PACK,
    SUI_ROWS,
    SUI_T0,
    _arm_eth,
    _eth_engine_run,
    _flat_until_entry,
    _get,
    _journal,
    _long_until_exit,
    _session,
    _store_dataset,
    _tick,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

URL = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD"


def _read(home: Path, query: RefusalQuery | None = None, *, start: int = 0, limit: int = 24, **market: str) -> dict:
    market = {"venue": "coinbase", "pair": "ETH-USD", **market}
    body = project_replay_compare(home, page=ComparisonPage(start, limit), refusal_query=query, **market)
    assert body is not None and body["status"] == "compared", body and body["unavailable"]
    return body


def _held(body: dict) -> list[dict]:
    return body["comparison"]["refusals"]["items"]


# ---- every code has a rule ----------------------------------------------------------------------------------------

# The tick's locals that carry a hold code into ``intent_refused``; their own assignments are read instead.
_CARRIERS = {"loss_refusal", "plan_refused", "cleared", "metadata_refusal"}


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _enclosing(node: ast.AST, parents: dict, kind: type) -> list[ast.AST]:
    out = []
    while node in parents:
        node = parents[node]
        if isinstance(node, kind):
            out.append(node)
    return out


def _string_returns(tree: ast.AST, function: str) -> set[str]:
    (body,) = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == function]
    codes = set()
    for node in ast.walk(body):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Name):
            codes.add(getattr(kb_run, node.value.id))
        elif isinstance(node, ast.Return):
            assert isinstance(node.value, ast.Tuple), ast.unparse(node)
    return codes


def _store_codes() -> set[str]:
    pending, codes = [StoreError], set()
    while pending:
        error = pending.pop()
        codes.add(error.code)
        pending.extend(error.__subclasses__())
    return codes


def _codes_of(value: ast.expr, tree: ast.AST, parents: dict) -> set[str]:
    """The codes one value the tick journals as a hold can take, from the closed set its expression names."""
    if isinstance(value, ast.Constant):
        assert value.value is None or isinstance(value.value, str), ast.unparse(value)
        return set() if value.value is None else {value.value}
    if isinstance(value, ast.Name):
        return set() if value.id in _CARRIERS else {getattr(kb_run, value.id)}
    if isinstance(value, ast.BoolOp):
        return set().union(*(_codes_of(part, tree, parents) for part in value.values))
    if isinstance(value, ast.IfExp):
        return _codes_of(value.body, tree, parents) | _codes_of(value.orelse, tree, parents)
    if ast.unparse(value) == "protections['reason']":
        # A lock names its rule, or why its result is unverified; an unusable check names why.
        return set(protections._RULES) | {protections.UNAVAILABLE, protections.UNVERIFIED, protections.UNREADABLE}
    if isinstance(value, ast.Attribute) and value.attr == "code":
        owner = ast.unparse(value.value)
        if owner == "held_by_restore":
            # A restored home holds live arms only, and the comparison never reads a live tick.
            assert any("armed.mode == 'live'" in ast.unparse(node.test) for node in _enclosing(value, parents, ast.If))
            return set()
        if owner == "exc":
            (handler, *_outer) = _enclosing(value, parents, ast.ExceptHandler)
            closed = {"StoreError": _store_codes(), "InstrumentMetadataError": set(instruments.REFUSAL_CODES)}
            return closed[ast.unparse(handler.type)]
        return {getattr(kb_run, owner).code}
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        if value.func.id == "_venue_refused":
            return set(VENUE_REFUSAL_CODES)
        if value.func.id == "_daily_loss_refusal":
            return {daily_loss.CODE_DAILY_LOSS_LIMIT, daily_loss.CODE_LOSS_LIMIT_UNAVAILABLE}
        if value.func.id == "_cancel_own_stops":
            return _string_returns(tree, "_cancel_own_stops")
    raise AssertionError(f"run.tick line {value.lineno} journals a hold code no rule names yet: {ast.unparse(value)}")


def _tick_hold_codes() -> set[str]:
    """Every code ``run.tick`` can journal as ``intent_refused``, ``metadata_refusal`` or ``entry_skipped``."""
    tree = ast.parse(Path(inspect.getfile(kb_run)).read_text(encoding="utf-8"))
    parents = _parents(tree)
    values: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                journaled = isinstance(target, ast.Subscript) and ast.unparse(target.value) == "pack_intent_refused"
                if journaled or (isinstance(target, ast.Name) and target.id in _CARRIERS):
                    values.append(node.value)
        elif isinstance(node, ast.Call) and ast.unparse(node.func) == "pack_intent_refused.setdefault":
            values.append(node.args[1])
        elif isinstance(node, ast.Call) and ast.unparse(node.func) == "_entry_skipped":
            values.append(node.args[0])
    assert len(values) > 30, "the scan no longer finds the tick's holds"
    return set().union(*(_codes_of(value, tree, parents) for value in values))


def _comparison_hold_codes() -> set[str]:
    """The journal keys the comparison's one-code gates read, and the replay's own holds."""
    tree = ast.parse(Path(inspect.getfile(compare)).read_text(encoding="utf-8"))
    codes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ("_entry_gate", "_exit_gate"):
            for ret in ast.walk(node):
                if isinstance(ret, ast.Return) and isinstance(ret.value, ast.Tuple):
                    code = ret.value.elts[1]
                    if isinstance(code, ast.Constant):
                        codes.add(code.value)
        elif (
            isinstance(node, ast.Call) and ast.unparse(node.func) == "_hold" and isinstance(node.args[2], ast.Constant)
        ):
            codes.add(node.args[2].value)
    return codes


def test_every_code_a_paper_tick_or_the_replay_records_as_a_hold_has_one_plain_rule() -> None:
    comparison = _comparison_hold_codes()
    assert {"kill_switch", "exits_pending", "stop_bar", "entry_not_funded"} <= comparison
    required = _tick_hold_codes() | comparison
    assert {"store_busy", "metadata_stale", "insufficient_cash", "cooldown", "same_bar_stop"} <= required
    # A code shipped without a rule fails here; so does a rule for a code nothing journals (a typo).
    assert sorted(required - set(CODE_TEXT)) == []
    assert sorted(set(CODE_TEXT) - required) == []
    for code, text in CODE_TEXT.items():
        assert text.endswith(".") and text != UNKNOWN_CODE_TEXT, code
        assert "_" not in text, code
    # The daily loss limit keeps the words its marker already reads.
    assert CODE_TEXT["daily_loss_limit"] == GATE_TEXT["daily_loss"] == "The daily loss limit held new entries."


# ---- each block, with its input bar and rule ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "code", "rule"),
    [
        ({"kill_switch": True, "entries_paused": True}, "kill_switch", "kill_switch"),
        ({"entries_paused": True}, "entries_paused", "entries_paused"),
        ({"entries_blocked": True}, "entries_blocked", "license"),
        ({"intent_refused": "daily_loss_limit"}, "daily_loss_limit", "daily_loss"),
        ({"intent_refused": "loss_limit_unavailable"}, "loss_limit_unavailable", "daily_loss"),
        ({"intent_refused": "ownership_ambiguous"}, "ownership_ambiguous", "ownership_ambiguous"),
        ({"intent_refused": "store_full"}, "store_full", "intent_refused"),
        ({"intent_refused": "cooldown"}, "cooldown", "intent_refused"),
        ({"metadata_refusal": "metadata_stale"}, "metadata_stale", "instrument_metadata"),
        ({"entry_skipped": "minimum_not_met"}, "minimum_not_met", "entry_skipped"),
        ({"entry_skipped": "insufficient_cash"}, "insufficient_cash", "entry_skipped"),
        ({"exits_held_by": ["unlinked-sell"]}, "exits_held_by", "exits_held"),
        ({"exits_pending": ["earlier-exit"]}, "exits_pending", "exit_pending"),
        ({"intent_refused": "stop_cancel_failed"}, "stop_cancel_failed", "intent_refused"),
    ],
)
def test_a_held_decision_lists_its_input_bar_and_the_rule_its_code_stands_for(
    home: Path, fields: dict, code: str, rule: str
) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    exiting = any(key.startswith("exits_") for key in fields) or code == "stop_cancel_failed"
    _journal(home, *(_long_until_exit if exiting else _flat_until_entry)(armed, **fields))
    index = 10 if exiting else 4
    before = _tree(home)

    body = _read(home)

    assert _tree(home) == before
    (item,) = _held(body)
    assert item == {
        "index": index,
        "bar_ts": J10_BARS[index],
        "class": "signal_gated",
        "source": "paper",
        "signal": "exit" if exiting else "entry",
        "code": code,
        "rule": rule,
        "text": CODE_TEXT[code],
    }
    # The marker on that bar reads the same code, rule and words.
    (marker,) = [m for m in body["bars"][index]["markers"] if m["kind"] == "refusal"]
    assert (marker["action"], marker["rule"], marker["text"]) == (code, rule, item["text"])


def test_an_unknown_code_from_another_version_reads_as_unknown_never_as_its_gates_rule(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    newer = {"entry_skipped": "budget_exhausted"}
    _journal(
        home,
        *_flat_until_entry(armed, **newer),
        _tick(armed, 5, "entry", intent_refused="Venue said: <b>no</b>"),
    )

    body = _read(home)

    first, second = _held(body)
    assert (first["index"], first["code"], first["rule"], first["text"]) == (
        4,
        "unknown",
        "entry_skipped",
        UNKNOWN_CODE_TEXT,
    )
    assert (second["index"], second["code"], second["text"]) == (5, "unknown", UNKNOWN_CODE_TEXT)
    # Never the gate's own reasons ("not enough cash, or below the venue minimum").
    (marker,) = [m for m in body["bars"][4]["markers"] if m["kind"] == "refusal"]
    assert marker["text"] == UNKNOWN_CODE_TEXT != GATE_TEXT["entry_skipped"]
    refusals = body["comparison"]["refusals"]
    assert refusals["facets"]["code"] == {"unknown": 2}
    assert "<b>" not in json.dumps(refusals) and "budget_exhausted" not in json.dumps(refusals)
    assert [i["index"] for i in _held(_read(home, RefusalQuery(code="unknown")))] == [4, 5]


# ---- honesty ------------------------------------------------------------------------------------------------------


def _entry_coid(armed: kb_config.ArmedPack, index: int) -> str:
    return kb_run.coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue=armed.venue,
        pair=armed.pair,
        bar_ts=J10_BARS[index],
        intent="entry",
    )


@pytest.mark.parametrize(
    ("case", "index", "cls"),
    [
        ("entry sent, no paper fill", 4, "signal_without_fill"),
        ("entry not sent, no gate journaled", 4, "unknown"),
        ("exit due, nothing sold", 10, "signal_without_fill"),
    ],
)
def test_a_missing_fill_alone_is_not_a_refusal(home: Path, case: str, index: int, cls: str) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    if case == "entry sent, no paper fill":
        _journal(home, *_flat_until_entry(armed, entry_coid=_entry_coid(armed, 4)))
    elif case == "entry not sent, no gate journaled":
        _journal(home, *_flat_until_entry(armed))
    else:
        _journal(home, *_long_until_exit(armed))

    body = _read(home)

    assert body["bars"][index]["class"] == cls
    assert body["comparison"]["refusals"]["total"] == 0 and _held(body) == []


def _arm_sui(home: Path) -> kb_config.ArmedPack:
    _seed_rules(home, "kraken", "SUIUSD", "SUI", "USD", price_increment="0.0001")
    path = home / "sui.json"
    path.write_text(json.dumps(SUI_PACK), encoding="utf-8")
    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    (armed,) = kb_config.load_config(home).armed
    _store_dataset(home, SUI_ROWS, venue="kraken", pair="SUIUSD")
    return armed


def test_a_paper_hold_and_a_replay_hold_on_one_bar_stay_two_entries(home: Path) -> None:
    """On bar 3 both stops fill. The backtest takes no entry on its stop's bar; paper's new buys were paused."""
    armed = _arm_sui(home)
    bars = [SUI_T0 + i * HOUR_MS for i in range(4)]

    def tick(index: int, reason: str, **fields: object) -> dict:
        return {**_tick(armed, 0, reason, **fields), "ts": armed.armed_at_ts + index + 1, "bar_ts": bars[index]}

    coid = kb_run.coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue="kraken",
        pair="SUIUSD",
        bar_ts=bars[1],
        intent="entry",
    )
    _journal(
        home,
        tick(0, "warmup"),
        tick(1, "entry", entry_qty="100", owned_qty_after="100", entry_coid=coid),
        tick(2, "entry", owned_qty_after="100"),
        tick(3, "entry", stop_qty="100", owned_qty_after="0", entries_paused=True),
    )

    body = _read(home, venue="kraken", pair="SUIUSD", limit=4)

    assert body["bars"][3]["class"] == "signal_gated" and body["bars"][3]["side"] == "paper"
    held = [(i["index"], i["source"], i["signal"], i["code"], i["rule"]) for i in _held(body)]
    assert held == [
        (3, "paper", "entry", "entries_paused", "entries_paused"),
        (3, "replay", "entry", "stop_bar", "stop_bar"),
    ]
    refusals = body["comparison"]["refusals"]
    assert (refusals["total"], refusals["bars"]) == (2, 1)
    assert refusals["facets"]["source"] == {"paper": 1, "replay": 1}
    markers = [(m["source"], m["action"]) for m in body["bars"][3]["markers"] if m["kind"] == "refusal"]
    assert markers == [("paper", "entries_paused"), ("replay", "stop_bar")]
    assert [i["source"] for i in _held(_read(home, RefusalQuery(source="replay"), venue="kraken", pair="SUIUSD"))] == [
        "replay"
    ]


def test_counts_agree_with_the_review_and_with_the_markers_on_every_listed_bar(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    held = {"intent_refused": "daily_loss_limit"}
    _journal(home, *_flat_until_entry(armed, **held), _tick(armed, 5, "entry", entries_paused=True))

    body = _read(home)
    observed = review(home, "coinbase", "ETH-USD")["evidence"]["observed"]

    refusals = body["comparison"]["refusals"]
    assert observed == body["counts"]
    # Every bar the review counts as gated is listed, by the side and gate the count names.
    gated = [(i, row) for i, row in enumerate(body["bars"]) if row["class"] == "signal_gated"]
    assert len(gated) == body["counts"]["signal_gated"] == 1
    for index, row in gated:
        assert any(
            (item["index"], item["source"], item["rule"]) == (index, row["side"], row["gate"]["code"])
            for item in _held(body)
        )
    # Bar 5 is listed too: paper's own hold, on a bar the review counts as decisions differ.
    assert [(i["index"], i["class"]) for i in _held(body)] == [(4, "signal_gated"), (5, "decision_differs")]
    assert len({i["index"] for i in _held(body) if i["class"] == "signal_gated"}) == body["counts"]["signal_gated"]
    # The markers on the listed bars name exactly the listed holds.
    marked = [
        (index, m["source"], m["action"], m["rule"], m["text"])
        for index, row in enumerate(body["bars"])
        for m in row["markers"]
        if m["kind"] == "refusal"
    ]
    assert marked == [(i["index"], i["source"], i["code"], i["rule"], i["text"]) for i in _held(body)]
    assert refusals["total"] == len(marked)


def test_no_other_pack_market_mode_or_earlier_arm_is_listed(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    held = {"intent_refused": "daily_loss_limit"}

    def elsewhere(**changes: object) -> dict:
        record = _tick(armed, 5, "entry", **held)
        detail = {**record["detail"], **changes.pop("detail", {})}
        return {**record, **changes, "detail": detail}

    _journal(
        home,
        *_flat_until_entry(armed),
        elsewhere(pack="another-pack"),
        elsewhere(detail={"pair": "BTC-USD"}),
        elsewhere(venue="kraken"),
        elsewhere(detail={"mode": "live"}),
        elsewhere(ts=armed.armed_at_ts - 10, bar_ts=J10_BARS[6]),
    )

    body = _read(home)

    assert _held(body) == [] and body["comparison"]["refusals"]["total"] == 0


# ---- the whole interval, filtered and bounded ---------------------------------------------------------------------


def test_blocks_on_every_page_are_listed_filtered_and_paged_and_the_answer_stays_bounded(home: Path) -> None:
    armed = _arm_eth(home)
    tail = [J10_BARS[-1] + HOUR_MS * i for i in range(1, 1005)]
    _store_dataset(home, J10_ROWS + [f"{ts},2200,2200,2200,2200,10" for ts in tail])
    paused = {"entries_paused": True}
    _journal(
        home,
        *_flat_until_entry(armed, intent_refused="daily_loss_limit"),
        _tick(armed, 5, "entry", metadata_refusal="metadata_stale"),
        *(
            {**_tick(armed, 23, "entry", **paused), "ts": armed.armed_at_ts + 100 + i, "bar_ts": ts}
            for i, ts in enumerate(tail)
        ),
    )

    # A page of the last bars: the early holds are still listed, by their absolute index.
    body = _read(home, start=1024, limit=4)
    refusals = body["comparison"]["refusals"]
    assert [row["bar_ts"] for row in body["bars"]] == tail[-4:]
    assert (refusals["total"], refusals["matching"], refusals["bars"]) == (1006, 1006, 1006)
    assert refusals["facets"] == {
        "source": {"paper": 1006, "replay": 0},
        "signal": {"entry": 1006, "exit": 0},
        "code": {"daily_loss_limit": 1, "entries_paused": 1004, "metadata_stale": 1},
    }
    assert refusals["filter"] == {"source": None, "signal": None, "code": None}
    assert [(i["index"], i["code"]) for i in refusals["items"][:2]] == [(4, "daily_loss_limit"), (5, "metadata_stale")]
    assert len(refusals["items"]) == REFUSALS_LISTED == 20
    assert refusals["page"] == {"start": 0, "limit": 20, "previous": None, "next": 20}
    # Bounded whatever the interval: 20 entries and one count per code.
    assert len(json.dumps(refusals)) < 9000

    stale = _read(home, RefusalQuery(code="metadata_stale"), start=1024, limit=4)["comparison"]["refusals"]
    assert [(i["index"], i["bar_ts"]) for i in stale["items"]] == [(5, J10_BARS[5])]
    assert (stale["matching"], stale["total"], stale["filter"]["code"]) == (1, 1006, "metadata_stale")
    assert stale["facets"] == refusals["facets"]
    assert _held(_read(home, RefusalQuery(source="replay"), limit=1)) == []
    assert _held(_read(home, RefusalQuery(signal="exit"), limit=1)) == []

    late = _read(home, RefusalQuery(code="entries_paused", start=1000), limit=1)["comparison"]["refusals"]
    assert [i["index"] for i in late["items"]] == list(range(1024, 1028))
    assert late["page"] == {"start": 1000, "limit": 20, "previous": 980, "next": None}
    past = _read(home, RefusalQuery(start=5000), limit=1)["comparison"]["refusals"]
    assert past["items"] == [] and past["page"] == {"start": 1006, "limit": 20, "previous": 986, "next": None}


def test_a_journal_line_or_file_that_cannot_be_read_is_reported_with_the_list(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed, intent_refused="daily_loss_limit"))
    assert _read(home)["comparison"]["refusals"]["journal"] == {"lines": 0, "files": 0}

    month = datetime.datetime.fromtimestamp(armed.armed_at_ts, tz=datetime.timezone.utc).strftime("%Y-%m")
    with (home / "journal" / f"{month}.jsonl").open("a", encoding="utf-8") as fh:
        # A blank line holds no record, so only the torn one counts.
        fh.write('\n{"ts": 1, "kind": "tick", "detail": {"reason": "en\n')
    (home / "journal" / "9999-12.jsonl").mkdir()
    # A month before the arm cannot hold this run's ticks.
    (home / "journal" / "2000-01.jsonl").write_text("not json\n", encoding="utf-8")

    body = _read(home)

    assert body["comparison"]["refusals"]["journal"] == {"lines": 1, "files": 1}
    assert [i["index"] for i in _held(body)] == [4]


# ---- the route ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "start=0&limit=1&refusal_source=both",
        "start=0&limit=1&refusal_signal=hold",
        "start=0&limit=1&refusal_code=Daily-Loss",
        "start=0&limit=1&refusal_code=",
        "start=0&limit=1&refusal_code=" + "a" * 65,
        "start=0&limit=1&refusal_start=-1",
        "start=0&limit=1&refusal_start=" + "1" * 11,
        "start=0&limit=1&refusal_source=paper&refusal_source=replay",
        "refusal_source=paper",
    ],
)
def test_a_bad_refusal_filter_is_refused_before_any_evidence_is_read(home: Path, query: str) -> None:
    app = _build_app(home)
    assert _get(app, URL + "&" + query, session=None) == (403, {"detail": "session required"})
    status, body = _get(app, URL + "&" + query, session=_session(app))
    assert status == 400 and body["code"] == "invalid_refusal_filter"


def test_the_route_serves_a_filtered_page_of_blocks(home: Path) -> None:
    _eth_engine_run(home, paused=(4,))
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)

    status, body = _get(app, URL + "&start=0&limit=1&refusal_code=entries_paused&refusal_signal=entry", session=session)

    assert status == 200 and len(body["bars"]) == 1
    refusals = body["comparison"]["refusals"]
    assert refusals["filter"] == {"source": None, "signal": "entry", "code": "entries_paused"}
    assert [(i["index"], i["code"], i["text"]) for i in refusals["items"]] == [
        (4, "entries_paused", CODE_TEXT["entries_paused"])
    ]
    status, unpaged = _get(app, URL, session=session)
    assert status == 200 and "comparison" not in unpaged
    assert _tree(home) == before
