"""A forward paper account is read back only as written, replaced whole under the freeze lock, and never reset."""

import os
import threading
from contextlib import contextmanager
from decimal import Decimal

import pytest

from krellbot.application import forward, global_loss, live_gate
from krellbot.application.exposure import paper_exposure
from krellbot.execution import grid
from krellbot.storage import home_backup
from tests.test_forward_grid import H, Session, pack, recording, sides

LIMIT = {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 7200}


def _file(session):
    return session.home / "run" / "forward-v1" / f"{session.id}.json"


def _bytes(path):
    return path.read_bytes() if path.is_file() and not path.is_symlink() else None


def _holding(home, monkeypatch, share=None, tape=None, label=None):
    """A running account that bought at bar 3, on its own revision."""
    label = label or ("Second grid" if share else "First grid")
    session = Session(home, monkeypatch, {**pack(), "label": label}, tape, share=share)
    session.start()
    session.tick(3)
    return session


def _damage(case, path, monkeypatch, tmp_path, intact):
    data = path.read_bytes()
    head, body = data.split(b"\n")[:2]
    if case == "truncated":
        path.write_bytes(data[:-10])
    elif case == "empty":
        path.write_bytes(b"")
    elif case == "head line only":
        path.write_bytes(head + b"\n")
    elif case == "foreign JSON":
        path.write_bytes(b'{"hello": "world"}\n')
    elif case == "one JSON document":
        path.write_bytes(body + b"\n")
    elif case == "head edited":
        path.write_bytes(data.replace(b'"cash":"', b'"cash":"1', 1))
    elif case == "bytes appended":
        path.write_bytes(data + b"\n")
    elif case == "oversized":
        assert len(data) > intact.stat().st_size
        monkeypatch.setattr(forward, "MAX_FILE_BYTES", intact.stat().st_size)
    elif case == "a folder":
        path.unlink()
        path.mkdir()
    elif case == "a link":
        copy = tmp_path / "copy.json"
        copy.write_bytes(data)
        path.unlink()
        try:
            os.symlink(copy, path)
        except (OSError, NotImplementedError):
            pytest.skip("this system cannot make a link")


@pytest.mark.parametrize(
    "case",
    [
        "truncated",
        "empty",
        "head line only",
        "foreign JSON",
        "one JSON document",
        "head edited",
        "bytes appended",
        "oversized",
        "a folder",
        "a link",
    ],
)
def test_a_damaged_account_is_unknown_to_risk_refused_by_every_command_and_never_rewritten(
    home, monkeypatch, tmp_path, case
):
    damaged = _holding(home, monkeypatch, label="First grid, the larger file")
    intact = _holding(home, monkeypatch, share=damaged)
    _damage(case, _file(damaged), monkeypatch, tmp_path, _file(intact))
    before = _bytes(_file(damaged))
    exposure = paper_exposure(home)
    assert exposure["sources"] == {"spot": "available", "events": "available", "forward": "unavailable"}
    assert [pool["pool_id"] for pool in exposure["pools"]] == ["forward:grid:" + intact.id]
    global_loss.save(home, LIMIT)
    assert global_loss.report(home)["usage"]["USD"] == {"state": "unknown", "loss": None}
    damaged.now = 5 * H
    for command in (
        {"action": "read"},
        {"action": "advance", "receipt": damaged.receipt, "observation": damaged.sample(4)},
        {"action": "close", "receipt": damaged.receipt},
    ):
        assert damaged.code(command, 500) == "forward_account_unreadable"
    assert damaged.code({"action": "start", "observation": damaged.sample(4, True)}, 409) == "forward_account_exists"
    assert _bytes(_file(damaged)) == before
    assert os.path.lexists(_file(damaged))


def test_paper_risk_reads_the_head_alone_and_a_command_checks_the_whole_file(home, monkeypatch):
    s = _holding(home, monkeypatch)
    data = _file(s).read_bytes()
    cut = data.index(b"\n")
    # Same length, so only a full check sees it.
    _file(s).write_bytes(data[:cut] + data[cut:].replace(b'"volume":"30"', b'"volume":"31"', 1))
    assert paper_exposure(home)["sources"]["forward"] == "available"
    assert s.code({"action": "read"}, 500) == "forward_account_unreadable"


def test_a_head_that_prices_the_account_differently_from_its_bars_is_refused_on_read(home, monkeypatch):
    s = _holding(home, monkeypatch)
    head, body = forward._load(home, s.id)
    _file(s).write_bytes(forward._encode(s.id, body, {**head["pool"], "cash": "1"})[1])
    assert [pool["cash"] for pool in paper_exposure(home)["pools"]] == ["1"]  # Paper risk reads the head alone.
    assert s.code({"action": "read"}, 409) == "forward_replay_changed"


def test_files_beside_the_accounts_that_are_not_named_as_accounts_are_ignored(home):
    root = home / "run" / "forward-v1"
    root.mkdir(parents=True)
    for name in ("README.txt", "a" * 64 + ".json.tmp", "a" * 64 + ".1f2e.tmp", "A" * 64 + ".json", ".DS_Store"):
        (root / name).write_bytes(b"not an account")
    assert paper_exposure(home) == {
        "schema_version": "1",
        "mode": "paper",
        "sources": {"spot": "available", "events": "available"},
        "pools": [],
    }


def test_a_home_without_forward_accounts_reads_exactly_as_before(home):
    expected = {"schema_version": "1", "mode": "paper", "sources": {"spot": "available", "events": "available"}}
    assert paper_exposure(home) == {**expected, "pools": []}
    (home / "run" / "forward-v1").mkdir(parents=True)
    assert paper_exposure(home) == {**expected, "pools": []}
    global_loss.save(home, LIMIT)
    assert global_loss.report(home)["usage"] == {"USD": {"state": "clear", "loss": "0"}}


