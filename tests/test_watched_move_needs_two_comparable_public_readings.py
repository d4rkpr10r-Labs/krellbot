"""Only the newest two readings Discovery would compare, both public and taken while watched, can record a move."""

import json
import logging
from decimal import localcontext

import pytest

from krellbot.application import alerts, discovery, watch_activity
from krellbot.application.capture import INTERVAL_MS, CaptureService
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.watchlist import change_watchlist, saved_markets
from krellbot.predictions import replay
from tests.test_forecast_split import damage
from tests.test_markets_read_api import call
from tests.test_observation_capture import api
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_replay_refuses_a_withheld_market import WAYS, seal, withhold
from tests.test_watched_move_reaches_chat_once import MARKETS, WATCH, Books, save

fixture = recovery_fixture  # The forecast registry a split is sealed from.


@pytest.fixture
def books(monkeypatch):
    books = Books()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time", lambda: books.ms / 1000)
    monkeypatch.setattr("time.time_ns", lambda: books.ms * 1_000_000)
    return books


def capture(home, books, provider, *, keys=None, source=None):
    def read(root, venue, market):
        sample = replay.capture(root, venue, market, transport=books)
        return sample if source is None else {**sample, "source": source}

    service = CaptureService(home, reader=read, clock_ms=lambda: books.ms)
    report = service.run_once({provider: 1}, keys=keys)
    return report, service.activity


