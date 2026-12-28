"""The loss check after a paper close against other actors on the same locks.

The close holds its venue's tick lock throughout, as the tick does; nothing
waits for that lock. Only after the sale does the close wait, within each
lock's bound and one at a time, for the observed-marks lock and then the
entry lock, and it reads nothing over the network under either. Real
threads take the real file locks here.
"""

import contextlib
import functools
import json
import threading

import pytest

from krellbot import config, run, tls
from krellbot.application import global_loss, live_gate
from tests import test_expanded_scheduled as public
from tests import test_post_close_loss_freeze as post

workstation = public.workstation
pytestmark = pytest.mark.usefixtures("fresh_keyring")

VENUE = "hollaex"


def _fills(home):
    return len(json.loads((home / "run" / f"paper-{VENUE}.json").read_bytes())["recent_fills"])


def _holding(home, filename, *, until):
    """Hold a home file lock in another thread until ``until`` is set; returns once it is held."""
    holding = threading.Event()

    def hold():
        with config.home_file_lock(home, filename) as acquired:
            if acquired:
                holding.set()
                until.wait(30)

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    assert holding.wait(10)
    return thread


def test_a_busy_entry_lock_reports_the_check_pending_and_the_next_entry_freezes(home, workstation, monkeypatch):
    pair, unit, _limit = post.bought_near_the_limit(home, workstation, monkeypatch, VENUE)
    generation = live_gate.freeze_state(home).generation
    monkeypatch.setattr(live_gate, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.2))
    done = threading.Event()
    holder = _holding(home, live_gate._ENTRY_LOCK, until=done)
    try:
        result = post.close(workstation, VENUE, pair)
        held_while_busy = live_gate.freeze_state(home).engaged
    finally:
        done.set()
        holder.join(10)

    assert (result["ok"], result["code"], result["effect"]) == (True, "position_closed", "changed")
    assert result["message"] == post.CLOSED + post.PENDING
    assert not held_while_busy
    post.one_sale(home, VENUE)
    assert global_loss.report(home)["usage"][unit]["state"] == "breach"
    with live_gate.entry_decision(home, generation) as allowed:
        assert not allowed
    frozen = live_gate.freeze_state(home)
    assert frozen.engaged and frozen.generation == generation + 1
    assert live_gate.kill_state(home).reason == "paper_loss_breach"


def test_the_check_waits_for_the_entry_lock_only_after_the_sale(home, workstation, monkeypatch, capsys):
    pair, _unit, _limit = post.bought_near_the_limit(home, workstation, monkeypatch, VENUE)
    generation = live_gate.freeze_state(home).generation
    real = live_gate.home_file_lock
    holding, waiting, release, released = threading.Event(), threading.Event(), threading.Event(), threading.Event()
    requests, seen = [], {}

    @contextlib.contextmanager
    def watched(lock_home, filename, **kwargs):
        if filename != live_gate._ENTRY_LOCK or threading.current_thread().name == "entry-holder":
            with real(lock_home, filename, **kwargs) as acquired:
                yield acquired
            return
        requests.append(_fills(home))
        waiting.set()
        # A longer bound than the default 5 seconds, so a slow machine cannot turn the wait into a timeout.
        with real(lock_home, filename, **{**kwargs, "timeout": 30}) as acquired:
            seen["acquired_after_release"] = acquired and released.is_set()
            yield acquired

    monkeypatch.setattr(live_gate, "home_file_lock", watched)

    def hold():
        with live_gate.entry_lock(home) as acquired:
            seen["holder"] = acquired
            holding.set()
            seen["close_waited"] = waiting.wait(30)
            # A tick on the same venue meanwhile finds the close's tick lock and
            # returns at once: nothing that holds the entry lock waits for it.
            seen["tick"] = run.tick(venue=VENUE, venue_obj=None, reader=None, home=home)
            seen["close_still_waiting"] = "result" not in outcome
            release.wait(30)
            released.set()

    outcome = {}
    holder = threading.Thread(target=hold, name="entry-holder", daemon=True)
    holder.start()
    assert holding.wait(10)
    closer = threading.Thread(target=lambda: outcome.update(result=post.close(workstation, VENUE, pair)), daemon=True)
    closer.start()
    assert waiting.wait(30)
    while "close_still_waiting" not in seen and holder.is_alive():
        holder.join(0.05)
    release.set()
    holder.join(30)
    closer.join(30)

    assert seen == {
        "holder": True,
        "close_waited": True,
        "tick": 0,
        "close_still_waiting": True,
        "acquired_after_release": True,
    }
    assert requests == [2]  # one wait, once the buy and the sale were both in the wallet
    assert "another tick running" in capsys.readouterr().out
    result = outcome["result"]
    assert (result["ok"], result["code"], result["message"]) == (True, "position_closed", post.CLOSED + post.HELD)
    frozen = live_gate.freeze_state(home)
    assert frozen.engaged and frozen.generation == generation + 1


def test_the_close_reads_the_network_with_no_loss_lock_held(home, workstation, monkeypatch):
    pair, _unit, _limit = post.bought_near_the_limit(home, workstation, monkeypatch, VENUE)
    fake = tls.urlopen
    probes = []

    def probe(request, timeout):
        for filename in (live_gate._ENTRY_LOCK, ".observed-marks.lock"):
            with config.home_file_lock(home, filename, timeout=0) as free:
                probes.append(free)
        return fake(request, timeout)

    monkeypatch.setattr(tls, "urlopen", probe)

    result = post.close(workstation, VENUE, pair)

    assert result["message"] == post.CLOSED + post.HELD
    assert probes and all(probes)


def test_a_busy_mark_lock_leaves_the_last_mark_to_age_out_as_the_tick_does(home, workstation, monkeypatch):
    from tests import test_hyperliquid_spot_candles as source

    pair, _unit, _limit = post.bought_near_the_limit(home, workstation, monkeypatch, VENUE)
    later = public.NOW + public.TF_MS["1h"]
    monkeypatch.setattr(public, "NOW", later)
    monkeypatch.setattr(source, "NOW", later)
    public.wire(monkeypatch, "1h")
    monkeypatch.setattr(global_loss, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.2))
    marks = sorted((home / "run" / "observed-marks-v1").iterdir())
    before = [path.read_bytes() for path in marks]
    done = threading.Event()
    holder = _holding(home, ".observed-marks.lock", until=done)
    try:
        result = post.close(workstation, VENUE, pair)
    finally:
        done.set()
        holder.join(10)

    assert (result["ok"], result["code"], result["message"]) == (True, "position_closed", post.CLOSED + post.HELD)
    post.one_sale(home, VENUE)
    # The close's newer bar was not saved, so the hour-old mark is stale by the policy's age.
    assert sorted((home / "run" / "observed-marks-v1").iterdir()) == marks
    assert [path.read_bytes() for path in marks] == before
    assert live_gate.kill_state(home).reason == "paper_loss_stale"
