"""A paper run cannot inherit another run's decisions in the second it starts."""

import json
import os
import time

import pytest

from krellbot import cli, config, journal, run
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from krellbot.storage import paper_tick_evidence
from tests.test_ns06_api import _build_app
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    J10_ROWS,
    _arm_eth,
    _get,
    _journal,
    _session,
    _store_dataset,
    _tick,
    _tick_engine,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")
MARKET = {"venue": "coinbase", "pair": "ETH-USD"}
URL = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD"


def rearm(home):
    assert PaperService(home).disarm(**MARKET).ok
    return _arm_eth(home)


@pytest.fixture
def frozen_arm(home, monkeypatch):
    stamp = int(time.time())
    monkeypatch.setattr(run, "_now_seconds", lambda: stamp)
    monkeypatch.setattr(cli, "_now_seconds_tick", lambda: stamp)
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    return arm


DEFAULT_PAGE = ComparisonPage(0, 24)


def read(home, page=DEFAULT_PAGE):
    return project_replay_compare(home, **MARKET, page=page)


def run_record(home, tick):
    return home / "evidence" / "paper-ticks-v2" / (paper_tick_evidence.key_of(tick) + ".json")


def unnumber(home):
    """The armed run as a build before arm numbers saved it."""
    path = config.config_path(home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["armed"][0].pop("arm_id")
    path.write_text(json.dumps(raw), encoding="utf-8")
    (armed,) = config.load_config(home).armed
    assert armed.arm_id is None
    return armed


def test_real_refusal_belongs_only_to_the_original_numbered_arm(home, frozen_arm):
    assert PaperService(home).pause_entries(**MARKET).ok
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:5])
    old = read(home)
    assert old["comparison"]["refusals"]["items"][0]["code"] == "entries_paused"
    current = rearm(home)
    assert current.armed_at_ts == frozen_arm.armed_at_ts
    assert current.arm_id != frozen_arm.arm_id
    assert current.pack_sha256 == frozen_arm.pack_sha256
    for answer in (read(home), read(home, None)):
        assert (answer["unavailable"]["code"], answer["window"]) == ("no_ticks_since_arm", None)
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:6])
    new = read(home)
    assert new["window"]["paper_ticks"] == 1
    assert new["bar_count"] == 1
    assert new["comparison"]["refusals"]["items"] == []
    assert new["comparison"]["run_sha256"] != old["comparison"]["run_sha256"]
    assert "arm_id" not in json.dumps(new)
    assert "arm_id" not in json.dumps(journal.read_records_lenient(home))


def test_three_runs_in_one_second_each_read_only_their_own_ticks(home, frozen_arm):
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:5])
    second = rearm(home)
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:6])
    middle = read(home)
    third = rearm(home)
    assert frozen_arm.armed_at_ts == second.armed_at_ts == third.armed_at_ts
    assert len({frozen_arm.arm_id, second.arm_id, third.arm_id}) == 3
    assert read(home)["unavailable"]["code"] == "no_ticks_since_arm"
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:7])
    last = read(home)
    assert [middle["window"]["paper_ticks"], last["window"]["paper_ticks"]] == [1, 1]
    assert [bar["bar_ts"] for bar in middle["bars"]] != [bar["bar_ts"] for bar in last["bars"]]
    assert middle["comparison"]["run_sha256"] != last["comparison"]["run_sha256"]
    assert all(bar["reason_code"] != "run_identity_unknown" for bar in middle["bars"] + last["bars"])


@pytest.mark.parametrize("source", ["missing", "legacy", "tampered"])
def test_unbound_boundary_is_unknown_but_a_later_legacy_decision_survives(home, frozen_arm, source):
    current = rearm(home)
    boundary = _tick(frozen_arm, 4, "entry", intent_refused="daily_loss_limit")
    boundary["ts"] = current.armed_at_ts
    later = _tick(current, 5, "entry", intent_refused="order_minimum_not_met")
    _journal(home, boundary, later)
    if source != "missing":
        options = {} if source == "legacy" else {"arm_id": frozen_arm.arm_id}
        paper_tick_evidence.save(home, boundary, current.pack_sha256, reference="100", blocked=False, **options)
    if source == "tampered":
        path = run_record(home, boundary)
        envelope = json.loads(path.read_bytes())
        envelope["body"]["arm_id"] = current.arm_id
        path.write_text(json.dumps(envelope), encoding="utf-8")
    result = read(home)
    first, second = result["bars"]
    assert first["class"] == "unknown"
    assert first["reason_code"] == "run_identity_unknown"
    assert not any(m["source"] == "paper" for m in first["markers"])
    assert first["paper"] is None
    assert first["attribution"]["data"] == "unknown"
    assert "daily_loss_limit" not in json.dumps(result)
    assert second["reason_code"] == "positions_differ"
    assert [m["action"] for m in second["markers"] if m["kind"] == "refusal"] == ["order_minimum_not_met"]
    assert [item["code"] for item in result["comparison"]["refusals"]["items"]] == ["order_minimum_not_met"]


