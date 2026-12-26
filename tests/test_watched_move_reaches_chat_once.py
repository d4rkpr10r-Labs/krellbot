"""A ten-point move of a watched market reaches each chat that chose the event once, whichever process sends it.

Every provider reply and every chat host is faked. No request leaves the machine.
"""

import copy
import json
import threading
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest

from krellbot import notifications
from krellbot.application import alerts, live_gate, observation_scheduler, watch_activity, watch_recording
from krellbot.application.capture import INTERVAL_MS
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.observation_scheduler import ObservationScheduler
from krellbot.application.watchlist import change_watchlist
from tests.test_forecast_split import damage
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_markets_read_api import call
from tests.test_observation_capture import api
from tests.test_prediction_discovery import scan_request
from tests.test_prediction_market_workflow import VenueFixtures, config
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_replay_refuses_a_withheld_market import WAYS, seal, withhold

SECRET = "seeded-webhook-secret"
WATCH = "watchlist_unusual_activity"
LABEL = "Krellbot · Watchlist unusual activity. Review in Operations."
KILL = "Krellbot · Kill switch engaged. Review in Operations."
MARKETS = {"kalshi": KALSHI_ID, "polymarket": "123"}
# YES bid 0.40 and NO bid 0.50, so the YES ask is 0.50 and the midpoint 0.45.
KALSHI_BOOK = {"yes_dollars": [["0.4000", "20.00"]], "no_dollars": [["0.5000", "20.00"]]}


fixture = recovery_fixture  # The forecast registry a split is sealed from.


class Books(VenueFixtures):
    """Public replies that take no time. ``move`` takes the watched YES midpoint down at least ten points."""

    def __init__(self):
        super().__init__()
        self.kalshi_book = copy.deepcopy(KALSHI_BOOK)

    def get_json(self, url):
        ms = self.ms
        try:
            body = super().get_json(url)
        finally:
            self.ms = ms
        if urlsplit(url).path.endswith("/orderbook"):
            return {"orderbook_fp": copy.deepcopy(self.kalshi_book)}
        if "/book?" in url:
            return {**body, "timestamp": str(self.pinned_token_times.get(body["asset_id"], ms))}
        return body

    def sleep(self, seconds):
        self.ms += round(seconds * 1000)

    def move(self, provider):
        if provider == "kalshi":
            # 0.45 to 0.35: exactly ten points.
            self.kalshi_book = {"yes_dollars": [["0.3000", "20.00"]], "no_dollars": [["0.6000", "20.00"]]}
        else:
            # 0.585 to 0.465.
            self.poly.yes["bids"] = [{"price": "0.45", "size": "2"}]
            self.poly.yes["asks"] = [{"price": "0.48", "size": "2"}]


@pytest.fixture
def books(tmp_path, monkeypatch):
    books = Books()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time", lambda: books.ms / 1000)
    monkeypatch.setattr("time.time_ns", lambda: books.ms * 1_000_000)
    monkeypatch.setattr(observation_scheduler, "PublicPredictionTransport", lambda provider: books)
    return books


@pytest.fixture
def discord(monkeypatch):
    """Discord is the one destination set. Any other host fails the test."""
    for name in ("KRELLBOT_TELEGRAM_BOT_TOKEN", "KRELLBOT_TELEGRAM_CHAT_ID", "KRELLBOT_SLACK_WEBHOOK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KRELLBOT_DISCORD_WEBHOOK", f"https://discord.com/api/webhooks/123/{SECRET}")
    connection = MagicMock()
    connection.getresponse.return_value.status = 204

    def connect(host, *, timeout):
        assert host == "discord.com" and 0 < timeout <= 5
        return connection

    monkeypatch.setattr("http.client.HTTPSConnection", connect)
    return connection


def worker(home, books):
    return ObservationScheduler(
        home, limits={"kalshi": 10, "polymarket": 10}, clock_ms=lambda: books.ms, sleep=books.sleep
    )


def save(home, provider):
    change_watchlist(
        home, {"action": "save", "provider": provider, "market_id": MARKETS[provider], "title": "Public question"}
    )


def subscribe(home, kinds=(WATCH,)):
    revision = notifications.get_settings(home)["chat_revision"]
    notifications.update_settings(home, {"chat_revision": revision, "chat_events": {"discord": list(kinds)}})


def delivering():
    """The delivery the scheduler started on its own thread, while it runs."""
    return [thread for thread in threading.enumerate() if thread.name == "watch-activity-alerts"]


def settle():
    """Wait for the delivery the scheduler started on its own thread."""
    for thread in delivering():
        thread.join(30)
        assert not thread.is_alive()


