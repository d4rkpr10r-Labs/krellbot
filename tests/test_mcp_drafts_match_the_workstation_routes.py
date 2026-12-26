"""Each MCP draft answers as the workstation route that would make the change, and accepts and refuses what it does.

A person makes every change on a screen: the drafts only check it first. All counts, candles, packs and limits here
are synthetic test data: none of it is market data or market performance.
"""

from __future__ import annotations

import hashlib
import json
import time
from decimal import Decimal

import pytest

from krellbot.agent.actors import Actor
from krellbot.agent.assemble import build_agent_core
from krellbot.api import experiments as api
from krellbot.application import experiment_export, global_loss, watchlist
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.research.holdout_locks import holdout_locks_path
from tests import test_prediction_run_recovery as recovery
from tests.test_experiment_api import SPOT, post, workstation
from tests.test_experiment_csv import written
from tests.test_experiment_verifier import HOUR, candles, flat_bars, lock
from tests.test_forecast_split import LINK, VOID, resolve, save_family_limits
from tests.test_markets_read_api import call
from tests.test_mcp_drafts_change_nothing import _files
from tests.test_prediction_exact_replay import exact, tape
from tests.test_research_trace_fills import _pack

CURSOR = Actor.mcp("Cursor")
DAY = 86_400_000
ESTIMATE = "/api/v1/prediction-forecasts/estimate"
WATCHLIST = "/api/v1/prediction-watchlist"
LOSS = "/api/v1/paper/global-loss"
FAMILIES = "/api/v1/paper/family-risk"
ENVELOPE = ("schema_version", "ok", "effect", "tool", "truncated", "actor", "labels")
fixture = recovery.fixture


def _draft(home, tool: str, params: dict) -> dict:
    return build_agent_core(home).call(CURSOR, tool, params)


def _body(result: dict) -> dict:
    return {name: value for name, value in result.items() if name not in ENVELOPE}


def _refusal(result: dict) -> tuple[str, str]:
    assert result["ok"] is False, result
    return result["code"], result["message"]


def _send(app, headers, path: str, body, method: str = "POST") -> tuple[int, dict]:
    """``body`` as the workstation's screens send it: compact JSON in UTF-8."""
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "backslashreplace")
    status, _, answer = call(app, path, headers, method, raw)
    return status, answer


# ---- forecast -----------------------------------------------------------------------------------------------------


def _inputs(**changes) -> dict:
    now = time.time_ns() // 1_000_000
    return {
        "provider": "kalshi",
        "market_id": "RAIN-1",
        "cases": 30,
        "yes": 9,
        "source": "Thirty earlier releases in my own sheet",
        "as_of_ms": now - 60_000,
        "expires_at_ms": now + DAY,
        **changes,
    }


def test_a_forecast_draft_is_the_estimate_forms_review_and_its_sha256_registers_exactly_that_forecast(home):
    app, headers = workstation(home)
    inputs = _inputs()

    draft = _draft(home, "draft_forecast", inputs)

    status, preview = _send(app, headers, ESTIMATE, {"inputs": inputs})
    assert status == 200 and _body(draft) == preview
    assert draft["forecast"]["probability_yes"] == "0.312500000000" and draft["labels"] == ["not_advice"]
    assert ForecastRegistry(home).rows() == []
    status, confirmed = _send(app, headers, ESTIMATE, {"inputs": inputs, "confirm": draft["sha256"]})
    assert (status, confirmed) == (200, {"registered": True})
    (row,) = ForecastRegistry(home).rows()
    assert {name: row[name] for name in draft["forecast"]} == draft["forecast"]