def test_two_tabs_sending_one_receipt_change_the_account_once(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.now = 4 * H
    step = {"action": "advance", "receipt": s.receipt, "observation": s.sample(3)}
    original = live_gate.entry_lock
    first = []

    @contextmanager
    def racing(at):
        if not first:  # The other tab commits the same step first.
            first.append(None)
            first.append(s.post(step))
        with original(at) as acquired:
            yield acquired

    monkeypatch.setattr(live_gate, "entry_lock", racing)
    assert s.code(step, 409) == "forward_receipt_stale"
    assert s.post({"action": "read"}) == first[1]
    assert sides(first[1]) == [(3, "buy", "limit")]


def test_two_starts_for_one_revision_open_one_account(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.drafts.validate(s.id)
    s.now = 3 * H
    command = {"action": "start", "observation": s.sample(3, True)}
    original = live_gate.entry_lock
    first = []

    @contextmanager
    def racing(at):
        if not first:  # The other tab's start passed the same early check and saves first.
            first.append(None)
            first.append(s.post(command))
        with original(at) as acquired:
            yield acquired

    monkeypatch.setattr(live_gate, "entry_lock", racing)
    assert s.code(command, 409) == "forward_account_exists"
    assert s.post({"action": "read"}) == first[1]
    assert os.listdir(_file(s).parent) == [_file(s).name]


def test_a_replay_that_holds_no_lock_never_holds_up_another_account_or_the_freeze(home, monkeypatch):
    s = _holding(home, monkeypatch)
    other = _holding(home, monkeypatch, share=s)
    original = forward._run
    seen = []

    def run(*args):
        if not seen:
            seen.append(None)
            seen.append(other.post({"action": "read"})["receipt"])
            taken = []

            def freeze_writer():
                with live_gate.entry_lock(home) as acquired:
                    taken.append(acquired)

            writer = threading.Thread(target=freeze_writer)
            writer.start()
            writer.join(30)
            seen.append(taken)
        return original(*args)

    monkeypatch.setattr(forward, "_run", run)
    s.tick(4)
    assert seen == [None, other.receipt, [True]]


def test_a_restored_home_keeps_its_older_account_and_catches_up_on_sales_only(home, monkeypatch, tmp_path):
    s = _holding(home, monkeypatch)
    archive = tmp_path / "home.tar.gz"
    home_backup.create(home, archive, now=1)
    saved = s.receipt
    s.tick(4)
    s.tick(5)
    restored = tmp_path / "restored"
    home_backup.restore(archive, restored)
    r = Session(restored, monkeypatch, {**pack(), "label": "First grid"})
    assert live_gate.freeze_state(restored).engaged
    assert r.post({"action": "read"})["receipt"] == saved
    r.now = 7 * H
    stale = {"action": "advance", "receipt": s.receipt, "observation": r.sample(4)}
    assert r.code(stale, 409) == "forward_receipt_stale"
    late = r.step(4)
    assert late["blocked"] and sides(late) == [(3, "buy", "limit")]
    assert sides(r.step(5))[-1] == (5, "sell", "limit")


def test_a_deleted_or_edited_draft_does_not_change_a_running_account(home, monkeypatch):
    s = _holding(home, monkeypatch)
    saved = s.drafts.revision_path(s.id)
    forged = {**pack(), "label": "First grid"}
    forged["execution"]["grid"]["sell_limits"][0] = "15"
    saved.write_text(str(forged))
    assert sides(s.tick(4)) == [(3, "buy", "limit"), (4, "buy", "limit")]
    for path in saved.parent.glob(s.id + "*"):
        path.unlink()
    assert sides(s.tick(5))[-2:] == [(5, "sell", "limit"), (5, "sell", "limit")]


def test_a_build_that_replays_old_bars_differently_is_refused_and_leaves_the_account(home, monkeypatch):
    s = _holding(home, monkeypatch)
    before = _file(s).read_bytes()
    original = grid.replay_grid

    def drifted(*args, **kwargs):
        result = original(*args, **kwargs)
        for fill in result["fills"]:
            fill["price"] = "9.99"
        return result

    monkeypatch.setattr(grid, "replay_grid", drifted)
    s.now = 5 * H
    for command in (
        {"action": "read"},
        {"action": "advance", "receipt": s.receipt, "observation": s.sample(4)},
        {"action": "close", "receipt": s.receipt},
    ):
        assert s.code(command, 409) == "forward_replay_changed"
    assert _file(s).read_bytes() == before
    assert paper_exposure(home)["sources"]["forward"] == "available"


def test_submitted_closes_never_reach_the_shared_marks_or_offset_another_accounts_loss(home, monkeypatch):
    gain = _holding(home, monkeypatch)
    falling = recording()
    falling["frames"][4]["close"] = "8"
    loss = _holding(home, monkeypatch, share=gain, tape=falling)
    gain.tick(4)
    loss.step(4)
    global_loss.record_mark(home, "kraken", "SUIUSD", "spot", Decimal(100), 5 * H)
    gain_pool, loss_pool = (session.pool() for session in (gain, loss))
    assert gain_pool["positions"][0]["valuation"]["price"] == "11"
    assert Decimal(gain_pool["valuation"]["net_after_fees"]) == 19
    assert Decimal(loss_pool["valuation"]["net_after_fees"]) == -8
    global_loss.save(home, LIMIT)
    usage = global_loss.report(home)["usage"]["USD"]
    assert usage["state"] == "clear" and Decimal(usage["loss"]) == 8
