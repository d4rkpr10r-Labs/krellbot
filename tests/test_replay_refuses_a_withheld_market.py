"""While the forecast split is sealed, a replay or event experiment of a withheld market is refused before it runs."""

import json

import pytest

from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.predictions import replay
from tests.test_experiment_api import _files, workstation
from tests.test_experiment_api import post as experiment
from tests.test_forecast_split import damage, resolve, save_family_limits
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_divergence import decisions, paper, request
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_large_recording import post as upload
from tests.test_prediction_large_recording import small
from tests.test_prediction_record_replay import PATH, TICKER
from tests.test_prediction_run_recovery import fixture as recovery_fixture

fixture = recovery_fixture

# Watch export's refusals, word for word (ADR 0910).
WITHHELD = (409, "forecast_withheld", "The frozen forecast evaluation withholds this market until it is revealed.")
UNAVAILABLE = (503, "forecasts_unavailable", "The local forecast records could not be read.")
ATTACHED = {"pack": json.dumps(exact()["pack"]), "data": json.dumps(tape())}
FILES = {"source": "event", **ATTACHED}
# A family limit linking two events that no recording here names.
LINK = {"events": ["kalshi:A", "kalshi:B"], "max_loss": {"USD": "1"}, "max_markets": 1}
# Every recording here is of TICKER, and every reading of it names the event KXTEST-26DEC.
WAYS = ["the market itself", "another market in its event", "an event a family link saved after the lock joins"]


def seal(home, client, clock, market=TICKER, event="KXTEST-26DEC"):
    """Lock a split whose test forecast is ``market``, each reading of it naming ``event``. Returns its digest."""
    registry = ForecastRegistry(home, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, market, event=event)
    return FrozenSplit(home).lock(cutoff, embargo_ms=0)["sha256"]


def withhold(home, client, clock, way):
    """Seal a split that withholds TICKER in one of WAYS."""
    if way == WAYS[0]:
        return seal(home, client, clock)
    if way == WAYS[1]:
        return seal(home, client, clock, market="KXTEST-26DEC-T43")
    digest = seal(home, client, clock, market="TEST", event="TEST")
    save_family_limits(home, 0, [{**LINK, "events": ["kalshi:TEST", "kalshi:KXTEST-26DEC"]}])
    return digest


def ledgers(monkeypatch):
    """Every private replay ledger made from here on."""
    made, real = [], replay.PrivateReplay

    def counted(*args, **kwargs):
        made.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(replay, "PrivateReplay", counted)
    return made


def refused(answer, expected):
    """The route's refusal: watch export's status, code and words, and nothing else, never cached."""
    status, headers, body = answer
    assert headers["cache-control"] == "no-store"
    assert (status, body) == (expected[0], {"error": {"code": expected[1], "message": expected[2]}})


def replays(app, headers, body):
    return call(app, PATH, headers, "POST", json.dumps(body).encode())


@pytest.mark.parametrize("way", WAYS)
def test_a_sealed_split_refuses_every_replay_of_a_withheld_market_before_any_ledger(
    tmp_path, fixture, monkeypatch, way
):
    _, clock, client, _ = fixture
    compared, rerun = request(), request(rerun_index=1)
    withhold(tmp_path, client, clock, way)
    app = _build_app(tmp_path)
    headers = session(app)
    before = _files(tmp_path)
    made = ledgers(monkeypatch)
    # Replay, compare with the saved paper checks, and rerun one decision.
    for body in ({"recording": tape(), "strategy": exact()}, compared, rerun):
        refused(replays(app, headers, body), WITHHELD)
    # The streamed import refuses before its first observation, so the answer keeps its own status.
    assert upload(app, headers, small()) == (409, {"error": {"code": WITHHELD[1], "message": WITHHELD[2]}})
    assert made == [] and _files(tmp_path) == before


@pytest.mark.parametrize("way", WAYS)
def test_a_sealed_split_refuses_to_export_or_verify_an_event_experiment_of_a_withheld_market(
    tmp_path, fixture, monkeypatch, way
):
    _, clock, client, _ = fixture
    producer, sender = workstation(tmp_path / "producer")
    made = experiment(producer, sender, "export", FILES)[2]
    withhold(tmp_path, client, clock, way)
    app, headers = workstation(tmp_path)
    before = _files(tmp_path)
    ledger = ledgers(monkeypatch)
    message = WITHHELD[2].rstrip(".")
    assert experiment(app, headers, "export", FILES)[::2] == (
        409,
        {"error": {"code": "experiment_refused", "message": f"{message}, so no draft was made."}},
    )
    status, _, checked = experiment(app, headers, "verify", {"document": made["document"], **ATTACHED})
    assert status == 200 and checked["result"] == {
        "status": "refused",
        "group": None,
        "index": None,
        "expected": None,
        "actual": None,
        "reason": "forecast_withheld",
        "message": f"{message}, so it was not verified.",
    }
    assert ledger == [] and _files(tmp_path) == before


