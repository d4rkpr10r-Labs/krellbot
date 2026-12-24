"""Compare local paper history to replay in observation order, preserving gaps."""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application import global_loss
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_contract import PRODUCTION, EventContractId
from krellbot.predictions import comparison as evidence
from krellbot.predictions.replay import _frame, replay
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording


def held():
    """Wait, fill, hold and settle: one check of each kind."""
    rows = (observation(NOW), observation(NOW + 1000), observation(NOW + 2000), observation(NOW + 3000, finalized=True))
    return recording(*rows)


def paper(home, *, length=None, pause_at=None, rows=None):
    identity = EventContractId("kalshi", PRODUCTION, TICKER)
    observations = [_frame(row, identity) for row in rows or tape()["observations"]]
    current = observations[0]
    clients = {"kalshi": current}
    service = PredictionRuns(home, clients, clock_ms=lambda: current.at_ms, wait=lambda _: None)
    service.command("arm", {"pack": exact()["pack"]})
    for i, current in enumerate(observations[:length]):
        if i == pause_at:
            service.command("pause", {"run_id": "example"})
        clients["kalshi"] = current
        service.command("tick", {"run_id": "example", "request_id": f"request-{9 - i}"})
    return service


def decisions(service):
    with closing(sqlite3.connect(service.path)) as db:
        return [json.loads(raw) for (raw,) in db.execute("SELECT decision FROM prediction_ticks ORDER BY rowid")]


def request(recording=None, strategy=None, **options):
    recording, strategy = recording or tape(), strategy or exact()
    evidence = replay(recording, strategy)["evidence"]
    return {
        "recording": recording,
        "strategy": strategy,
        "recording_sha256": evidence["recording_sha256"],
        "comparison": {"scenario_sha256": evidence["scenario_sha256"], **options},
    }


def post(home, body, expected=200):
    app = _build_app(home)
    payload = json.dumps(body).encode()
    assert call(app, PATH, [HOST], "POST", payload)[0] == 403
    status, _, result = call(app, PATH, session(app), "POST", payload)
    assert status == expected, result
    return result


def test_reordered_ticks_caught_at_first_index_despite_equal_cash(tmp_path, monkeypatch):
    service = paper(tmp_path)
    payload = request()
    before = service.detail("example")
    monkeypatch.setattr("urllib.request.build_opener", lambda *_: pytest.fail("network during comparison"))
    result = post(tmp_path, payload)
    assert result["same"] == result["total"] == 3 and result["first_difference"] is None
    assert not any(result["counts"].values())
    assert result["first_unknown"] is None and set(result["first_divergence"].values()) == {None}
    with closing(sqlite3.connect(service.path)) as db, db:
        rows = db.execute("SELECT request_id, decision FROM prediction_ticks ORDER BY rowid").fetchall()
        # Swap the second and third decisions. Each row keeps its own request ID.
        for (rid, _), (_, other) in ((rows[1], rows[2]), (rows[2], rows[1])):
            db.execute(
                "UPDATE prediction_ticks SET decision=json_set(?,'$.request_id',?) WHERE request_id=?",
                (other, rid, rid),
            )
    result = post(tmp_path, payload)
    first = result["first_difference"]
    assert first["index"] == 1 and first["paper"]["status"] == "settled" and first["replay"]["status"] == "filled"
    assert first["paper"]["pack_revision"] == exact()["pack_revision"]
    assert first["paper"]["market_id"] == TICKER
    assert result["same"] == 1 and result["counts"]["timing"] == result["counts"]["fill"] == 2
    assert result["counts"]["cost"] == 2 and result["counts"]["unmatched"] == 0
    assert result["first_divergence"]["fill"] == result["first_divergence"]["gate"] == 1
    assert "Published reading" not in json.dumps(result)
    assert service.detail("example") == before


def test_paper_checks_past_the_recording_are_an_unmatched_tail_read_one_row_deep(tmp_path, monkeypatch):
    rows = recording(*(observation(NOW + i * 1000) for i in range(5)))["observations"]
    paper(tmp_path, rows=rows)
    parsed = []
    original = evidence._paper
    monkeypatch.setattr(evidence, "_paper", lambda raw: parsed.append(raw) or original(raw))
    result = post(tmp_path, request(recording(*rows[:3])))
    assert (result["paper_count"], result["replay_count"], result["total"], result["same"]) == (5, 3, 5, 3)
    assert result["counts"]["unmatched"] == 2 and result["first_unknown"] == 3
    assert result["first_difference"]["index"] == 3 and result["first_difference"]["replay"] is None
    # The fifth check is counted without being read.
    assert len(parsed) == 4