# Each case's changes to the form's inputs, given the time now in ms.
FORECAST_CASES = {
    "the form's own inputs": lambda now: {},
    "no YES case": lambda now: {"yes": 0},
    "every case YES": lambda now: {"yes": 30},
    "a million cases": lambda now: {"cases": 1_000_000},
    "a Polymarket contract": lambda now: {"provider": "polymarket", "market_id": "12345"},
    "more YES than cases": lambda now: {"yes": 31},
    "no case": lambda now: {"cases": 0},
    "over a million cases": lambda now: {"cases": 1_000_001},
    "cases of true": lambda now: {"cases": True},
    "cases as text": lambda now: {"cases": "30"},
    "a source past 200 characters": lambda now: {"source": "x" * 201},
    "a blank source": lambda now: {"source": " "},
    "a source of two lines": lambda now: {"source": "two\nlines"},
    "another provider": lambda now: {"provider": "elsewhere"},
    "a contract ID the provider never uses": lambda now: {"market_id": "-RAIN"},
    "counts taken tomorrow": lambda now: {"as_of_ms": now + DAY},
    "an expiry long past": lambda now: {"expires_at_ms": 1},
    "an expiry past 30 days": lambda now: {"expires_at_ms": now + 31 * DAY},
    "a horizon field": lambda now: {"horizon": "resolution"},
}