def test_delayed_earlier_tick_and_different_pack_are_excluded_by_verified_evidence(home, frozen_arm):
    current = rearm(home)
    old = _tick(frozen_arm, 4, "entry", entries_paused=True)
    other = _tick(current, 5, "entry", intent_refused="order_minimum_not_met")
    _journal(home, old, other)
    paper_tick_evidence.save(home, old, current.pack_sha256, arm_id=frozen_arm.arm_id, blocked=False, reference=None)
    paper_tick_evidence.save(home, other, "a" * 64, blocked=False, reference=None)
    assert read(home)["unavailable"]["code"] == "no_ticks_since_arm"


def test_a_clock_set_back_leaves_unbound_ticks_unknown_until_the_earlier_runs_last_tick(home, frozen_arm):
    old = [{**_tick(frozen_arm, index, "warmup"), "ts": frozen_arm.armed_at_ts + 100 + index} for index in (2, 3)]
    _journal(home, *old)
    for tick in old:
        paper_tick_evidence.save(
            home, tick, frozen_arm.pack_sha256, arm_id=frozen_arm.arm_id, blocked=False, reference=None
        )
    current = rearm(home)
    before, verified, after = (
        {**_tick(current, 4, "entry"), "ts": current.armed_at_ts + 50},
        {**_tick(current, 5, "entry"), "ts": current.armed_at_ts + 60},
        {**_tick(current, 6, "entry"), "ts": current.armed_at_ts + 200},
    )
    _journal(home, before, verified, after)
    paper_tick_evidence.save(home, verified, current.pack_sha256, arm_id=current.arm_id, blocked=False, reference=None)
    result = read(home)
    assert result["window"]["paper_ticks"] == 3
    rows = {bar["bar_ts"]: bar for bar in result["bars"]}
    assert set(rows) == {before["bar_ts"], verified["bar_ts"], after["bar_ts"]}
    assert rows[before["bar_ts"]]["reason_code"] == "run_identity_unknown"
    assert rows[before["bar_ts"]]["paper"] is None
    assert rows[verified["bar_ts"]]["paper"] is not None
    assert rows[after["bar_ts"]]["paper"] is not None


@pytest.mark.parametrize("numbered", [True, False], ids=["first-numbered", "unnumbered"])
@pytest.mark.parametrize("earlier", [True, False], ids=["earlier-run", "no-earlier-run"])
def test_a_boundary_tick_without_a_run_record_is_unknown_only_after_an_earlier_run(home, frozen_arm, numbered, earlier):
    armed = frozen_arm if numbered else unnumber(home)
    assert armed.arm_id in ("1", None)
    boundary = {**_tick(armed, 4, "entry", intent_refused="daily_loss_limit"), "ts": armed.armed_at_ts}
    records = [boundary, _tick(armed, 5, "entry", intent_refused="order_minimum_not_met")]
    if earlier:
        records.insert(0, {**_tick(armed, 0, "warmup"), "ts": armed.armed_at_ts - 3600})
    _journal(home, *records)
    first, second = read(home)["bars"]
    assert first["bar_ts"] == boundary["bar_ts"]
    if earlier:
        assert (first["reason_code"], first["paper"]) == ("run_identity_unknown", None)
    else:
        assert first["paper"]["signal"] == "entry" and first["reason_code"] != "run_identity_unknown"
    assert second["paper"] is not None