def test_input_changes_and_settlement_are_separate_from_gate_differences(tmp_path):
    paper(tmp_path)
    changed = tape()
    changed["observations"][0]["book"]["yes_bids"][0]["quantity"] = "11"
    changed["observations"][0]["book"]["no_asks"][0]["quantity"] = "11"
    changed["observations"][2]["market"].update(result="no", settlement_value="0")
    comparison = post(tmp_path, request(changed))
    assert comparison["counts"]["data"] == 1
    assert comparison["counts"]["settlement"] == 1
    assert comparison["first_difference"]["categories"] == ["data"]
    paper(tmp_path / "other", pause_at=0)
    comparison = post(tmp_path / "other", request())
    assert "gate" in comparison["first_difference"]["categories"]


def test_absent_legacy_unmatched_and_variant_rows_never_count_as_equal(tmp_path):
    payload = request()
    unknown = post(tmp_path, payload)
    assert unknown["same"] == 0 and unknown["counts"]["unmatched"] == 3
    assert unknown["first_difference"]["paper"] is None
    service = paper(tmp_path, length=2)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute(
            "UPDATE prediction_ticks SET decision=json_remove(decision,'$.comparison') WHERE request_id='request-9'"
        )
    result = post(tmp_path, payload)
    assert result["counts"]["unmatched"] == 2 and result["same"] == 1
    variant = post(tmp_path, request(strategy={**exact(), "changes": {"minimum_edge": "0.021"}}))
    assert variant["counts"]["unmatched"] == 3 and variant["same"] == 0


def test_single_decision_rerun_uses_only_its_prefix_and_leaves_saved_history_intact(tmp_path, monkeypatch):
    service = paper(tmp_path)
    body = request(rerun_index=1)
    before = service.detail("example")
    seen = []
    original = PredictionRuns.command

    def track(self, action, payload):
        assert self.home != tmp_path
        if action == "tick":
            seen.append(payload["request_id"])
        return original(self, action, payload)

    monkeypatch.setattr(PredictionRuns, "command", track)
    rerun = post(tmp_path, body)
    assert seen == ["observation-0", "observation-1"]
    assert rerun["index"] == 1 and rerun["event"]["order"]["filled"] == "2"
    assert rerun["balance"] == {"cash": "3.165", "fees": "0.035", "realized_pnl": "0"}
    assert rerun["scenario_sha256"] == body["comparison"]["scenario_sha256"]
    assert "events" not in rerun and service.detail("example") == before
    seen.clear()
    for invalid in (-1, 3, True, None, 1.0):
        body["comparison"]["rerun_index"] = invalid
        post(tmp_path, body, 400)
    body["comparison"] = {"scenario_sha256": "0" * 64}
    post(tmp_path, body, 400)
    del body["recording_sha256"]
    post(tmp_path, body, 400)
    assert seen == []


def polymarket(home, monkeypatch, client=lambda index, frame: frame):
    """Record two Polymarket fixture frames, then run one paper check on each."""
    from krellbot.pack.event_contract import pack_from_run
    from krellbot.predictions.replay import capture
    from tests import test_prediction_market_workflow as events
    from tests.test_prediction_replay_evidence import digest

    venues = events.VenueFixtures()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time_ns", lambda: venues.ms * 1000000)
    data = capture(home, "polymarket", "123", venues)
    data["observations"] += capture(home, "polymarket", "123", venues)["observations"]
    pack = pack_from_run(events.config("polymarket"))
    identity = EventContractId("polymarket", PRODUCTION, "123")
    observations = [_frame(row, identity) for row in data["observations"]]
    current = observations[0]
    clients = {"polymarket": current}
    service = PredictionRuns(home, clients, clock_ms=lambda: current.at_ms, wait=lambda _: None)
    service.command("arm", {"pack": pack})
    for i, current in enumerate(observations):
        clients["polymarket"] = client(i, current)
        service.command("tick", {"run_id": pack["id"], "request_id": f"poly-{i}"})
    return data, {"pack": pack, "pack_revision": digest(pack)}


