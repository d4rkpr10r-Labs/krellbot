"""The maker replay panel's example answers are exactly what the workstation answers, so the page cannot drift.

Each answer comes through the real route, behind the session, CSRF and Origin checks, from books recorded by
the real recorder in an isolated home. When an answer changes on purpose, write the file again from `answers`
with the same fixtures: ``json.dumps(found, indent=2, sort_keys=True) + "\\n"``.
"""

import json
import re
from pathlib import Path

from krellbot.application.capture import INTERVAL_MS
from krellbot.domain.spot_fill_models import MAKER_MODELS, declaration
from krellbot.venues.paper import _fee_bps_for
from tests import test_maker_quote_lifecycle as lifecycle
from tests.test_maker_quote_lifecycle import LIFECYCLE, PLAN, record

maker = lifecycle.maker
PAPER = Path(__file__).parents[1] / "frontend/src/features/paper"
EXAMPLES = PAPER / "makerReplayExamples.json"
# Every book moves both best prices up by about 100 bps, so a 10 bps threshold cancels each quote.
MOVED = [([(str(99 + i), "1")], [(str(101 + i), "1")]) for i in range(5)]


def answers(home, monkeypatch, post):
    """Every answer the panel's tests replay: honest receipts of each kind, then each refusal it explains."""
    record(home, monkeypatch, MOVED, pair="BTC-USD")
    record(home, monkeypatch, [LIFECYCLE[0], "provider_unavailable", LIFECYCLE[2]], pair="SOL-USD")
    requests = {
        "partial_fill": PLAN,
        "frozen": {**PLAN, "frozen": [5, 6]},
        "reprice": {**PLAN, "pair": "BTC-USD", "last": 5, "reprice_bps": 10},
        "unfunded": {**PLAN, "cash": "198.351", "inventory": "0"},
        "kraken": {**PLAN, "venue": "kraken", "pair": "XBTUSD", "last": 3},
        "gap": {**PLAN, "pair": "SOL-USD", "last": 3},
        "invalid": {**PLAN, "quantity": "0"},
        "too_large": {**PLAN, "cash": "1" * 4096},
    }
    found = {}
    for name, request in requests.items():
        status, headers, raw = post(request)
        assert headers["cache-control"] == "no-store"
        found[name] = {"request": request, "status": status, "body": json.loads(raw)}
    return found


def test_panel_examples_are_the_workstations_own_answers(home, monkeypatch, maker):
    found = answers(home, monkeypatch, maker)
    # The states the panel must handle, so a regenerated file still covers each.
    events = {name: {(e["status"], e["reason"]) for e in found[name]["body"].get("events", [])} for name in found}
    assert ("partially_filled", None) in events["partial_fill"] and ("expired", None) in events["partial_fill"]
    assert ("cancelled", "end_of_window") in events["partial_fill"]
    assert ("cancelled", "frozen") in events["frozen"]
    assert ("cancelled", "reprice") in events["reprice"] and not found["reprice"]["body"]["fills"]
    assert events["unfunded"] == set() and not found["unfunded"]["body"]["fills"]
    assert {b["source_sequence"] for b in found["kraken"]["body"]["books"]} == {None}
    assert found["kraken"]["body"]["fee_bps"] == 40 and found["partial_fill"]["body"]["fee_bps"] == 120
    refusals = {name: (found[name]["status"], found[name]["body"]) for name in ("gap", "invalid", "too_large")}
    assert refusals == {
        "gap": (409, {"code": "maker_books_unavailable"}),
        "invalid": (400, {"code": "invalid_maker_scenario"}),
        "too_large": (413, {"code": "maker_request_too_large"}),
    }
    assert all(found[name]["status"] == 200 for name in found if name not in refusals)
    assert json.loads(EXAMPLES.read_text(encoding="utf-8")) == found


def test_panel_holds_answers_to_the_engines_spacing_rate_and_model_words():
    """What the panel refuses without the books: books too far apart, another fee rate, other model words."""
    # The panel refuses consecutive books this far apart or more, as the engine's window check does.
    panel = (PAPER / "MakerReplay.tsx").read_text(encoding="utf-8")
    spacing = re.search(r"^const BOOK_SPACING_MS = ([0-9_]+);$", panel, re.MULTILINE)
    assert spacing is not None and int(spacing[1].replace("_", "")) == 2 * INTERVAL_MS
    # The panel's rate is the checked-in coverage's, which is the rate the engine charges each venue.
    rates = json.loads((PAPER / "paperCoverage.json").read_text(encoding="utf-8"))["spot"]
    words = declaration("maker_book", None, MAKER_MODELS)["assumptions"]
    honest = [e["body"] for e in json.loads(EXAMPLES.read_text(encoding="utf-8")).values() if e["status"] == 200]
    assert {body["venue"] for body in honest} == {"coinbase", "kraken"}
    for body in honest:
        assert body["fee_bps"] == rates[body["venue"]]["fee_bps"] == _fee_bps_for(body["venue"])
        # The panel shows only these words; the honest examples pin its copy of them.
        assert body["fill_model"]["assumptions"] == words