def refused_unread(app, headers, document):
    """Each route's refusal while the forecast records cannot be read."""
    refused(replays(app, headers, {"recording": tape(), "strategy": exact()}), UNAVAILABLE)
    message = UNAVAILABLE[2].rstrip(".")
    assert experiment(app, headers, "export", FILES)[::2] == (
        409,
        {"error": {"code": "experiment_refused", "message": f"{message}, so no draft was made."}},
    )
    result = experiment(app, headers, "verify", {"document": document, **ATTACHED})[2]["result"]
    assert (result["status"], result["reason"], result["message"]) == (
        "refused",
        "forecasts_unavailable",
        f"{message}, so it was not verified.",
    )


def test_a_damaged_holdout_record_refuses_a_replay_and_an_event_experiment(tmp_path, fixture):
    _, clock, client, _ = fixture
    producer, sender = workstation(tmp_path / "producer")
    made = experiment(producer, sender, "export", FILES)[2]
    seal(tmp_path, client, clock, market="TEST", event="TEST")
    app, headers = workstation(tmp_path)
    assert replays(app, headers, {"recording": tape(), "strategy": exact()})[0] == 200
    damage(tmp_path, "UPDATE forecast_holdout_v1 SET digest='0'")
    refused_unread(app, headers, made["document"])


@pytest.mark.parametrize("split", ["sealed", "revealed", "never sealed"])
def test_a_family_link_that_cannot_be_read_refuses_a_replay_only_while_the_split_is_sealed(tmp_path, fixture, split):
    _, clock, client, _ = fixture
    plain, plain_headers = workstation(tmp_path / "plain")
    expected = replays(plain, plain_headers, {"recording": tape(), "strategy": exact()})
    made = experiment(plain, plain_headers, "export", FILES)[2]
    # A link between two other events, so only a link that cannot be read could withhold TICKER.
    revision = save_family_limits(tmp_path, 0, [LINK])
    if split != "never sealed":
        digest = seal(tmp_path, client, clock, market="TEST", event="TEST")
        if split == "revealed":
            FrozenSplit(tmp_path).reveal(digest)
    damage(tmp_path, f"UPDATE ledger SET payload='{{' WHERE id={revision}")
    app, headers = workstation(tmp_path)
    if split == "sealed":
        refused_unread(app, headers, made["document"])
        return
    assert replays(app, headers, {"recording": tape(), "strategy": exact()})[::2] == expected[::2]
    assert experiment(app, headers, "export", FILES)[2] == made


def test_with_no_split_sealed_or_once_it_is_revealed_a_replay_and_its_draft_keep_their_bytes(tmp_path, fixture):
    _, clock, client, _ = fixture
    plain, plain_headers = workstation(tmp_path / "plain")
    expected = replays(plain, plain_headers, {"recording": tape(), "strategy": exact()})
    draft = experiment(plain, plain_headers, "export", FILES)[2]
    assert expected[0] == 200 and expected[2]["events"][-1]["status"] == "settled"
    # Another home whose sealed split withholds nothing this recording names replays it as before.
    seal(tmp_path / "other", client, clock, market="TEST", event="TEST")
    other, other_headers = workstation(tmp_path / "other")
    assert replays(other, other_headers, {"recording": tape(), "strategy": exact()})[::2] == expected[::2]
    digest = seal(tmp_path, client, clock)
    app, headers = workstation(tmp_path)
    assert replays(app, headers, {"recording": tape(), "strategy": exact()})[0] == 409
    FrozenSplit(tmp_path).reveal(digest)
    assert replays(app, headers, {"recording": tape(), "strategy": exact()})[::2] == expected[::2]
    assert upload(app, headers, small()) == expected[::2]
    assert experiment(app, headers, "export", FILES)[2] == draft
    checked = experiment(app, headers, "verify", {"document": draft["document"], **ATTACHED})[2]
    assert checked["result"]["status"] == "verified"


def test_a_paper_run_on_a_withheld_market_still_ticks_settles_and_shows_its_history(tmp_path, fixture):
    _, clock, client, _ = fixture
    seal(tmp_path, client, clock, market="KXTEST-26DEC-T43")
    sealed = paper(tmp_path)
    plain = paper(tmp_path / "plain")
    assert [row["status"] for row in decisions(sealed)] == ["waiting", "filled", "settled"]
    assert decisions(sealed) == decisions(plain) and sealed.detail("example") == plain.detail("example")
    path = "/api/v1/prediction-paper/runs/example"
    other = _build_app(tmp_path / "plain")
    app = _build_app(tmp_path)
    headers = session(app)
    shown = call(app, path, headers)
    assert shown[0] == 200 and shown[::2] == call(other, path, session(other))[::2]
    # Only the replay of its recording is refused, as for any withheld market.
    refused(replays(app, headers, request()), WITHHELD)