def test_polymarket_same_numeric_id_different_token_pair_is_unmatched(tmp_path, monkeypatch):
    data, saved = polymarket(tmp_path, monkeypatch)
    assert post(tmp_path, request(data, saved))["same"] == 2
    for frame in data["observations"]:
        frame["instrument"]["yes_asset_id"] = frame["book"]["instrument"]["yes_asset_id"] = "321"
    changed = post(tmp_path, request(data, saved))
    assert changed["same"] == 0 and changed["counts"]["unmatched"] == 2
    assert changed["first_difference"]["index"] == 0


def test_provider_prose_cleaned_in_the_recording_is_not_a_data_difference(tmp_path, monkeypatch):
    from krellbot.application.markets import _provider
    from krellbot.pack.event_contract import pack_from_run
    from krellbot.predictions.replay import capture
    from tests import test_prediction_market_workflow as events
    from tests.test_prediction_replay_evidence import digest

    venues = events.VenueFixtures()
    venues.poly.row["description"] = "Count the published time.\n\nThe venue publishes the result."
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time_ns", lambda: venues.ms * 1000000)
    data = capture(tmp_path, "polymarket", "123", venues)
    data["observations"] += capture(tmp_path, "polymarket", "123", venues)["observations"]
    assert "\n" not in data["observations"][0]["market"]["rules_primary"]
    pack = pack_from_run(events.config("polymarket"))
    clients = {"polymarket": _provider("polymarket", venues)}
    service = PredictionRuns(tmp_path, clients, clock_ms=lambda: venues.ms, wait=lambda _: None)
    service.command("arm", {"pack": pack})
    service.command("tick", {"run_id": pack["id"], "request_id": "poly-0"})
    result = post(tmp_path, request(data, {"pack": pack, "pack_revision": digest(pack)}))
    first = result["first_difference"]
    assert first["index"] == 0 and "unmatched" not in first["categories"]
    assert result["counts"]["data"] == 0


def test_invalid_observation_clock_cannot_appear_as_complete_evidence(tmp_path):
    service = paper(tmp_path)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute("UPDATE prediction_ticks SET decision=json_replace(decision,'$.comparison.checked_ms','bad')")
    result = post(tmp_path, request())
    assert result["same"] == 0 and result["counts"]["unmatched"] == 3
    assert result["first_difference"]["paper"] is None


@pytest.mark.parametrize(("key", "value"), [("version", "true"), ("version", "1.0"), ("native_sha256", '"secret"')])
def test_unknown_receipt_identity_is_unmatched_and_never_echoed(tmp_path, key, value):
    service = paper(tmp_path)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute(
            "UPDATE prediction_ticks SET decision=json_replace(decision,?,json(?))",
            ("$.comparison." + key, value),
        )
    result = post(tmp_path, request())
    assert result["same"] == 0 and result["counts"]["unmatched"] == 3
    assert result["first_difference"]["paper"] is None and "secret" not in json.dumps(result)


