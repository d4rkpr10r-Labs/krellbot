"""Removing a watch, or recording a new move, waits a moment for a reader that has the move's file open.

Windows refuses to delete or replace a file while another thread or process has it open without delete sharing, which
is how every reader of these files opens them. Here that refusal is faked on every system: the delete or the replace
raises Windows' error a set number of times. Every provider reply is faked too, and no pause is waited out.
"""

import copy
import errno
import json
import os
import pathlib
import threading
import time

import pytest

from krellbot.application import alerts, watch_activity
from krellbot.application.capture import INTERVAL_MS
from krellbot.application.watchlist import change_watchlist, saved_markets
from tests.test_watched_move_needs_two_comparable_public_readings import capture, moves
from tests.test_watched_move_reaches_chat_once import KALSHI_BOOK, MARKETS, Books, save

MARKET = MARKETS["kalshi"]
REMOVE = {"action": "remove", "provider": "kalshi", "market_id": MARKET}
# What Windows answers when a reader has the file open: to a delete, and to a replace.
SHARING_VIOLATION, ACCESS_DENIED = 32, 5
FILES = {"move record": ".json", "events note": ".events", "sends note": ".sends"}


@pytest.fixture
def books(monkeypatch):
    books = Books()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time", lambda: books.ms / 1000)
    monkeypatch.setattr("time.time_ns", lambda: books.ms * 1_000_000)
    return books


def folder(home):
    return home / "run" / "watch-activity"


def suffixes(home):
    return sorted(path.suffix for path in folder(home).iterdir())


def recorded(home, books):
    """Watch the Kalshi market and record its ten-point move, with the note of its events and of a chat send."""
    save(home, "kalshi")
    capture(home, books, "kalshi")
    books.ms += INTERVAL_MS
    books.move("kalshi")
    assert capture(home, books, "kalshi")[1] == 1
    (row,) = alerts.collect(home, now=books.ms // 1000)
    watch_activity.note_sends(home, "kalshi", MARKET, row.first_ts, ["discord"])  # As a chat send notes its start.
    assert suffixes(home) == [".events", ".json", ".sends"]
    return row


def in_use(path, code):
    """The error Python raises on Windows for a file another thread or process has open."""
    error = PermissionError(errno.EACCES, "The file is being used by another process", str(path))
    error.winerror = code  # Python sets it on Windows alone.
    return error


def held_open(monkeypatch, suffix, refusals=None):
    """A reader keeps the market's ``suffix`` file open through ``refusals`` deletes or replaces of it, or for good.

    Returns every delete and replace tried among the moves, in order, as ``(operation, suffix)``.
    """
    tried, refused = [], []
    unlink, replace = pathlib.Path.unlink, os.replace

    def meet(operation, path, code):
        path = pathlib.Path(path)
        if path.parent.name == "watch-activity":
            tried.append((operation, path.suffix))
            if path.suffix == suffix and (refusals is None or len(refused) < refusals):
                refused.append(path)
                raise in_use(path, code)

    def deleting(path, missing_ok=False):
        meet("delete", path, SHARING_VIOLATION)
        return unlink(path, missing_ok=missing_ok)

    def replacing(source, target, **kwargs):
        meet("replace", target, ACCESS_DENIED)
        return replace(source, target, **kwargs)

    monkeypatch.setattr(pathlib.Path, "unlink", deleting)
    monkeypatch.setattr(os, "replace", replacing)
    return tried


def pauses(monkeypatch):
    """The pauses this test's own thread asks for from now on, none of them waited out. Other threads still sleep."""
    asked, sleep, here = [], time.sleep, threading.get_ident()
    monkeypatch.setattr(time, "sleep", lambda s: asked.append(s) if threading.get_ident() == here else sleep(s))
    return asked


@pytest.mark.parametrize("suffix", list(FILES.values()), ids=list(FILES))
def test_a_removal_that_meets_a_reader_waits_for_it_and_leaves_no_move_or_note(tmp_path, books, monkeypatch, suffix):
    recorded(tmp_path, books)
    tried = held_open(monkeypatch, suffix, refusals=2)
    asked = pauses(monkeypatch)
    assert change_watchlist(tmp_path, REMOVE)["items"] == []
    # Each file is deleted before the next is tried, the move first, so no note goes while its move is recorded.
    assert tried == [("delete", name) for name in FILES.values() for _ in range(3 if name == suffix else 1)]
    assert len(asked) == 2  # A short pause before each try again.
    assert list(folder(tmp_path).iterdir()) == []
    assert saved_markets(tmp_path)["items"] == [] and moves(tmp_path, books) == []


def test_a_reader_that_never_lets_go_fails_the_removal_as_before_after_a_few_tries(tmp_path, books, monkeypatch):
    recorded(tmp_path, books)
    tried = held_open(monkeypatch, ".json")
    asked = pauses(monkeypatch)
    with pytest.raises(PermissionError) as refused:
        change_watchlist(tmp_path, REMOVE)
    assert refused.value.winerror == SHARING_VIOLATION  # The error a removal gave before.
    # No note is tried while its move stands.
    assert 1 < len(tried) <= 10 and set(tried) == {("delete", ".json")}
    assert len(asked) == len(tried) - 1 and sum(asked) <= 0.1  # A tenth of a second at most, in all.
    # The watch and its move still stand, both notes too.
    assert [(row["provider"], row["market_id"]) for row in saved_markets(tmp_path)["items"]] == [("kalshi", MARKET)]
    assert moves(tmp_path, books) == [("kalshi", MARKET)]
    assert suffixes(tmp_path) == [".events", ".json", ".sends"]


@pytest.mark.parametrize("suffix", [".json", ".events"], ids=["move record", "events note"])
def test_a_new_move_written_while_a_reader_has_the_last_one_open_is_kept(tmp_path, books, monkeypatch, suffix):
    first = recorded(tmp_path, books)
    tried = held_open(monkeypatch, suffix, refusals=2)
    asked = pauses(monkeypatch)
    books.ms += INTERVAL_MS
    books.kalshi_book = copy.deepcopy(KALSHI_BOOK)  # Back up ten points: a move of its own.
    report, recorded_now = capture(tmp_path, books, "kalshi")
    assert report["captured"] == 1 and recorded_now == 1
    # The move, then the note of its events, each written once the reader lets go.
    assert tried == [("replace", name) for name in (".json", ".events") for _ in range(3 if name == suffix else 1)]
    assert len(asked) == 2
    (row,) = alerts.collect(tmp_path, now=books.ms // 1000)
    assert row.first_ts > first.first_ts
    (events,) = folder(tmp_path).glob("*.events")
    assert json.loads(events.read_bytes())[0] == row.first_ts  # The note of events is the new move's.