def sent(connection):
    return [json.loads(call.kwargs["body"]) for call in connection.request.call_args_list]


def stored(home):
    return "".join(path.read_text(errors="replace") for path in home.rglob("*.json"))


def full_pass(home, now):
    """The pass a tick or a workstation read runs over every open alert."""
    return notifications.maybe_notify(home, alerts.collect(home, now=now), now=now)


def operations(session):
    """The workstation's Operations read, which the status strip repeats every five seconds."""
    status, _, body = call(session.app, "/api/v1/operations", session.headers)
    assert status == 200, body
    return body


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_two_scheduler_passes_send_one_label_and_later_passes_restarts_and_the_workstation_add_none(
    tmp_path, books, discord, caplog, provider
):
    save(tmp_path, provider)
    subscribe(tmp_path)
    scheduler = worker(tmp_path, books)
    assert scheduler.step()["capture"]["captured"] == 1
    settle()
    assert sent(discord) == []  # A first capture has nothing to compare with.
    books.ms += INTERVAL_MS
    books.move(provider)
    report = scheduler.step()
    settle()
    assert report["capture"] == {**report["capture"], "captured": 1, "gaps": 0}
    assert sent(discord) == [{"content": LABEL}]
    (row,) = alerts.collect(tmp_path, now=books.ms // 1000)
    assert (row.kind, row.venue, row.pair, row.code) == (WATCH, provider, MARKETS[provider], "yes_midpoint_moved_10pp")
    # The same move is never sent again: not by later passes, a restarted worker or the workstation's own pass.
    for _ in range(2):
        books.ms += INTERVAL_MS
        assert worker(tmp_path, books).step()["capture"]["captured"] == 1
        settle()
    assert full_pass(tmp_path, books.ms // 1000) == 0
    assert sent(discord) == [{"content": LABEL}]
    assert MARKETS[provider] not in str(sent(discord))
    assert SECRET not in caplog.text + stored(tmp_path)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_workstation_captures_record_a_move_that_its_operations_read_sends_once(tmp_path, books, discord, provider):
    save(tmp_path, provider)
    subscribe(tmp_path)
    session = api(tmp_path, transport=books)
    body = json.dumps({provider: 1}).encode()
    status, _, first = session.post(body)
    assert status == 200 and first["captured"] == 1, first
    books.ms += INTERVAL_MS
    books.move(provider)
    status, _, second = session.post(body)
    assert status == 200 and second["captured"] == 1, second
    assert set(second) == {"attempts", "backlog", "captured", "gaps"}
    settle()
    assert sent(discord) == []  # A capture contacts only the provider, and starts no delivery.
    assert [row["kind"] for row in operations(session)["alerts"]] == [WATCH]
    assert sent(discord) == [{"content": LABEL}]
    books.ms += INTERVAL_MS
    assert session.post(body)[2]["captured"] == 1
    operations(session)
    assert sent(discord) == [{"content": LABEL}]


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_scans_of_a_watched_market_record_a_move_that_the_operations_read_sends_once(
    tmp_path, books, discord, provider
):
    save(tmp_path, provider)
    subscribe(tmp_path)
    session = api(tmp_path, transport=books)

    def scan():
        status, _, data = scan_request(session.app, session.headers, [MARKETS[provider]], provider)
        assert status == 200 and data["captured"] == 1, data

    scan()
    books.ms += INTERVAL_MS
    books.move(provider)
    scan()
    settle()
    assert sent(discord) == []  # A scan contacts only the provider, and starts no delivery.
    operations(session)
    assert sent(discord) == [{"content": LABEL}]
    books.ms += INTERVAL_MS
    scan()
    operations(session)
    assert sent(discord) == [{"content": LABEL}]


def moved(home, books, provider="kalshi"):
    """Save the market, capture it, then capture its ten-point move 15 seconds later with the scheduler."""
    save(home, provider)
    scheduler = worker(home, books)
    assert scheduler.step()["capture"]["captured"] == 1
    settle()
    books.ms += INTERVAL_MS
    books.move(provider)
    report = scheduler.step()
    assert report["capture"]["captured"] == 1 and "capture_error" not in report, report
    return scheduler, report


def test_a_slow_chat_host_holds_up_no_capture_paper_check_or_other_delivery_pass(tmp_path, books, discord):
    started, release = threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        started.set()
        assert release.wait(30)

    discord.request.side_effect = slow
    subscribe(tmp_path)
    # A Polymarket paper run that cannot buy at these books, so every minute's pass checks it.
    worker(tmp_path, books).runs.command("arm", config("polymarket", probability_yes="0.6"))
    scheduler, _ = moved(tmp_path, books)
    assert started.wait(30)
    try:
        assert delivering()  # The pass that recorded the move returned while its send was still under way.
        books.ms += 4 * INTERVAL_MS  # The next minute: the run is due again, and so is the next capture.
        report = scheduler.step()
        assert report["runs"] == ["weather-polymarket"] and report["failed"] == {}
        assert report["capture"]["captured"] == 1 and "capture_error" not in report
        # A tick's or the workstation's pass finds the delivery record in use. It skips this round and waits for none.
        assert full_pass(tmp_path, books.ms // 1000) == 0
    finally:
        release.set()
    settle()
    assert sent(discord) == [{"content": LABEL}]


def test_a_failed_or_cut_off_send_is_never_repeated(tmp_path, books, discord, caplog):
    on_disk = []

    def cut_off(*args, **kwargs):
        # A crash here would leave this record: a restarted process finds the send already started.
        on_disk.append(json.loads((tmp_path / "run" / notifications.SENT_FILE).read_bytes()))
        raise OSError(SECRET)

    discord.request.side_effect = cut_off
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    ((record,),) = [list(store["occurrences"].values()) for store in on_disk]
    assert record["channels"] == {"discord": "claimed"}
    discord.request.side_effect = None
    later = books.ms // 1000 + notifications.RETRY_SECONDS + 1
    books.ms = later * 1000
    assert full_pass(tmp_path, later) == 0
    assert notifications.notify_watch_activity(tmp_path, now=later) == 0
    assert worker(tmp_path, books).step()["capture"]["captured"] == 1
    settle()
    assert discord.request.call_count == 1
    status = notifications.delivery_status(tmp_path)["chat_channels"]["discord"]
    assert status["pending"] == 0 and status["last_failure"]["code"] == "chat_delivery_failed"
    assert SECRET not in caplog.text + stored(tmp_path) + str(status)


def test_a_send_whose_record_cannot_be_saved_before_it_starts_goes_once_on_its_note(
    tmp_path, books, discord, monkeypatch
):
    real, failed = notifications._save_store, []

    def full_disk(home, store):
        if not failed:
            failed.append(True)
            raise OSError("No space left on device")
        return real(home, store)

    monkeypatch.setattr(notifications, "_save_store", full_disk)
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    assert failed and sent(discord) == [{"content": LABEL}]  # The note beside the move was saved first.
    now = books.ms // 1000
    assert full_pass(tmp_path, now) == 0
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    assert sent(discord) == [{"content": LABEL}]


def test_each_chat_destination_is_started_and_settled_on_its_own(tmp_path, books, monkeypatch):
    for name in ("KRELLBOT_TELEGRAM_BOT_TOKEN", "KRELLBOT_TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KRELLBOT_DISCORD_WEBHOOK", f"https://discord.com/api/webhooks/123/{SECRET}")
    monkeypatch.setenv("KRELLBOT_SLACK_WEBHOOK", f"https://hooks.slack.com/services/T1/B2/{SECRET}")
    hosts = {"discord.com": MagicMock(), "hooks.slack.com": MagicMock()}
    hosts["discord.com"].request.side_effect = OSError(SECRET)  # Cut off during the send.
    hosts["hooks.slack.com"].getresponse.return_value.status = 200
    hosts["hooks.slack.com"].getresponse.return_value.read.return_value = b"ok"
    monkeypatch.setattr("http.client.HTTPSConnection", lambda host, *, timeout: hosts[host])
    revision = notifications.get_settings(tmp_path)["chat_revision"]
    chosen = {"discord": [WATCH], "slack": [WATCH]}
    notifications.update_settings(tmp_path, {"chat_revision": revision, "chat_events": chosen})
    moved(tmp_path, books)
    settle()
    (record,) = json.loads((tmp_path / "run" / notifications.SENT_FILE).read_bytes())["occurrences"].values()
    assert record["channels"] == {"discord": "claimed", "slack": "sent"}
    later = books.ms // 1000 + notifications.RETRY_SECONDS + 1
    assert full_pass(tmp_path, later) == 0
    assert [host.request.call_count for host in hosts.values()] == [1, 1]


@pytest.mark.parametrize("resave", [False, True], ids=["removed", "removed_and_saved_again"])
def test_a_move_whose_market_left_the_watchlist_before_sending_is_never_sent(tmp_path, books, discord, resave):
    subscribe(tmp_path)
    # Another pass holds the delivery record, so the scheduler's delivery cannot send yet.
    with notifications._store_lock(tmp_path) as held:
        assert held
        moved(tmp_path, books)
        now = books.ms // 1000
        listed = alerts.collect(tmp_path, now=now)  # What an open Operations page still shows.
        assert [row.kind for row in listed] == [WATCH]
        change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": KALSHI_ID})
        if resave:
            save(tmp_path, "kalshi")
    settle()  # The scheduler's delivery waited for the record and found the move gone.
    assert notifications.maybe_notify(tmp_path, listed, now=now) == 0
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == []


def test_a_listing_read_before_a_later_move_never_sends_either_move_again(tmp_path, books, discord):
    subscribe(tmp_path)
    with notifications._store_lock(tmp_path) as held:
        assert held
        scheduler, _ = moved(tmp_path, books)
        # What a tick or a workstation read collected just before the market moved again.
        earlier = alerts.collect(tmp_path, now=books.ms // 1000)
        books.ms += INTERVAL_MS
        books.kalshi_book = copy.deepcopy(KALSHI_BOOK)  # Back up ten points.
        report = scheduler.step()
        assert report["capture"]["captured"] == 1 and "capture_error" not in report, report
    settle()  # The scheduler's delivery sends the later move. The earlier one, never sent, is replaced.
    now = books.ms // 1000
    (later,) = alerts.collect(tmp_path, now=now)
    assert later.first_ts > earlier[0].first_ts
    (record,) = json.loads((tmp_path / "run" / notifications.SENT_FILE).read_bytes())["occurrences"].values()
    assert record == {"first_ts": later.first_ts, "channels": {"discord": "sent"}}
    assert notifications.maybe_notify(tmp_path, earlier, now=now) == 0
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == [{"content": LABEL}]


def test_an_acknowledged_move_is_not_sent(tmp_path, books, discord):
    subscribe(tmp_path)
    with notifications._store_lock(tmp_path) as held:
        assert held
        moved(tmp_path, books)
        now = books.ms // 1000
        (row,) = alerts.collect(tmp_path, now=now)
        alerts.acknowledge(tmp_path, row.id, now=now)
    settle()
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == []


def test_a_chat_that_did_not_choose_the_event_gets_nothing(tmp_path, books, discord):
    subscribe(tmp_path, kinds=["kill_switch"])
    moved(tmp_path, books)
    settle()
    now = books.ms // 1000
    assert [row.kind for row in alerts.collect(tmp_path, now=now)] == [WATCH]  # Operations still lists the move.
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == []


def test_a_move_the_scheduler_has_no_destination_for_waits_for_a_process_that_has_one(
    tmp_path, books, discord, monkeypatch
):
    subscribe(tmp_path)
    monkeypatch.delenv("KRELLBOT_DISCORD_WEBHOOK")
    moved(tmp_path, books)
    settle()
    # The scheduler tried nothing it could not send, so it recorded no failure and started no send.
    status = notifications.delivery_status(tmp_path)["chat_channels"]["discord"]
    assert sent(discord) == [] and status["last_failure"] is None
    # A workstation or a tick whose environment sets the destination sends it, once.
    monkeypatch.setenv("KRELLBOT_DISCORD_WEBHOOK", f"https://discord.com/api/webhooks/123/{SECRET}")
    now = books.ms // 1000
    assert full_pass(tmp_path, now) == 1
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == [{"content": LABEL}]


def test_desktop_gets_a_move_like_any_alert_from_the_workstation_or_the_tick(tmp_path, books, discord, monkeypatch):
    desktop = []
    monkeypatch.setattr(notifications.DesktopLocalNotifier, "notify", lambda self, **row: desktop.append(row))
    notifications.update_settings(tmp_path, {"desktop_enabled": True})
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    assert sent(discord) == [{"content": LABEL}] and desktop == []  # The scheduler sends only to chat.
    now = books.ms // 1000
    assert full_pass(tmp_path, now) == 1
    assert full_pass(tmp_path, now) == 0
    assert [row["channel"] for row in desktop] == ["desktop"]
    assert sent(discord) == [{"content": LABEL}]


def test_a_move_waits_out_another_delivery_pass_and_is_sent_once(tmp_path, books, discord, monkeypatch):
    turned_away = threading.Event()
    real = notifications._notify_pass

    def watched_pass(*args, **kwargs):
        result = real(*args, **kwargs)
        if result is None:
            turned_away.set()
        return result

    monkeypatch.setattr(notifications, "_notify_pass", watched_pass)
    subscribe(tmp_path)
    # Another process is delivering, and collected its alerts before this move was recorded.
    with notifications._store_lock(tmp_path) as held:
        assert held
        moved(tmp_path, books)
        assert turned_away.wait(30)
    settle()
    assert sent(discord) == [{"content": LABEL}]


def discord_and_slack(monkeypatch):
    """Discord and Slack are the destinations set, each accepting what it is sent."""
    for name in ("KRELLBOT_TELEGRAM_BOT_TOKEN", "KRELLBOT_TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KRELLBOT_DISCORD_WEBHOOK", f"https://discord.com/api/webhooks/123/{SECRET}")
    monkeypatch.setenv("KRELLBOT_SLACK_WEBHOOK", f"https://hooks.slack.com/services/T1/B2/{SECRET}")
    hosts = {"discord.com": MagicMock(), "hooks.slack.com": MagicMock()}
    hosts["discord.com"].getresponse.return_value.status = 204
    hosts["hooks.slack.com"].getresponse.return_value.status = 200
    hosts["hooks.slack.com"].getresponse.return_value.read.return_value = b"ok"
    monkeypatch.setattr("http.client.HTTPSConnection", lambda host, *, timeout: hosts[host])
    return hosts


def occurrences(home):
    return json.loads((home / "run" / notifications.SENT_FILE).read_bytes())["occurrences"]


def notes(home):
    return home / "run" / "watch-activity"


def test_a_move_acknowledged_after_a_tick_or_the_workstation_read_it_is_not_sent(tmp_path, books, discord):
    moved(tmp_path, books)
    settle()  # No chat chose the event yet, so the scheduler sent nothing.
    subscribe(tmp_path)
    now = books.ms // 1000
    listed = alerts.collect(tmp_path, now=now)
    alerts.acknowledge(tmp_path, listed[0].id, now=now)
    assert notifications.maybe_notify(tmp_path, listed, now=now) == 0
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == []


def test_a_move_acknowledged_after_the_scheduler_read_it_is_not_sent(tmp_path, books, discord, monkeypatch):
    real = notifications._notify_pass

    def acknowledged_first(home, moves, **kwargs):
        # The ack lands after the scheduler's delivery read the moves and before it takes the delivery record.
        for row in moves:
            alerts.acknowledge(home, row.id, now=kwargs["now"])
        return real(home, moves, **kwargs)

    monkeypatch.setattr(notifications, "_notify_pass", acknowledged_first)
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    assert sent(discord) == []


def test_a_move_acknowledged_while_one_destination_is_contacted_goes_to_no_later_one(tmp_path, books, monkeypatch):
    hosts = discord_and_slack(monkeypatch)

    def acknowledge(*args, **kwargs):
        (row,) = alerts.collect(tmp_path, now=books.ms // 1000)
        alerts.acknowledge(tmp_path, row.id, now=books.ms // 1000)

    hosts["discord.com"].request.side_effect = acknowledge
    revision = notifications.get_settings(tmp_path)["chat_revision"]
    chosen = {"discord": [WATCH], "slack": [WATCH]}
    notifications.update_settings(tmp_path, {"chat_revision": revision, "chat_events": chosen})
    moved(tmp_path, books)
    settle()
    assert full_pass(tmp_path, books.ms // 1000) == 0
    assert [host.request.call_count for host in hosts.values()] == [1, 0]


def test_a_move_waits_while_the_ack_file_cannot_be_read(tmp_path, books, discord):
    moved(tmp_path, books)
    settle()
    subscribe(tmp_path)
    acks = tmp_path / "run" / alerts.ACK_FILE
    acks.write_bytes(b"{not json")
    now = books.ms // 1000
    assert [row.kind for row in alerts.collect(tmp_path, now=now)] == [WATCH]  # Operations reads it as no ack.
    assert full_pass(tmp_path, now) == 0
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    assert sent(discord) == []
    acks.write_bytes(b"{}")
    assert full_pass(tmp_path, now) == 1
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == [{"content": LABEL}]


def _list_read_before_the_move(home, now, earlier):
    notifications.maybe_notify(home, earlier, now=now)


def _clock_stepped_back(home, now, earlier):
    (row,) = alerts.collect(home, now=now)
    assert full_pass(home, row.first_ts - 1) == 0


def _move_record_unreadable(home, now, earlier):
    (record,) = notes(home).glob("*.json")
    saved = record.read_bytes()
    record.write_bytes(b"[")
    assert full_pass(home, now) == 0
    record.write_bytes(saved)


def _ack_file_unreadable(home, now, earlier):
    (row,) = alerts.collect(home, now=now)
    alerts.acknowledge(home, row.id, now=now)
    assert full_pass(home, now) == 0  # An acknowledged move ends its occurrence.
    (home / "run" / alerts.ACK_FILE).write_bytes(b"[")


ENDINGS = {
    "a list read before the move": _list_read_before_the_move,
    "a clock stepped back": _clock_stepped_back,
    "a move record that cannot be read for a moment": _move_record_unreadable,
    "an ack file that cannot be read": _ack_file_unreadable,
}


def desktop_on(home, monkeypatch):
    shown = []
    monkeypatch.setattr(notifications.DesktopLocalNotifier, "notify", lambda self, **row: shown.append(row))
    notifications.update_settings(home, {"desktop_enabled": True})
    return shown


@pytest.mark.parametrize("ending", list(ENDINGS))
def test_a_sent_move_is_never_sent_again_once_its_delivery_record_ends(tmp_path, books, discord, monkeypatch, ending):
    desktop = desktop_on(tmp_path, monkeypatch)
    subscribe(tmp_path)
    # A tick's or the workstation's list, read before the move.
    earlier = alerts.collect(tmp_path, now=books.ms // 1000)
    moved(tmp_path, books)
    settle()
    now = books.ms // 1000
    assert full_pass(tmp_path, now) == 1  # Desktop. The scheduler sent chat.
    assert sent(discord) == [{"content": LABEL}] and len(desktop) == 1
    ENDINGS[ending](tmp_path, now, earlier)
    assert occurrences(tmp_path) == {}
    assert full_pass(tmp_path, now) == 0
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    books.ms += INTERVAL_MS
    assert worker(tmp_path, books).step()["capture"]["captured"] == 1
    settle()
    assert full_pass(tmp_path, books.ms // 1000) == 0
    assert sent(discord) == [{"content": LABEL}] and len(desktop) == 1


def test_a_send_whose_note_cannot_be_saved_is_not_made_and_the_move_waits(tmp_path, books, discord, monkeypatch):
    real, failed = watch_activity.atomic_write, []

    def full_disk(path, data, **kwargs):
        if path.suffix == ".sends" and not failed:
            failed.append(path)
            raise OSError("No space left on device")
        return real(path, data, **kwargs)

    monkeypatch.setattr(watch_activity, "atomic_write", full_disk)
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    assert failed and sent(discord) == []  # Nothing is sent that a later pass would not know was started.
    now = books.ms // 1000
    assert full_pass(tmp_path, now) == 1
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == [{"content": LABEL}]


def test_removing_a_watch_deletes_its_move_and_the_notes_beside_it(tmp_path, books, discord):
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    assert sorted(path.suffix for path in notes(tmp_path).iterdir()) == [".events", ".json", ".sends"]
    change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": KALSHI_ID})
    assert list(notes(tmp_path).iterdir()) == []


@pytest.mark.parametrize("way", WAYS)
def test_a_split_sealed_after_a_move_holds_it_back_from_operations_and_every_delivery_until_revealed(
    tmp_path, books, discord, fixture, way
):
    _, clock, client, _ = fixture
    moved(tmp_path, books)
    settle()  # No chat chose the event yet, so the scheduler sent nothing.
    subscribe(tmp_path)
    now = books.ms // 1000
    listed = alerts.collect(tmp_path, now=now)  # What Operations showed before the split was sealed.
    assert [row.kind for row in listed] == [WATCH]
    digest = withhold(tmp_path, client, clock, way)
    assert alerts.collect(tmp_path, now=now) == []
    assert notifications.maybe_notify(tmp_path, listed, now=now) == 0
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == []
    # Once revealed, the move is listed again for the rest of its day, and sent once.
    FrozenSplit(tmp_path).reveal(digest)
    assert [row.kind for row in alerts.collect(tmp_path, now=now)] == [WATCH]
    assert full_pass(tmp_path, now) == 1
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == [{"content": LABEL}]


def test_a_move_sent_before_a_split_was_sealed_reaches_no_destination_again_once_it_is_revealed(
    tmp_path, books, discord, fixture, monkeypatch
):
    _, clock, client, _ = fixture
    desktop = desktop_on(tmp_path, monkeypatch)
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    now = books.ms // 1000
    assert full_pass(tmp_path, now) == 1
    digest = withhold(tmp_path, client, clock, WAYS[0])
    assert full_pass(tmp_path, now) == 0 and occurrences(tmp_path) == {}  # Not listed, so its record ends.
    FrozenSplit(tmp_path).reveal(digest)
    assert [row.kind for row in alerts.collect(tmp_path, now=now)] == [WATCH]
    assert full_pass(tmp_path, now) == 0
    assert sent(discord) == [{"content": LABEL}] and len(desktop) == 1


@pytest.mark.parametrize("unknown", ["the split", "the events the move named"])
def test_a_sealed_split_holds_back_a_move_it_cannot_judge(tmp_path, books, discord, fixture, unknown):
    _, clock, client, _ = fixture
    seal(tmp_path, client, clock, market="TEST", event="TEST")  # Withholds nothing the market's readings name.
    moved(tmp_path, books)
    settle()
    subscribe(tmp_path)
    now = books.ms // 1000
    listed = alerts.collect(tmp_path, now=now)
    assert [row.kind for row in listed] == [WATCH]
    if unknown == "the split":
        damage(tmp_path, "UPDATE forecast_holdout_v1 SET digest='0'")
    else:
        (events,) = notes(tmp_path).glob("*.events")
        events.unlink()
    assert alerts.collect(tmp_path, now=now) == []
    assert notifications.maybe_notify(tmp_path, listed, now=now) == 0
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    assert sent(discord) == []


def test_the_alert_list_reads_the_sealed_split_only_when_it_has_a_move_to_show(tmp_path, books, monkeypatch):
    reads, real = [], watch_recording._holdout
    monkeypatch.setattr(watch_recording, "_holdout", lambda home: reads.append(home) or real(home))
    save(tmp_path, "kalshi")
    assert alerts.collect(tmp_path, now=books.ms // 1000) == [] and reads == []
    moved(tmp_path, books)
    settle()
    reads.clear()
    assert [row.kind for row in alerts.collect(tmp_path, now=books.ms // 1000)] == [WATCH]
    assert len(reads) == 1


def test_the_schedulers_delivery_ends_no_other_alert_so_none_is_sent_again(tmp_path, books, discord):
    subscribe(tmp_path, kinds=[WATCH, "kill_switch"])
    live_gate.engage_kill(tmp_path, reason="private", now=books.ms // 1000)
    assert full_pass(tmp_path, books.ms // 1000) == 1
    moved(tmp_path, books)
    settle()  # The scheduler's delivery sends the move alone, and leaves the kill switch's record as it was.
    assert full_pass(tmp_path, books.ms // 1000) == 0
    assert sent(discord) == [{"content": KILL}, {"content": LABEL}]


def test_a_process_without_the_destination_set_leaves_its_one_send_to_a_process_that_has_it(
    tmp_path, books, discord, monkeypatch
):
    subscribe(tmp_path)
    monkeypatch.delenv("KRELLBOT_DISCORD_WEBHOOK")
    moved(tmp_path, books)
    settle()
    now = books.ms // 1000
    # A tick or a workstation without it tries the destination like any alert. The send contacts no host and fails.
    assert full_pass(tmp_path, now) == 0
    status = notifications.delivery_status(tmp_path)["chat_channels"]["discord"]
    assert status["pending"] == 1 and status["last_failure"]["code"] == "chat_delivery_failed"
    assert sent(discord) == [] and not list(notes(tmp_path).glob("*.sends"))
    monkeypatch.setenv("KRELLBOT_DISCORD_WEBHOOK", f"https://discord.com/api/webhooks/123/{SECRET}")
    later = now + notifications.RETRY_SECONDS
    assert full_pass(tmp_path, later) == 1
    assert full_pass(tmp_path, later) == 0
    assert sent(discord) == [{"content": LABEL}]


def test_a_failed_move_send_holds_back_no_other_alert_on_that_destination(tmp_path, books, discord):
    subscribe(tmp_path, kinds=[WATCH, "kill_switch"])
    discord.request.side_effect = OSError(SECRET)
    moved(tmp_path, books)
    settle()  # The move's one send fails, and is never tried again.
    discord.request.side_effect = None
    now = books.ms // 1000 + 1
    live_gate.engage_kill(tmp_path, reason="private", now=now)
    assert full_pass(tmp_path, now) == 1  # Sent now, not a minute after the move's failure.
    assert sent(discord) == [{"content": LABEL}, {"content": KILL}]


def test_a_deeply_nested_file_among_the_moves_stops_no_alert_read_or_delivery(tmp_path, books, discord):
    subscribe(tmp_path)
    moved(tmp_path, books)
    settle()
    (notes(tmp_path) / "0000000000000000.json").write_text("[" * 100_000 + "]" * 100_000)
    now = books.ms // 1000
    assert [row.kind for row in alerts.collect(tmp_path, now=now)] == [WATCH]
    assert full_pass(tmp_path, now) == 0
    assert [row["kind"] for row in operations(api(tmp_path))["alerts"]] == [WATCH]
    assert sent(discord) == [{"content": LABEL}]


def test_a_later_move_of_a_market_reaches_a_destination_its_first_move_reached(tmp_path, books, discord):
    subscribe(tmp_path)
    scheduler, _ = moved(tmp_path, books)
    settle()
    assert sent(discord) == [{"content": LABEL}]
    books.ms += INTERVAL_MS
    books.kalshi_book = copy.deepcopy(KALSHI_BOOK)  # Back up ten points: a move of its own.
    report = scheduler.step()
    assert report["capture"]["captured"] == 1 and "capture_error" not in report, report
    settle()
    assert full_pass(tmp_path, books.ms // 1000) == 0
    assert sent(discord) == [{"content": LABEL}] * 2


def test_a_move_whose_note_of_destinations_cannot_be_read_is_held_back(tmp_path, books, discord):
    subscribe(tmp_path)
    # A tick's or the workstation's list, read before the move.
    earlier = alerts.collect(tmp_path, now=books.ms // 1000)
    moved(tmp_path, books)
    settle()
    assert sent(discord) == [{"content": LABEL}]
    (note,) = notes(tmp_path).glob("*.sends")
    note.write_bytes(b"[")
    now = books.ms // 1000
    _list_read_before_the_move(tmp_path, now, earlier)
    assert occurrences(tmp_path) == {}  # The record of the send has ended. Only the note knew of it.
    assert full_pass(tmp_path, now) == 0
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    assert sent(discord) == [{"content": LABEL}]


def test_a_move_whose_watch_is_removed_while_one_destination_is_contacted_goes_to_no_later_one(
    tmp_path, books, monkeypatch
):
    hosts = discord_and_slack(monkeypatch)
    removed = []

    def remove(*args, **kwargs):
        removed.append(change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": KALSHI_ID}))

    hosts["discord.com"].request.side_effect = remove
    revision = notifications.get_settings(tmp_path)["chat_revision"]
    chosen = {"discord": [WATCH], "slack": [WATCH]}
    notifications.update_settings(tmp_path, {"chat_revision": revision, "chat_events": chosen})
    moved(tmp_path, books)
    settle()
    assert len(removed) == 1 and not removed[0]["items"]
    assert full_pass(tmp_path, books.ms // 1000) == 0
    assert [host.request.call_count for host in hosts.values()] == [1, 0]
    assert list(notes(tmp_path).iterdir()) == []


def test_a_move_recorded_while_a_delivery_is_under_way_goes_out_once_that_delivery_ends(tmp_path, books, discord):
    started, release = threading.Event(), threading.Event()

    def held_once(*args, **kwargs):
        if not started.is_set():
            started.set()
            assert release.wait(30)

    discord.request.side_effect = held_once
    subscribe(tmp_path)
    save(tmp_path, "kalshi")
    save(tmp_path, "polymarket")
    scheduler = worker(tmp_path, books)
    assert scheduler.step()["capture"]["captured"] == 2
    settle()
    books.ms += INTERVAL_MS
    books.move("kalshi")
    assert scheduler.step()["capture"]["captured"] == 2
    assert started.wait(30)  # The Kalshi move's send is under way, on the scheduler's delivery thread.
    try:
        # That delivery read its moves before this pass records the Polymarket one.
        books.ms += INTERVAL_MS
        books.move("polymarket")
        report = scheduler.step()
        assert report["capture"]["captured"] == 2 and "capture_error" not in report, report
        moves = alerts.collect(tmp_path, now=books.ms // 1000)
        assert sorted(row.venue for row in moves) == ["kalshi", "polymarket"]
        assert sent(discord) == [{"content": LABEL}]  # Still the Kalshi send, under way.
    finally:
        release.set()
    settle()
    assert sent(discord) == [{"content": LABEL}] * 2
    assert full_pass(tmp_path, books.ms // 1000) == 0
    assert sent(discord) == [{"content": LABEL}] * 2


def test_after_a_send_a_rebuilt_delivery_record_shows_no_destination_the_move_reached_as_waiting(
    tmp_path, books, discord, monkeypatch
):
    desktop = desktop_on(tmp_path, monkeypatch)
    subscribe(tmp_path)
    # A tick's or the workstation's list, read before the move.
    earlier = alerts.collect(tmp_path, now=books.ms // 1000)
    moved(tmp_path, books)
    settle()
    now = books.ms // 1000
    assert full_pass(tmp_path, now) == 1  # Desktop. The scheduler sent chat.
    _list_read_before_the_move(tmp_path, now, earlier)
    assert occurrences(tmp_path) == {}
    # The scheduler's next delivery rebuilds the record for chat alone. Then a tick's or the workstation's pass.
    assert notifications.notify_watch_activity(tmp_path, now=now) == 0
    assert full_pass(tmp_path, now) == 0
    status = notifications.delivery_status(tmp_path)
    assert status["channels"]["desktop"]["pending"] == 0 and status["chat_channels"]["discord"]["pending"] == 0
    assert sent(discord) == [{"content": LABEL}] and len(desktop) == 1