# Whole records that name no valid run of the tick: another version, a number with a leading zero, a pack
# digest in capitals, another tick's key.
WRONG = {"other_version": (3, {}), "bad_number": (2, {"arm_id": "02"}), "bad_pack": (2, {"pack": "A" * 64})}
WRONG["other_tick"] = (2, {"tick": "0" * 64})


@pytest.mark.parametrize("damage", ["cut", "oversized", "pipe", *WRONG])
def test_a_damaged_run_record_proves_nothing_and_is_never_waited_on(home, frozen_arm, damage):
    current = rearm(home)
    boundary = {**_tick(current, 4, "entry"), "ts": current.armed_at_ts}
    _journal(home, boundary)
    paper_tick_evidence.save(home, boundary, current.pack_sha256, arm_id=current.arm_id, blocked=False, reference=None)
    path = run_record(home, boundary)
    assert read(home)["bars"][0]["paper"] is not None
    if damage == "cut":
        path.write_bytes(path.read_bytes()[:-9])
    elif damage == "oversized":
        path.write_bytes(path.read_bytes().rstrip(b"}") + b',"pad":"' + b"0" * 4096 + b'"}')
    elif damage == "pipe":
        if not hasattr(os, "mkfifo"):
            pytest.skip("this platform has no FIFOs")
        path.unlink()
        os.mkfifo(path)
    else:
        version, changes = WRONG[damage]
        body = {**json.loads(path.read_bytes())["body"], **changes}
        path.write_text(json.dumps({"version": version, "body": body, "sha256": paper_tick_evidence._digest(body)}))
    assert paper_tick_evidence.owner(home, boundary) == (current.pack_sha256, None)
    (bar,) = read(home)["bars"]
    assert (bar["reason_code"], bar["paper"]) == ("run_identity_unknown", None)


def test_a_run_record_that_cannot_be_written_never_holds_a_tick(home, frozen_arm):
    blocked = home / "evidence" / "paper-ticks-v2"
    blocked.parent.mkdir(parents=True, exist_ok=True)
    blocked.write_text("not a directory", encoding="utf-8")
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:5])
    (tick,) = [record for record in journal.read_records_lenient(home) if record["kind"] == "tick"]
    assert paper_tick_evidence.read(home, tick, frozen_arm.pack_sha256)["reconcile_blocked"] is False
    assert paper_tick_evidence.owner(home, tick) == (frozen_arm.pack_sha256, None)
    (bar,) = read(home)["bars"]
    assert bar["paper"] is not None and bar["reason_code"] != "run_identity_unknown"


def test_a_numbered_run_keeps_its_version_1_record_byte_for_byte_beside_version_2(home, tmp_path):
    armed = _arm_eth(home)
    tick = _tick(armed, 4, "entry")
    unnumbered = tmp_path / "unnumbered"
    for target, arm_id in ((home, "7"), (unnumbered, None)):
        paper_tick_evidence.save(target, tick, armed.pack_sha256, arm_id=arm_id, blocked=False, reference="3048.51")
    key = paper_tick_evidence.key_of(tick)
    first = (home / "evidence" / "paper-ticks-v1" / (key + ".json")).read_bytes()
    assert first == (unnumbered / "evidence" / "paper-ticks-v1" / (key + ".json")).read_bytes()
    assert json.loads(first)["version"] == 1 and "arm_id" not in json.loads(first)["body"]
    assert not (unnumbered / "evidence" / "paper-ticks-v2").exists()
    item = json.loads(run_record(home, tick).read_bytes())
    assert item["version"] == 2 and item["body"] == {"tick": key, "pack": armed.pack_sha256, "arm_id": "7"}
    expected = {"reconcile_blocked": False, "modeled_px": "3048.51"}
    assert paper_tick_evidence.read(home, tick, armed.pack_sha256) == expected
    assert paper_tick_evidence.read(unnumbered, tick, armed.pack_sha256) == expected
    assert paper_tick_evidence.owner(home, tick) == (armed.pack_sha256, "7")
    assert paper_tick_evidence.owner(unnumbered, tick) == (armed.pack_sha256, None)


@pytest.mark.parametrize("arm_id", ["", "0", "07", "arm-0", "1" * 21, 7])
def test_only_a_run_number_goes_into_version_2(home, arm_id):
    armed = _arm_eth(home)
    tick = _tick(armed, 4, "entry")
    paper_tick_evidence.save(home, tick, armed.pack_sha256, arm_id=arm_id, blocked=False, reference=None)
    assert paper_tick_evidence.read(home, tick, armed.pack_sha256) == {"reconcile_blocked": False, "modeled_px": None}
    assert not (home / "evidence" / "paper-ticks-v2").exists()