def moves(home, books):
    return [(row.venue, row.pair) for row in alerts.collect(home, now=books.ms // 1000) if row.kind == WATCH]


def kalshi_book(yes, no):
    return {"yes_dollars": [[yes, "20.00"]] if yes else [], "no_dollars": [[no, "20.00"]]}


KALSHI = {
    "ten_points": lambda b: b.move("kalshi"),
    "nine_points": lambda b: setattr(b, "kalshi_book", kalshi_book("0.3100", "0.5900")),
    "one_sided_book": lambda b: setattr(b, "kalshi_book", kalshi_book(None, "0.6000")),
    "crossed_book": lambda b: setattr(b, "kalshi_book", kalshi_book("0.6000", "0.5000")),
    "failed_read": lambda b: setattr(b, "kalshi_book", None),
    "other_terms": lambda b: (b.move("kalshi"), b.kalshi.update(rules_primary="Use another station.")),
    "closed": lambda b: (b.move("kalshi"), b.kalshi.update(status="closed")),
    "settled": lambda b: (b.move("kalshi"), b.kalshi.update(status="determined", result="no")),
}


@pytest.mark.parametrize("change", list(KALSHI))
def test_kalshi_records_only_a_ten_point_move_between_two_comparable_readings(tmp_path, books, change):
    save(tmp_path, "kalshi")
    report, recorded = capture(tmp_path, books, "kalshi")
    assert report["captured"] == 1 and recorded == 0  # A first capture compares with nothing.
    books.ms += INTERVAL_MS
    KALSHI[change](books)
    _, recorded = capture(tmp_path, books, "kalshi")
    expected = [("kalshi", MARKETS["kalshi"])] if change == "ten_points" else []
    assert moves(tmp_path, books) == expected and recorded == len(expected)


def test_a_capture_after_a_missed_interval_or_of_fixture_data_records_nothing(tmp_path, books):
    save(tmp_path, "kalshi")
    capture(tmp_path, books, "kalshi")
    books.ms += 2 * INTERVAL_MS
    books.move("kalshi")
    assert capture(tmp_path, books, "kalshi")[0]["gaps"] == 1
    # Then two captures of fixture data in a row, one interval apart, ten points apart: comparable but not public.
    for book in (kalshi_book("0.4000", "0.5000"), kalshi_book("0.3000", "0.6000")):
        books.ms += INTERVAL_MS
        books.kalshi_book = book
        report, recorded = capture(tmp_path, books, "kalshi", source="Fixture")
        assert report["captured"] == 1 and recorded == 0
    assert moves(tmp_path, books) == []


def pin_books(books, ms):
    books.pinned_token_times.update({"456": ms, "789": ms})


POLYMARKET = {
    "ten_points": lambda b: b.move("polymarket"),
    "other_token_pair": lambda b: b.poly.row.update(clobTokenIds='["789","456"]'),
    # Newer than the first book, yet more than 60 seconds old when captured.
    "stale_book": lambda b: (b.move("polymarket"), pin_books(b, b.ms - 61_000)),
    "closed": lambda b: (b.move("polymarket"), b.poly.row.update(closed=True)),
}


@pytest.mark.parametrize("change", list(POLYMARKET))
def test_polymarket_records_only_a_move_on_the_same_condition_and_token_pair(tmp_path, books, change):
    save(tmp_path, "polymarket")
    if change == "stale_book":
        pin_books(books, books.ms - 70_000)
    capture(tmp_path, books, "polymarket")
    books.ms += INTERVAL_MS
    POLYMARKET[change](books)
    assert capture(tmp_path, books, "polymarket")[0]["captured"] == 1
    expected = [("polymarket", MARKETS["polymarket"])] if change == "ten_points" else []
    assert moves(tmp_path, books) == expected


def test_scans_count_only_readings_taken_after_the_market_was_saved(tmp_path, books):
    key = [("kalshi", MARKETS["kalshi"])]
    capture(tmp_path, books, "kalshi", keys=key)
    books.ms += INTERVAL_MS
    books.move("kalshi")
    assert capture(tmp_path, books, "kalshi", keys=key)[1] == 0  # Not watched.
    books.ms += 1
    save(tmp_path, "kalshi")
    books.ms += INTERVAL_MS - 1
    books.kalshi_book = kalshi_book("0.4000", "0.5000")
    assert capture(tmp_path, books, "kalshi", keys=key)[1] == 0  # Its earlier reading predates the watch.
    assert moves(tmp_path, books) == []
    books.ms += INTERVAL_MS
    books.move("kalshi")
    assert capture(tmp_path, books, "kalshi", keys=key)[1] == 1
    assert moves(tmp_path, books) == key
    change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": MARKETS["kalshi"]})
    assert moves(tmp_path, books) == []


@pytest.mark.parametrize("resave", [False, True], ids=["removed", "removed_and_saved_again"])
def test_a_watch_removed_while_its_capture_is_compared_records_nothing(tmp_path, books, monkeypatch, resave):
    save(tmp_path, "kalshi")
    capture(tmp_path, books, "kalshi")
    books.ms += INTERVAL_MS
    books.move("kalshi")
    project = discovery._project

    def compare_then_remove(*args):
        result = project(*args)
        change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": MARKETS["kalshi"]})
        if resave:
            books.ms += 1
            save(tmp_path, "kalshi")
        return result

    monkeypatch.setattr(discovery, "_project", compare_then_remove)
    report, recorded = capture(tmp_path, books, "kalshi")
    assert report["captured"] == 1 and recorded == 0
    assert moves(tmp_path, books) == []
    assert list((tmp_path / "run" / "watch-activity").glob("*.json")) == []


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        # 0.455 to 0.555 is ten points. Two significant digits would read 0.46 and 0.55, nine points.
        (("0.4500", "0.5400"), ("0.5500", "0.4400"), 1),
        # 0.445 to 0.54 is 9.5 points. Two significant digits would read 0.44 and 0.55, eleven points.
        (("0.4400", "0.5500"), ("0.5300", "0.4500"), 0),
    ],
    ids=["exact_ten_points", "nine_and_a_half_points"],
)
def test_the_callers_decimal_context_neither_hides_nor_invents_a_move(tmp_path, books, before, after, expected):
    save(tmp_path, "kalshi")
    with localcontext() as context:
        context.prec = 2
        books.kalshi_book = kalshi_book(*before)
        capture(tmp_path, books, "kalshi")
        books.ms += INTERVAL_MS
        books.kalshi_book = kalshi_book(*after)
        assert capture(tmp_path, books, "kalshi")[1] == expected
    assert len(moves(tmp_path, books)) == expected


@pytest.mark.parametrize("way", WAYS)
def test_a_market_the_sealed_forecast_split_withholds_records_no_move_until_it_is_revealed(
    tmp_path, books, fixture, way
):
    _, clock, client, _ = fixture
    # The watched market is KXTEST-26DEC-T42, and each of its readings names the event KXTEST-26DEC.
    digest = withhold(tmp_path, client, clock, way)
    save(tmp_path, "kalshi")
    capture(tmp_path, books, "kalshi")
    books.ms += INTERVAL_MS
    books.move("kalshi")
    report, recorded = capture(tmp_path, books, "kalshi")
    assert report["captured"] == 1 and recorded == 0
    assert moves(tmp_path, books) == []
    FrozenSplit(tmp_path).reveal(digest)
    books.ms += INTERVAL_MS
    books.kalshi_book = kalshi_book("0.4000", "0.5000")  # Back up ten points.
    assert capture(tmp_path, books, "kalshi")[1] == 1
    assert moves(tmp_path, books) == [("kalshi", MARKETS["kalshi"])]


