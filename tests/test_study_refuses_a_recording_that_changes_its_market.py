"""A frozen BTC study refuses a recording whose readings name another event, series or settlement unit."""

import json

import pytest

from krellbot.application import cross_market_study, joint_paper, study_transfer
from krellbot.application.cross_market_study import study
from tests.test_btc_events import DECISION, NOW, frame
from tests.test_cross_market_study import case, final, tape
from tests.test_forecast_split import locked_registry
from tests.test_joint_paper_replay import example
from tests.test_joint_workstation import INVALID_INPUTS, saved
from tests.test_joint_workstation import post as joint_post
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_study_transfer import inputs
from tests.test_study_withholds_event_families import lock
from tests.test_study_workstation import EXAMPLES, INVALID_CASES, cases_text, refused
from tests.test_study_workstation import post as study_post

fixture = recovery_fixture

CHANGED = "Market identity changed during the recording."
# Every reading of `case()` names the event KXBTC, no series and USD.
CHANGES = {
    "event": lambda market: market.update(event_ticker="OTHER"),
    "series": lambda market: market.update(series_ticker="OTHERSERIES"),
    "unit": lambda market: market["payoff"].update(currency="pUSD"),
}
POSITIONS = ("by the source time", "at the decision", "after the decision", "final")


def readings(position, change):
    """The bound reading, one after the decision and a final, where the reading at ``position`` names another market.

    The positions before the decision add their own reading. The one after the decision has no book, so no
    alternative replays and only the study reads the change.
    """
    rows = [frame(NOW), frame(NOW + 1000), final(frame(NOW + 2000))]
    rows[1]["book"] = None
    if position == "by the source time":
        rows.insert(0, frame(NOW - 1000))
    elif position == "at the decision":
        rows.insert(1, frame(DECISION))
    changed = {"by the source time": 0, "at the decision": 1, "after the decision": 1, "final": -1}[position]
    CHANGES[change](rows[changed]["market"])
    return tape(*rows)


@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("position", POSITIONS)
def test_a_reading_that_names_another_event_series_or_unit_refuses_the_study_whenever_it_was_captured(
    tmp_path, position, change
):
    item = case(recording=readings(position, change))
    with pytest.raises(ValueError, match=f"^{CHANGED}$"):
        study(tmp_path, [item])


@pytest.mark.parametrize(
    ("terms", "label"),
    [
        ({"cutoff_ms": DECISION}, ("too_late", "past_cutoff")),
        ({"reference": "unknown"}, ("skipped", "unknown_reference")),
    ],
    ids=["too late", "skipped"],
)
def test_a_too_late_or_skipped_decision_is_refused_too(tmp_path, terms, label):
    (row,) = study(tmp_path, [case(**terms)])["decisions"]
    assert (row["effect"], row["reason"]) == label
    with pytest.raises(ValueError, match=f"^{CHANGED}$"):
        study(tmp_path, [case(recording=readings("final", "event"), **terms)])


def test_a_blocked_decision_stays_blocked_while_a_home_without_the_block_refuses_the_study(tmp_path, fixture):
    _, clock, client, _ = fixture
    withheld = case(recording=readings("by the source time", "event"), market="TEST")
    held_out = case(recording=readings("by the source time", "event"), market="KXBTC-LOCKED")
    held_out["pack"]["id"] = "locked-pack"
    locked_registry(tmp_path, client, clock)
    lock(tmp_path, "locked-pack")
    rows = study(tmp_path, [withheld, held_out])["decisions"]
    # Both blocks come before the check, so each decision stays blocked.
    assert [(row["effect"], row["reason"]) for row in rows] == [
        ("blocked", "forecast_withheld"),
        ("blocked", "holdout_overlap"),
    ]
    for item in (withheld, held_out):
        with pytest.raises(ValueError, match=f"^{CHANGED}$"):
            study(tmp_path / "fresh", [item])


@pytest.fixture
def saved_before(tmp_path, monkeypatch):
    """A case whose recording changes series by the source time, and a study file that judged its decision."""
    item = case(recording=readings("by the source time", "series"))
    with monkeypatch.context() as patched:
        # Without the check, the study judges the decision and saves it.
        patched.setattr(cross_market_study, "_check_identity", lambda markets: None, raising=False)
        draft = study_transfer.export(tmp_path / "before", [item])
    return item, draft


LIBRARY = {
    "study": lambda home, item, draft: study(home, [item]),
    "export": lambda home, item, draft: study_transfer.export(home, [item]),
    "verify": lambda home, item, draft: study_transfer.verify(home, draft, [item]),
    "rerun": lambda home, item, draft: study_transfer.rerun(home, draft, [item], 0),
}


@pytest.mark.parametrize("path", LIBRARY)
def test_the_study_export_verify_and_rerun_refuse_it_in_the_replays_words(tmp_path, saved_before, path):
    item, draft = saved_before
    with pytest.raises(ValueError, match=f"^{CHANGED}$"):
        LIBRARY[path](tmp_path / "home", item, draft)


@pytest.mark.parametrize("action", ["export", "verify", "rerun"])
def test_the_studies_route_refuses_it_in_its_own_words_for_cases(tmp_path, saved_before, action):
    item, draft = saved_before
    app = _build_app(tmp_path / "home")
    sent = {"draft": draft.decode(), "cases": cases_text([item])}
    body = {"export": {"cases": sent["cases"]}, "verify": sent, "rerun": {**sent, "index": 0}}[action]
    assert refused(study_post(app, session(app), action, body), 400, "invalid_study_cases") == INVALID_CASES


def joint_inputs():
    """The joint example with a reading in another series by the source time, before every reading it replays."""
    pack, sent = example()
    sent["recording"]["observations"].insert(0, frame(NOW - 1000, series_ticker="OTHERSERIES"))
    return pack, sent


def test_the_joint_paper_replay_refuses_it_in_the_replays_words(tmp_path):
    pack, sent = joint_inputs()
    with pytest.raises(ValueError, match=f"^{CHANGED}$"):
        joint_paper.replay(tmp_path, pack, sent)


def test_the_joint_route_refuses_it_in_the_replays_words(tmp_path):
    pack, sent = joint_inputs()
    app = _build_app(tmp_path)
    headers = session(app)
    answer = joint_post(app, headers, "replay", {"revision_id": saved(app, headers, pack), "inputs": sent})
    assert refused(answer, 400, INVALID_INPUTS) == CHANGED


def test_a_valid_study_saved_before_the_check_keeps_its_bytes_digest_and_verification(tmp_path):
    created = json.loads(EXAMPLES.read_text(encoding="utf-8"))["created"]
    raw = study_transfer.export(tmp_path / "sender", inputs())
    assert raw.decode("ascii") == created["document"]
    assert json.loads(raw)["study_sha256"] == created["study_sha256"]
    assert study_transfer.verify(tmp_path / "receiver", created["document"].encode(), inputs())["status"] == "verified"