def test_a_paper_loss_limit_mark_read_is_not_comparison_evidence(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    limits = {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 300}
    assert call(app, "/api/v1/paper/global-loss", session(app), "PUT", json.dumps(limits).encode())[0] == 200
    marks = []
    original = global_loss.record_mark
    monkeypatch.setattr(global_loss, "record_mark", lambda *a, **k: marks.append(a) or original(*a, **k))
    service = paper(tmp_path, rows=held()["observations"])
    assert [d["status"] for d in decisions(service)] == ["waiting", "filled", "holding", "settled"]
    # The holding check read a book for its loss mark.
    assert any(args[-1] == NOW + 2000 for args in marks)
    result = post(tmp_path, request(held()))
    assert result["same"] == result["total"] == 4


def test_each_category_names_its_first_index_when_every_check_differs_in_time(tmp_path):
    later = [{**row, "captured_at_ms": row["captured_at_ms"] + 5} for row in held()["observations"]]
    paper(tmp_path, rows=later, pause_at=1)
    result = post(tmp_path, request(held()))
    assert result["first_difference"]["index"] == 0 and result["first_difference"]["categories"] == ["timing"]
    first = result["first_divergence"]
    assert first["timing"] == 0 and first["gate"] == first["fill"] == first["cost"] == 1
    assert first["data"] is None and result["first_unknown"] is None
    assert all((first[key] is None) == (result["counts"][key] == 0) for key in first)


def test_a_paused_check_that_read_no_book_differs_by_gate_not_data(tmp_path):
    paper(tmp_path, rows=held()["observations"], pause_at=1)
    result = post(tmp_path, request(held()))
    assert result["first_difference"]["index"] == 1 and "gate" in result["first_difference"]["categories"]
    assert result["counts"]["data"] == 0 and result["first_divergence"]["data"] is None


# The holding and settled checks read no book, so a book that cannot be hashed leaves their evidence intact.
@pytest.mark.parametrize(("broken", "kept"), [("market", 0), ("book", 2)])
def test_failed_evidence_hashing_never_refuses_a_check_or_skips_settlement(tmp_path, monkeypatch, broken, kept):
    expected = decisions(paper(tmp_path / "expected", rows=held()["observations"]))
    digest = evidence._digest

    def failing(value):
        if broken == "market" or isinstance(value, list):
            raise TypeError("evidence cannot be hashed")
        return digest(value)

    with monkeypatch.context() as patch:
        patch.setattr(evidence, "_digest", failing)
        service = paper(tmp_path / "broken", rows=held()["observations"])
    actual = decisions(service)
    assert [d["status"] for d in actual] == ["waiting", "filled", "holding", "settled"]
    assert [d.get("comparison") for d in actual] == [None] * (4 - kept) + [
        d["comparison"] for d in expected[4 - kept :]
    ]
    without = [{k: v for k, v in d.items() if k != "comparison"} for d in expected]
    assert [{k: v for k, v in d.items() if k != "comparison"} for d in actual] == without
    result = post(tmp_path / "broken", request(held()))
    assert result["same"] == kept and result["counts"]["unmatched"] == 4 - kept


def test_a_decision_stored_under_another_request_id_is_unmatched(tmp_path):
    service = paper(tmp_path)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute(
            "UPDATE prediction_ticks SET decision=json_set(decision,'$.request_id','request-0') "
            "WHERE request_id='request-8'"
        )
    result = post(tmp_path, request())
    assert result["same"] == 2 and result["counts"]["unmatched"] == 1 and result["first_unknown"] == 1
    assert result["first_difference"]["index"] == 1 and result["first_difference"]["categories"] == ["unmatched"]


def test_a_book_read_under_another_token_pair_leaves_its_check_unmatched(tmp_path, monkeypatch):
    class Remapped:
        """The recorded market, with a book that arrives under a different YES token."""

        def __init__(self, frame):
            self.frame = frame

        def __getattr__(self, name):
            return getattr(self.frame, name)

        def get_recording_book(self, market_id):
            book, native = self.frame.get_recording_book(market_id)
            return book, {**native, "yes_asset_id": "321"}

    data, saved = polymarket(tmp_path, monkeypatch, lambda i, frame: Remapped(frame) if i == 0 else frame)
    result = post(tmp_path, request(data, saved))
    assert result["same"] == 1 and result["counts"]["unmatched"] == 1 and result["first_unknown"] == 0


def test_a_different_post_intent_book_is_recorded_and_counts_as_data(tmp_path):
    class Deeper:
        """The recorded frame, whose second book read in one check returns one more YES bid."""

        def __init__(self, frame):
            self.frame = frame
            self.reads = 0

        def __getattr__(self, name):
            return getattr(self.frame, name)

        def get_book(self, market_id):
            book = self.frame.get_book(market_id)
            self.reads += 1
            if self.reads == 2:
                book = {**book, "yes_bids": [*book["yes_bids"], {"price": "0.01", "quantity": "1"}]}
            return book

    identity = EventContractId("kalshi", PRODUCTION, TICKER)
    frames = [_frame(row, identity) for row in tape()["observations"]]
    current = frames[0]
    clients = {"kalshi": current}
    service = PredictionRuns(tmp_path, clients, clock_ms=lambda: current.at_ms, wait=lambda _: None)
    service.command("arm", {"pack": exact()["pack"]})
    for i, current in enumerate(frames):
        clients["kalshi"] = Deeper(current) if i == 0 else current
        service.command("tick", {"run_id": "example", "request_id": f"request-{9 - i}"})
    first = decisions(service)[0]
    assert first["status"] == "waiting"
    # The decision book and the post-intent book of the same check, in read order.
    books = first["comparison"]["books"]
    assert len(books) == 2 and books[0]["at_ms"] == books[1]["at_ms"] and books[0]["sha256"] != books[1]["sha256"]
    result = post(tmp_path, request())
    assert result["counts"]["data"] == 1 and result["first_divergence"]["data"] == 0
    assert result["first_difference"]["index"] == 0 and result["first_difference"]["categories"] == ["data"]
    assert result["same"] == 2