def test_no_market_records_a_move_while_the_sealed_split_cannot_be_read(tmp_path, books, fixture):
    _, clock, client, _ = fixture
    # A sealed split that withholds nothing the market's readings name changes nothing.
    seal(tmp_path, client, clock, market="TEST", event="TEST")
    save(tmp_path, "kalshi")
    capture(tmp_path, books, "kalshi")
    books.ms += INTERVAL_MS
    books.move("kalshi")
    assert capture(tmp_path, books, "kalshi")[1] == 1
    (first,) = alerts.collect(tmp_path, now=books.ms // 1000)
    damage(tmp_path, "UPDATE forecast_holdout_v1 SET digest='0'")
    books.ms += INTERVAL_MS
    books.kalshi_book = kalshi_book("0.4000", "0.5000")  # Back up ten points.
    report, recorded = capture(tmp_path, books, "kalshi")
    assert report["captured"] == 1 and recorded == 0
    # The first move stays recorded, while Operations lists no move until the split can be read again.
    (record,) = (tmp_path / "run" / "watch-activity").glob("*.json")
    assert json.loads(record.read_bytes())[2] // 1000 == first.first_ts
    assert alerts.collect(tmp_path, now=books.ms // 1000) == []


def test_the_forecast_split_is_read_only_once_the_readings_show_a_move(tmp_path, books, monkeypatch):
    reads = []
    real = discovery._withheld
    monkeypatch.setattr(discovery, "_withheld", lambda home: reads.append(home) or real(home))
    save(tmp_path, "kalshi")
    capture(tmp_path, books, "kalshi")
    books.ms += INTERVAL_MS
    books.kalshi_book = kalshi_book("0.3100", "0.5900")  # Nine points.
    assert capture(tmp_path, books, "kalshi")[1] == 0 and reads == []
    books.ms += INTERVAL_MS
    books.kalshi_book = kalshi_book("0.4100", "0.4900")  # Ten points from there.
    assert capture(tmp_path, books, "kalshi")[1] == 1 and len(reads) == 1


def test_a_failed_move_check_leaves_a_trace_without_market_data_and_never_fails_the_capture(
    tmp_path, books, monkeypatch, caplog
):
    save(tmp_path, "kalshi")
    capture(tmp_path, books, "kalshi")
    books.ms += INTERVAL_MS
    books.move("kalshi")

    def broken(*args):
        # A programming error whose text names a private path and the market.
        raise TypeError(f"{tmp_path} {MARKETS['kalshi']}")

    monkeypatch.setattr(discovery, "_project", broken)
    with caplog.at_level(logging.WARNING):
        report, recorded = capture(tmp_path, books, "kalshi")
    assert report == {**report, "captured": 1, "gaps": 0} and recorded == 0
    logged = [(row.name, row.getMessage(), row.exc_info) for row in caplog.records]
    assert logged == [("krellbot.application.capture", "watchlist move check failed: TypeError", None)]
    assert MARKETS["kalshi"] not in caplog.text and str(tmp_path) not in caplog.text


def test_a_removal_that_cannot_delete_its_move_answers_503_and_changes_nothing(tmp_path, books, monkeypatch):
    save(tmp_path, "kalshi")
    capture(tmp_path, books, "kalshi")
    books.ms += INTERVAL_MS
    books.move("kalshi")
    assert capture(tmp_path, books, "kalshi")[1] == 1

    def in_use(*args):
        raise PermissionError("The record is open in another process.")

    monkeypatch.setattr(watch_activity, "discard", in_use)
    session = api(tmp_path)
    raw = json.dumps({"action": "remove", "provider": "kalshi", "market_id": MARKETS["kalshi"]}).encode()
    headers = [*session.headers, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))]
    status, _, body = call(session.app, "/api/v1/prediction-watchlist", headers, "POST", raw)
    assert (status, body["error"]["code"]) == (503, "watchlist_write_error")
    # Still watched, so its move still stands.
    assert [(row["provider"], row["market_id"]) for row in saved_markets(tmp_path)["items"]] == moves(tmp_path, books)
    assert moves(tmp_path, books) == [("kalshi", MARKETS["kalshi"])]