def test_a_number_given_again_after_a_lost_count_names_another_run_in_another_second(home, frozen_arm, monkeypatch):
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:4])
    old = read(home)
    assert PaperService(home).disarm(**MARKET).ok
    (home / config.ARM_COUNT_FILENAME).unlink()
    later = frozen_arm.armed_at_ts + 5
    monkeypatch.setattr(run, "_now_seconds", lambda: later)
    monkeypatch.setattr(cli, "_now_seconds_tick", lambda: later)
    again = _arm_eth(home)
    assert again.arm_id == frozen_arm.arm_id == "1"
    assert read(home)["unavailable"]["code"] == "no_ticks_since_arm"
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:6])
    new = read(home)
    assert new["window"]["paper_ticks"] == 1
    assert new["comparison"]["run_sha256"] != old["comparison"]["run_sha256"]


def test_a_page_or_block_start_from_an_earlier_run_reads_cleanly_with_a_new_run_digest(home, frozen_arm):
    for count in range(5, 11):
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[:count])
    app = _build_app(home)
    session = _session(app)
    status, old = _get(app, URL + "&start=4&limit=2&refusal_start=0", session=session)
    assert status == 200 and len(old["bars"]) == 2
    rearm(home)
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:12])
    status, new = _get(app, URL + "&start=4&limit=2&refusal_start=40", session=session)
    assert status == 200
    assert new["bar_count"] == 1 and new["bars"] == []
    assert new["comparison"]["page"]["start"] == 1
    assert new["comparison"]["refusals"]["items"] == []
    assert new["comparison"]["run_sha256"] != old["comparison"]["run_sha256"]
    status, again = _get(app, URL + "&start=0&limit=2", session=session)
    assert status == 200 and again["comparison"]["run_sha256"] == new["comparison"]["run_sha256"]


def _identical_ticks_from_two_runs(home, monkeypatch, *, current_writes=True):
    """Model a journal collision directly. The scheduler deduplicates a repeated bar."""
    stamp = int(time.time())
    monkeypatch.setattr(run, "_now_seconds", lambda: stamp)
    monkeypatch.setattr(cli, "_now_seconds_tick", lambda: stamp)
    first_arm = _arm_eth(home)
    first = _tick(first_arm, 4, "entry", entries_paused=True)
    first["ts"] = first_arm.armed_at_ts
    _journal(home, first)
    paper_tick_evidence.save(home, first, first_arm.pack_sha256, arm_id=first_arm.arm_id, blocked=False, reference=None)
    assert paper_tick_evidence.owner(home, first)[1] == first_arm.arm_id

    current = rearm(home)
    assert current.arm_id != first_arm.arm_id
    assert current.armed_at_ts == first_arm.armed_at_ts
    second = _tick(current, 4, "entry", entries_paused=True)
    second["ts"] = current.armed_at_ts
    assert json.dumps(first) == json.dumps(second)
    _journal(home, second)
    if current_writes:
        paper_tick_evidence.save(
            home, second, current.pack_sha256, arm_id=current.arm_id, blocked=False, reference=None
        )
    writer = current if current_writes else first_arm
    assert paper_tick_evidence.owner(home, first)[1] == writer.arm_id


@pytest.mark.parametrize("current_writes", [True, False], ids=["record-names-this-run", "record-names-the-earlier-run"])
def test_identical_refusals_from_two_arms_cannot_borrow_the_last_sidecar(home, monkeypatch, current_writes):
    _identical_ticks_from_two_runs(home, monkeypatch, current_writes=current_writes)
    _store_dataset(home, J10_ROWS)
    result = read(home)
    assert result["window"]["paper_ticks"] == 2
    (bar,) = result["bars"]
    assert bar["class"] == "unknown" and bar["reason_code"] == "duplicate_ticks"
    assert bar["attribution"]["data"] == "unknown"
    assert not any(m["source"] == "paper" for m in bar["markers"])
    assert not result["comparison"]["refusals"]["items"]
    assert "entries_paused" not in json.dumps(result)
