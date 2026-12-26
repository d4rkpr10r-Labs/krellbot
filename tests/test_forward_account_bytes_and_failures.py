"""A grid account keeps its exact bytes, and a failure while saving or valuing it answers only what was saved."""

import hashlib
import json
import logging
import os

import pytest

from krellbot.application import forward, global_loss, live_gate
from krellbot.application.exposure import paper_exposure
from tests.test_forward_grid import H, Session

LIMIT = {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 7200}


def _file(session):
    return session.home / "run" / "forward-v1" / f"{session.id}.json"


def _fail_renames_onto(session, monkeypatch, error, which):
    """Make the ``which``-th rename onto the account file, counting from 1, raise ``error``."""
    replace, onto = os.replace, []

    def renamed(source, target, *args, **kwargs):
        if os.path.basename(target) == _file(session).name:
            onto.append(None)
            if len(onto) == which:
                raise error
        return replace(source, target, *args, **kwargs)

    monkeypatch.setattr(forward.os, "replace", renamed)


def test_a_grid_account_file_keeps_the_bytes_it_had_before_baskets(home, monkeypatch):
    s = Session(home, monkeypatch)
    saved = []

    def save(row):
        saved.append(hashlib.sha256(_file(s).read_bytes()).hexdigest())
        return row

    save(s.start())
    save(s.tick(3))
    live_gate.engage_kill(home, reason="stop", now=10)
    live_gate.release_kill(home)
    save(s.tick(4))
    save(s.post({"action": "close", "receipt": s.receipt}))
    save(s.tick(5))
    assert s.id == "16f5d7fdcc77d53b8571ce9a40644fff35794d92800277f18d29b68c91cc7de2"
    # Each step's file, as the version that first saved grid accounts wrote it.
    assert saved == [
        "0e9e637c84ad027cdc23b212e47eb05f2c4a8b65f7a2dae4f553699c5c1bfe8a",
        "50b9f0e50b0420445c500b8a0ff703393a9fbb2e636d9552326f618b5d150a67",
        "4f9b70edb70dac740ec341cfd7d3f146dce5d690231a026b281a17e845617d63",
        "af10b405ab671f66484893091e6a39bdbdd0a90783ba47d2ef48f91659944116",
        "c41a28c054d30b30b0d4e84a884342c8971c6673ce1c9673705dffd66ec3d8ac",
    ]
    assert len(_file(s).read_bytes()) == 1958


def test_a_failed_second_rename_answers_with_the_step_it_saved_without_its_buys(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    _fail_renames_onto(s, monkeypatch, OSError("no space left"), 2)
    row = s.tick(3)  # Reads the file back and finds this answer.
    assert row["blocked"] and row["result"]["fills"] == []
    assert forward._load(home, s.id)[1]["frozen_ms"][-1] == 3 * H
    assert os.listdir(_file(s).parent) == [_file(s).name]


def test_a_refused_first_rename_answers_busy_on_windows_and_unwritable_elsewhere(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    before = _file(s).read_bytes()
    _fail_renames_onto(s, monkeypatch, PermissionError("in use"), 1)
    s.now = 4 * H
    busy = os.name == "nt"  # Windows refuses while a reader holds the file open.
    advance = {"action": "advance", "receipt": s.receipt, "observation": s.sample(3)}
    assert s.code(advance, 409 if busy else 500) == ("forward_busy" if busy else "forward_account_unwritable")
    assert _file(s).read_bytes() == before
    assert os.listdir(_file(s).parent) == [_file(s).name]


@pytest.mark.parametrize(("late", "state"), [(0, "fresh"), (1, "stale")])
def test_a_closed_bar_values_the_account_through_the_price_age_and_not_a_millisecond_longer(
    home, monkeypatch, late, state
):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)  # Holds what bar 3 bought, marked at its close.
    global_loss.save(home, LIMIT)
    s.now = 4 * H + 7200 * 1000 + late
    pool = s.pool()
    assert pool["valuation"]["state"] == pool["positions"][0]["valuation"]["state"] == state
    assert pool["positions"][0]["valuation"]["fresh_for_ms"] == 0
    assert global_loss.report(home)["usage"]["USD"]["state"] == ("clear" if late == 0 else "stale")


def test_a_mark_stamped_after_now_is_unknown_and_so_is_every_limit(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    global_loss.save(home, LIMIT)
    s.now = 4 * H - 1  # The clock is set back to before bar 3 closed.
    pool = s.pool()
    assert pool["positions"][0]["valuation"] == {
        "source": "closed_candle",
        "state": "unknown",
        "observed_ms": None,
        "price": None,
        "fresh_for_ms": 0,
    }
    assert pool["valuation"] == {"state": "unknown", "open_value": None, "net_after_fees": None}
    assert global_loss.report(home)["usage"]["USD"] == {"state": "unknown", "loss": None}


@pytest.mark.parametrize("written", ["with spaces", "in another key order"])
def test_a_head_with_the_same_fields_in_other_bytes_is_unreadable(home, monkeypatch, written):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    data = _file(s).read_bytes()
    cut = data.index(b"\n")
    head = json.loads(data[:cut])
    if written == "with spaces":
        line = json.dumps(head, sort_keys=True)
    else:
        line = json.dumps(dict(reversed(head.items())), separators=(",", ":"))
    _file(s).write_bytes(line.encode() + data[cut:])  # The size still matches, so only the bytes differ.
    assert paper_exposure(home)["sources"]["forward"] == "unavailable"
    assert s.code({"action": "read"}, 500) == "forward_account_unreadable"


def test_a_failed_entry_or_loss_check_logs_what_failed_with_its_traceback(home, monkeypatch, caplog):
    s = Session(home, monkeypatch)
    s.start()

    def broken(*args, **kwargs):
        raise KeyError("damaged")

    monkeypatch.setattr(live_gate, "entry_decision", broken)
    monkeypatch.setattr(live_gate, "check_paper_loss", broken)
    with caplog.at_level(logging.WARNING, logger=forward.__name__):
        assert s.tick(3)["blocked"]
    records = [record for record in caplog.records if record.name == forward.__name__]
    assert [record.getMessage() for record in records] == [
        "forward entry check failed: KeyError",
        "paper loss check after a forward step failed: KeyError",
    ]
    assert all(record.exc_info is not None and record.exc_info[0] is KeyError for record in records)