@pytest.mark.parametrize("name", list(FORECAST_CASES))
def test_a_forecast_draft_refuses_each_estimate_the_route_refuses_in_its_words(home, name):
    inputs = _inputs(**FORECAST_CASES[name](time.time_ns() // 1_000_000))
    app, headers = workstation(home)

    status, answer = _send(app, headers, ESTIMATE, {"inputs": inputs})
    draft = _draft(home, "draft_forecast", inputs)

    if status == 200:
        assert _body(draft) == answer
    else:
        assert (status, _refusal(draft)) == (400, (answer["error"]["code"], answer["error"]["message"]))


def test_a_frozen_split_refuses_every_forecast_draft_alike_whatever_its_held_forecasts_resolved_to(tmp_path, fixture):
    _, clock, client, _ = fixture
    start = clock.ms
    inputs = [_inputs(), _inputs(market_id="TEST"), _inputs(market_id="OTHER", yes=1), _inputs(yes=99), {}]
    answers = []
    for name, final in (("yes", {}), ("no", {"result": "no", "settlement_value": Decimal(0)}), ("void", VOID)):
        home = tmp_path / name
        clock.ms = start
        registry = ForecastRegistry(home, clock_ms=clock)
        resolve(registry, client, clock, "TRAIN")
        cutoff = clock.ms
        resolve(registry, client, clock, "TEST")
        resolve(registry, client, clock, "OTHER", proven=name != "void", **final)
        sealed = FrozenSplit(home).lock(cutoff, embargo_ms=0)
        before = _files(home)
        core = build_agent_core(home)
        locked = [core.call(CURSOR, "draft_forecast", params) for params in inputs]
        assert _files(home) == before
        FrozenSplit(home).reveal(sealed["sha256"])
        revealed = [core.call(CURSOR, "draft_forecast", params) for params in inputs]
        answers.append(json.dumps([locked, revealed], sort_keys=True))
    assert answers[0] == answers[1] == answers[2]
    (only,) = {json.dumps(_refusal(result)) for result in json.loads(answers[0])[0] + json.loads(answers[0])[1]}
    assert json.loads(only)[0] == "split_frozen"


def test_an_unreadable_forecast_split_refuses_a_forecast_draft_as_markets_scores_do(home):
    app, headers = workstation(home)
    (home / "ops.sqlite").write_bytes(b"not a database")

    status, _, answer = call(app, "/api/v1/prediction-forecasts/scores", headers)
    draft = _draft(home, "draft_forecast", _inputs())

    assert (status, _refusal(draft)) == (503, (answer["error"]["code"], answer["error"]["message"]))


# ---- experiment ---------------------------------------------------------------------------------------------------


def _bad_candle() -> str:
    data = candles()
    row = data["candles"][2]
    row["high"], row["low"] = row["low"], row["high"]
    return json.dumps(data)


KEYLEVEL = {
    **_pack(),
    "indicators": {"keylevel": {"fn": "sma", "src": "close", "len": 2}},
    "entry": ["close", "crosses_above", "keylevel"],
    "exit": ["close", "crosses_below", "keylevel"],
}


def _exports() -> dict[str, dict]:
    pack, data = json.dumps(_pack()), json.dumps(candles())
    return {
        "rehearsal": {"source": "rehearsal"},
        "spot": {"source": "spot", "pack": pack, "data": data, **SPOT},
        "spot research CSV": {"source": "spot", "pack": pack, "data": written(candles()), **SPOT},
        "event": {"source": "event", "pack": json.dumps(exact()["pack"]), "data": json.dumps(tape())},
        "indicator named keylevel": {"source": "spot", "pack": json.dumps(KEYLEVEL), "data": data, **SPOT},
    }


def test_an_experiment_draft_is_the_export_routes_and_passes_inspect_verify_and_the_mcp_read(tmp_path):
    app, headers = workstation(tmp_path / "research")
    core = build_agent_core(tmp_path / "agent")
    for name, fields in _exports().items():
        draft = core.call(CURSOR, "draft_experiment", fields)
        status, _, answer = post(app, headers, "export", fields)
        assert status == 200 and _body(draft) == answer, name
        assert hashlib.sha256(draft["document"].encode("ascii")).hexdigest() == draft["sha256"], name
        files = {} if name == "rehearsal" else {"pack": fields["pack"], "data": fields["data"]}
        inspected = post(app, headers, "inspect", {"document": draft["document"]})[2]
        verified = post(app, headers, "verify", {"document": draft["document"], **files})[2]
        assert inspected == {"sha256": draft["sha256"], "draft": draft["draft"]}, name
        assert verified["result"]["status"] == "verified", name
        read = core.call(CURSOR, "experiment", {"document": draft["document"], **files})
        assert (read["sha256"], read["draft"], read["result"]) == (draft["sha256"], draft["draft"], verified["result"])
    assert set(_files(tmp_path / "agent")) == set()


def test_an_experiment_draft_too_large_for_one_result_gives_the_routes_sha256_without_its_document(tmp_path):
    data = candles(flat_bars(200))
    fields = {"source": "spot", "pack": json.dumps(_pack()), "data": json.dumps(data), **SPOT}
    app, headers = workstation(tmp_path / "research")

    draft = _draft(tmp_path / "agent", "draft_experiment", fields)

    status, _, answer = post(app, headers, "export", fields)
    assert status == 200 and len(answer["document"]) > 32 * 1024
    assert _body(draft) == {"sha256": answer["sha256"], "draft": answer["draft"], "document_omitted": True}
    assert hashlib.sha256(answer["document"].encode("ascii")).hexdigest() == draft["sha256"]


def test_an_experiment_draft_the_result_filter_would_change_leaves_out_its_document(tmp_path, monkeypatch):
    from krellbot.agent import tools_read

    fields = _exports()["spot"]
    scrubbed = tools_read._scrub
    # A filter that drops a field of the document, as one would that read a key-like name in the text.
    monkeypatch.setattr(
        tools_read,
        "_scrub",
        lambda value: (
            {**scrubbed(value), "document": value["document"][:-1]}
            if isinstance(value, dict) and "document" in value
            else scrubbed(value)
        ),
    )

    draft = _draft(tmp_path, "draft_experiment", fields)

    assert draft["document_omitted"] is True and "document" not in draft
    assert draft["sha256"] == experiment_export.export(tmp_path, fields)["sha256"]


def test_an_experiment_draft_over_this_homes_holdout_lock_is_refused_as_export_is_and_the_lock_is_kept(tmp_path):
    fields = _exports()["spot"]
    home = tmp_path / "home"
    lock(home, 1, 100 * HOUR)
    locks = holdout_locks_path(home).read_bytes()
    before = _files(home)

    draft = _draft(home, "draft_experiment", fields)

    assert holdout_locks_path(home).read_bytes() == locks and _files(home) == before
    app, headers = workstation(home)
    status, _, answer = post(app, headers, "export", fields)
    assert (status, _refusal(draft)) == (409, (answer["error"]["code"], answer["error"]["message"]))
    assert draft["code"] == "experiment_refused" and _pack()["id"] not in draft["message"]
    # The lock covers the locked pack's id only, as Research's export does.
    renamed = {**fields, "pack": json.dumps({**_pack(), "id": "synthetic-fills-copy"})}
    assert _draft(home, "draft_experiment", renamed)["ok"] is True
    assert post(app, headers, "export", renamed)[0] == 200


EXPORT_REFUSALS = {
    "event without its files": {"source": "event"},
    "rehearsal with files": {"source": "rehearsal", "pack": "{}", "data": "{}"},
    "spot without its settings": {"source": "spot", "pack": "{}", "data": "{}"},
    "another source": {"source": "elsewhere"},
    "a number": {"source": 1},
    "another field": {"source": "rehearsal", "extra": "x"},
    "a pack that is not JSON": {"source": "event", "pack": "not json", "data": "{}"},
    "a spot pack as an event": {"source": "event", "pack": json.dumps(_pack()), "data": json.dumps(candles())},
    "a prediction pack as spot": {
        "source": "spot",
        "pack": json.dumps(exact()["pack"]),
        "data": json.dumps(tape()),
        **SPOT,
    },
    "a fee with a fraction": {
        "source": "spot",
        "pack": json.dumps(_pack()),
        "data": json.dumps(candles()),
        **SPOT,
        "fee_bps": "4.5",
    },
    "a candle whose high is below its low": {
        "source": "spot",
        "pack": json.dumps(_pack()),
        "data": _bad_candle(),
        **SPOT,
    },
    "a lone surrogate": {"source": "spot", "pack": json.dumps(_pack()), "data": "\ud800", **SPOT},
    "data past its limit": {"source": "spot", "pack": json.dumps(_pack()), "data": "x" * 1001, **SPOT},
    "a pack past its limit for another source": {"source": "rehearsal", "pack": "x" * 101, "data": "{}"},
}


@pytest.mark.parametrize("name", list(EXPORT_REFUSALS))
def test_an_experiment_draft_refuses_with_the_export_routes_code_and_fixed_words(tmp_path, monkeypatch, name):
    fields = EXPORT_REFUSALS[name]
    for field, limit in (("pack", 100), ("data", 1000)):
        monkeypatch.setitem(api._LIMITS, field, limit)
        monkeypatch.setitem(experiment_export.LIMITS, field, limit)
    app, headers = workstation(tmp_path)

    draft = _draft(tmp_path, "draft_experiment", fields)

    status, _, answer = post(app, headers, "export", fields)
    code, message = _refusal(draft)
    assert status in (400, 413) and code == answer["error"]["code"]
    if code != "invalid_request":
        # The route's fixed words, never a library's text or anything that was sent.
        assert message == answer["error"]["message"]
    assert "inconsistent" not in message and "\ud800" not in message


# ---- paper risk ---------------------------------------------------------------------------------------------------


def _padded(base: dict, size: int) -> dict:
    """``base`` with a ``pad`` field that makes its compact JSON exactly ``size`` bytes."""
    empty = len(json.dumps({**base, "pad": ""}, separators=(",", ":")))
    return {**base, "pad": "x" * (size - empty)}


def _routes_verdict(status: int, answer: dict) -> tuple:
    """What a draft answers where the route answered this: a 409 is a stale change, a 4xx or 5xx its code."""
    if status == 200:
        return ("ok", False)
    if status == 409:
        return ("ok", True)
    return ("refused", answer.get("code") or answer["error"]["code"])


def _drafts_verdict(result: dict) -> tuple:
    return ("ok", result["stale"]) if result["ok"] else ("refused", result["code"])


LOSS_BASE = {"revision": 1, "limits": {"pUSD": "50"}, "max_age_seconds": 60}
LOSS_CASES = {
    "the current revision": LOSS_BASE,
    "no limits": {**LOSS_BASE, "limits": {}},
    "an older revision": {**LOSS_BASE, "revision": 0},
    "a later revision": {**LOSS_BASE, "revision": 7},
    "a negative revision": {**LOSS_BASE, "revision": -1},
    "a revision as text": {**LOSS_BASE, "revision": "1"},
    "a revision of true": {**LOSS_BASE, "revision": True},
    "an age of zero": {**LOSS_BASE, "max_age_seconds": 0},
    "an age of a week": {**LOSS_BASE, "max_age_seconds": 604800},
    "an age past a week": {**LOSS_BASE, "max_age_seconds": 604801},
    "a lower case currency": {**LOSS_BASE, "limits": {"usd": "1"}},
    "a currency named like a key": {**LOSS_BASE, "limits": {"MONKEY": "1", "pUSD": "2"}},
    "a zero amount": {**LOSS_BASE, "limits": {"pUSD": "0"}},
    "a negative amount": {**LOSS_BASE, "limits": {"pUSD": "-1"}},
    "an exponent": {**LOSS_BASE, "limits": {"pUSD": "1E3"}},
    "twelve places": {**LOSS_BASE, "limits": {"pUSD": "0.000000000001"}},
    "thirteen places": {**LOSS_BASE, "limits": {"pUSD": "0.0000000000001"}},
    "a number amount": {**LOSS_BASE, "limits": {"pUSD": 5}},
    "32 currencies": {**LOSS_BASE, "limits": {f"C{i:02d}": "1" for i in range(32)}},
    "33 currencies": {**LOSS_BASE, "limits": {f"C{i:02d}": "1" for i in range(33)}},
    "an extra field": {**LOSS_BASE, "frozen": False},
    "a list": [LOSS_BASE],
    "4096 bytes": _padded(LOSS_BASE, 4096),
    "4097 bytes": _padded(LOSS_BASE, 4097),
}


@pytest.mark.parametrize("name", list(LOSS_CASES))
def test_a_loss_limit_draft_accepts_and_refuses_what_the_loss_route_does(tmp_path, name):
    change = LOSS_CASES[name]
    home = tmp_path / "home"
    global_loss.save(home, {"revision": 0, "limits": {"pUSD": "100"}, "max_age_seconds": 300})
    before = _files(home)

    draft = _draft(home, "draft_paper_risk", {"loss": change})

    assert _files(home) == before
    app, headers = workstation(home)
    status, answer = _send(app, headers, LOSS, change, "PUT")
    assert _drafts_verdict(draft) == _routes_verdict(status, answer)
    if draft["ok"] and name == "a currency named like a key":
        # A value the result filter would drop is never shown: the values are left out, the verdict kept.
        assert _body(draft) == {"current": {"revision": 1}, "stale": False, "values_omitted": True}
    elif draft["ok"]:
        current = {"revision": 1, "limits": {"pUSD": "100"}, "max_age_seconds": 300}
        assert _body(draft) == {"loss": change, "current": current, "stale": change["revision"] != 1}


def test_a_loss_limit_draft_over_an_unreadable_policy_is_refused_as_the_route_refuses(tmp_path):
    home = tmp_path / "home"
    global_loss.save(home, {"revision": 0, "limits": {"pUSD": "100"}, "max_age_seconds": 300})
    path = home / "run" / "paper-loss-v1.json"
    path.write_bytes(b"{not json")
    app, headers = workstation(home)

    for change, code in (
        (LOSS_BASE, "paper_loss_unknown"),
        ({**LOSS_BASE, "max_age_seconds": 0}, "invalid_loss_policy"),
    ):
        draft = _draft(home, "draft_paper_risk", {"loss": change})
        status, answer = _send(app, headers, LOSS, change, "PUT")
        assert _drafts_verdict(draft) == _routes_verdict(status, answer) == ("refused", code)
    assert path.read_bytes() == b"{not json"


FAMILY_EVENTS = [f"kalshi:EVENT-{i:03d}-{'x' * 100}" for i in range(32)]
FAMILY_BASE = {"revision": 1, "limits": [LINK]}
FAMILY_CASES = {
    "the current revision": FAMILY_BASE,
    "no limits": {"revision": 1, "limits": []},
    "an older revision": {"revision": 0, "limits": []},
    "a revision as text": {"revision": "1", "limits": []},
    "an extra field": {**FAMILY_BASE, "usage": []},
    "a family with no events": {"revision": 1, "limits": [{**LINK, "events": []}]},
    "an event twice": {"revision": 1, "limits": [{**LINK, "events": ["kalshi:EARLY", "kalshi:EARLY"]}]},
    "the same family twice": {"revision": 1, "limits": [LINK, LINK]},
    "a bad event key": {"revision": 1, "limits": [{**LINK, "events": ["kalshi:-EARLY"]}]},
    "the wrong currency": {"revision": 1, "limits": [{**LINK, "max_loss": {"pUSD": "1"}}]},
    "a negative loss": {"revision": 1, "limits": [{**LINK, "max_loss": {"USD": "-1"}}]},
    "a zero loss": {"revision": 1, "limits": [{**LINK, "max_loss": {"USD": "0"}}]},
    "10000 markets": {"revision": 1, "limits": [{**LINK, "max_markets": 10000}]},
    "10001 markets": {"revision": 1, "limits": [{**LINK, "max_markets": 10001}]},
    "65 families": {"revision": 1, "limits": [{**LINK, "events": [f"kalshi:E{i}"]} for i in range(65)]},
    "a list": [FAMILY_BASE],
    "a change too large to show": {
        "revision": 1,
        "limits": [{**LINK, "events": [f"{key}-{i}" for key in FAMILY_EVENTS[:12]]} for i in range(30)],
    },
    "65536 bytes": _padded(FAMILY_BASE, 65536),
    "65537 bytes": _padded(FAMILY_BASE, 65537),
}


@pytest.mark.parametrize("name", list(FAMILY_CASES))
def test_an_event_family_draft_accepts_and_refuses_what_the_family_route_does(tmp_path, name):
    change = FAMILY_CASES[name]
    home = tmp_path / "home"
    assert save_family_limits(home, 0, [LINK]) == 1
    before = _files(home)

    draft = _draft(home, "draft_paper_risk", {"families": change})

    assert _files(home) == before
    app, headers = workstation(home)
    status, answer = _send(app, headers, FAMILIES, change, "PUT")
    assert _drafts_verdict(draft) == _routes_verdict(status, answer)
    if name == "a change too large to show":
        assert status == 200 and _body(draft) == {"current": {"revision": 1}, "stale": False, "values_omitted": True}
    elif draft["ok"]:
        assert _body(draft) == {"families": change, "current": FAMILY_BASE, "stale": change["revision"] != 1}


def test_an_event_family_draft_over_an_unreadable_store_is_refused_as_the_route_refuses(tmp_path):
    home = tmp_path / "home"
    app, headers = workstation(home)
    home.mkdir(exist_ok=True)
    (home / "ops.sqlite").write_bytes(b"not a database")

    draft = _draft(home, "draft_paper_risk", {"families": FAMILY_BASE})

    status, answer = _send(app, headers, FAMILIES, FAMILY_BASE, "PUT")
    assert _drafts_verdict(draft) == _routes_verdict(status, answer) == ("refused", "family_risk_unknown")


@pytest.mark.parametrize("params", [{}, {"loss": LOSS_BASE, "families": FAMILY_BASE}, {"limits": {}}])
def test_a_paper_risk_draft_takes_exactly_one_change(home, params):
    assert _draft(home, "draft_paper_risk", params)["code"] == "mcp_invalid_request"


# ---- watchlist ----------------------------------------------------------------------------------------------------

WATCH_CASES = [
    ("save", "kalshi", "RAIN-1"),
    ("remove", "kalshi", "RAIN-1"),
    ("save", "kalshi", "SNOW.2:B_3-C"),
    ("remove", "kalshi", "SNOW-2"),
    ("save", "kalshi", "a" * 128),
    ("save", "kalshi", "a" * 129),
    ("save", "kalshi", "-RAIN"),
    ("save", "kalshi", "RAIN 1"),
    ("save", "kalshi", "RAIN-1\n"),
    ("save", "polymarket", "12345"),
    ("remove", "polymarket", "0123"),
    ("save", "polymarket", "RAIN"),
    ("save", "elsewhere", "RAIN-1"),
    ("save", ["kalshi"], "RAIN-1"),
    ("save", "kalshi", 12345),
    ("keep", "kalshi", "RAIN-1"),
]


def test_a_watchlist_draft_marks_valid_each_entry_the_watchlist_route_accepts_and_says_if_it_is_saved(home):
    watchlist.change_watchlist(home, {"action": "save", "provider": "kalshi", "market_id": "RAIN-1", "title": "Rain?"})
    entries = [{"action": a, "provider": p, "market_id": m} for a, p, m in WATCH_CASES]

    draft = _draft(home, "draft_watchlist", {"entries": entries})

    app, headers = workstation(home)
    for entry, row in zip(entries, draft["entries"]):
        body = {**entry, "title": "A market"} if entry["action"] == "save" else entry
        status, answer = _send(app, headers, WATCHLIST, body)
        assert (status == 200) == row["valid"], (entry, status, answer)
        if row["valid"]:
            saved = (entry["provider"], entry["market_id"]) == ("kalshi", "RAIN-1")
            assert row == {**entry, "valid": True, "saved": saved}
        else:
            assert row == {"valid": False, **answer["error"]}
            assert (status, answer["error"]["code"]) == (400, "invalid_watch")


@pytest.mark.parametrize(
    "entry",
    [
        {"action": "save", "provider": "kalshi", "market_id": "RAIN-1", "title": "Rain?"},
        {"action": "save", "provider": "kalshi"},
        "kalshi:RAIN-1",
        None,
    ],
    ids=repr,
)
def test_a_watchlist_entry_of_another_shape_is_refused_as_the_route_refuses_a_body_it_cannot_save(home, entry):
    (row,) = _draft(home, "draft_watchlist", {"entries": [entry]})["entries"]
    assert row == {"valid": False, "code": "invalid_watch", "message": "Choose a valid prediction market."}


def test_a_watchlist_draft_over_an_unreadable_watchlist_is_refused_as_the_route_refuses(home):
    path = watchlist.watch_path(home)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"[not a watchlist")
    app, headers = workstation(home)
    entry = {"action": "save", "provider": "kalshi", "market_id": "RAIN-1"}

    draft = _draft(home, "draft_watchlist", {"entries": [entry]})

    status, answer = _send(app, headers, WATCHLIST, {**entry, "title": "Rain?"})
    # The route's message for a 409 is a generic one Markets replaces by the code; the draft gives the watchlist's
    # own words, as the watchlist read does.
    assert (status, _refusal(draft)) == (409, (answer["error"]["code"], "Cannot read watchlist."))
    # An entry the route refuses before it reads the watchlist is refused alike here.
    invalid = _draft(home, "draft_watchlist", {"entries": [{**entry, "market_id": "-RAIN"}]})
    assert invalid["entries"] == [
        {"valid": False, "code": "invalid_watch", "message": "Choose a valid prediction market."}
    ]
    assert path.read_bytes() == b"[not a watchlist"


@pytest.mark.parametrize(
    "params", [{}, {"entries": []}, {"entries": [None] * 101}, {"entries": {}}, {"entries": [], "x": 1}]
)
def test_a_watchlist_draft_takes_1_to_100_entries(home, params):
    assert _draft(home, "draft_watchlist", params)["code"] == "mcp_invalid_request"


def test_the_experiment_drafts_fields_and_limits_are_the_export_routes():
    assert experiment_export.EXPORTS == {
        "rehearsal": frozenset({"source"}),
        "event": frozenset({"source", "pack", "data"}),
        "spot": frozenset({"source", "pack", "data", "starting_cash", "fee_bps", "slippage_bps", "slippage_mult"}),
    }
    assert {name: api._LIMITS[name] for name in experiment_export.LIMITS} == experiment_export.LIMITS
    assert api._SHAPES["export"] == tuple(experiment_export.EXPORTS.values())
