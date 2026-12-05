"""A venue rate-limit stop is an Operations alert that notifies once per occurrence.

When three private calls in a row come back rate limited, the Kraken adapter
stops the call (``RateLimitStop``) and journals one ``kind: "rate_limit"``
record whose ``detail`` is the plain string ``"rate limit"``. Operations
lists those records as a ``rate_limited`` warning, the kind the frontend's
Operations label already names.

Pins:

* The adapter's own record (string detail) raises one ``rate_limited``
  warning for its venue, dated by the record, not the read.
* Every stop on a venue adds to that venue's one alert: a cumulative count,
  the latest stop's ``last_ts`` and a ``first_ts`` that dates the open
  occurrence. Until an ack it is the first stop; once stops follow the
  venue's latest ack it is the first of those, and while none follows it is
  the first stop again. Each venue has its own alert, and an object detail
  counts the same as the string one.
* Through ``GET /api/v1/operations``, one run of stops notifies once however
  often Operations polls and however many stops it adds (M28.1 dedupes on
  ``(alert_id, first_ts)``); an ack holds while no stop follows, and a later
  stop opens the alert again and notifies once more. That holds when the
  later stop lands before any poll has seen the ack, and across an app
  restart, because the journal and the ack file fix the occurrence.
* A record without an integer time or a venue raises nothing, and an empty
  home creates no file.

Every test uses an isolated home, a fake Kraken transport and
``FakeNotifier``: no venue, desktop bus or SMTP host is touched.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from krellbot import journal
from krellbot import notifications as kb_notifications
from krellbot.application import alerts
from krellbot.venues.kraken import KrakenVenue, RateLimitStop

TEST_PORT = 8080
BOOT_TOKEN = "boot-rate-limit-alerts"
POLL_SECONDS = 5
T0 = 1_700_000_000

FAKE_KEY = "FAKE_KEY_FOR_RATE_LIMIT_ALERT_TESTS"
FAKE_SECRET = base64.b64encode(b"fake kraken secret for rate limit alert tests").decode("ascii")


class _RateLimitedTransport:
    """Answers every private call with Kraken's documented rate-limit error."""

    def __init__(self) -> None:
        self.posts: list[str] = []

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        del url, headers
        return {"error": [], "result": {}}

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        del form, headers
        self.posts.append(url.rsplit("/", 1)[-1])
        return {"error": ["EAPI:Rate limit exceeded"]}


def _stop_kraken_on_its_rate_limit(home: Path, *, at: int) -> None:
    """Run one Kraken balance read into three rate-limited answers in a row."""

    waits: list[float] = []
    transport = _RateLimitedTransport()
    venue = KrakenVenue(
        api_key=FAKE_KEY,
        secret_b64=FAKE_SECRET,
        transport=transport,
        now_ms=lambda: at * 1_000_000,  # the adapter's clock is in microseconds
        min_interval_ms=0,
        home=home,
        sleep=waits.append,
    )
    with pytest.raises(RateLimitStop):
        venue.snapshot()
    assert transport.posts == ["Balance", "Balance", "Balance"]
    assert waits == [300.0, 600.0]


def _journal_stop(ts: int, *, venue: str = "kraken", detail: object = "rate limit") -> None:
    """Journal a rate-limit stop in the shape ``venues/kraken`` writes it."""

    journal.append({"ts": ts, "kind": "rate_limit", "venue": venue, "pack": "", "bar_ts": 0, "detail": detail})


def _journal_lines(home: Path) -> list[dict]:
    out: list[dict] = []
    for path in sorted((home / "journal").glob("*.jsonl")):
        out.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return out


def _rate_limited(collected: list) -> list:
    return [a for a in collected if (a["kind"] if isinstance(a, dict) else a.kind) == alerts.KIND_RATE_LIMITED]


def _sent(fake: kb_notifications.FakeNotifier) -> list[dict[str, str]]:
    return [row for row in fake.sent if row["title"] == f"Krellbot warning: {alerts.KIND_RATE_LIMITED}"]


# ---- ASGI helpers (same idiom as test_stale_alert_notifies_once_per_occurrence) ----


def _asgi_call(app, *, method: str, path: str, body: bytes = b"", headers=None):
    headers = list(headers or [])
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    captured: dict[str, object] = {"status": 500, "headers": [], "body": bytearray()}

    async def send(message):
        if message["type"] == "http.response.start":
            captured["status"] = int(message["status"])
            captured["headers"] = list(message.get("headers", []))
        elif message["type"] == "http.response.body":
            captured["body"] = captured["body"] + message.get("body", b"")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "server": ("127.0.0.1", 0),
        "client": ("127.0.0.1", 12345),
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers],
        "root_path": "",
    }
    asyncio.run(app(scope, receive, send))
    cookies = [v.decode("latin-1") for k, v in captured["headers"] if k.decode("latin-1").lower() == "set-cookie"]
    return int(captured["status"]), bytes(captured["body"]), cookies


def _session(app) -> list[tuple[str, str]]:
    body = json.dumps({"token": BOOT_TOKEN}).encode("utf-8")
    status, raw, cookies = _asgi_call(
        app,
        method="POST",
        path="/api/v1/session/bootstrap",
        body=body,
        headers=[
            ("Host", f"127.0.0.1:{TEST_PORT}"),
            ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
            ("Content-Type", "application/json"),
            ("Content-Length", str(len(body))),
        ],
    )
    assert status == 200, raw
    cookie = next(c for c in cookies if c.startswith("krellbot_session="))
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("Cookie", cookie.split(";", 1)[0]),
    ]


# ---- the adapter's own record ---------------------------------------------------------


def test_a_kraken_rate_limit_stop_lists_one_warning_for_the_venue(home: Path) -> None:
    _stop_kraken_on_its_rate_limit(home, at=T0)

    records = [r for r in _journal_lines(home) if r.get("kind") == "rate_limit"]
    assert [(r["ts"], r["venue"], r["detail"]) for r in records] == [(T0, "kraken", "rate limit")]

    for now in (T0 + 10, T0 + 3600):
        [alert] = _rate_limited(alerts.collect(home, now=now))
        assert alert.to_dict() == {
            "id": alerts._alert_id(alerts.KIND_RATE_LIMITED, alerts.RATE_LIMITED_CODE, "kraken", None),
            "kind": "rate_limited",
            "severity": "warning",
            "code": alerts.RATE_LIMITED_CODE,
            "venue": "kraken",
            "pair": None,
            "count": 1,
            "first_ts": T0,
            "last_ts": T0,
            "acknowledged": False,
        }


def test_each_stop_counts_on_its_venues_one_alert_and_keeps_the_first_stops_time(home: Path) -> None:
    _stop_kraken_on_its_rate_limit(home, at=T0)
    _journal_stop(T0 + 900)
    _journal_stop(T0 + 1800, venue="coinbase", detail={"reason": "rate_limit", "attempts": 3})
    _stop_kraken_on_its_rate_limit(home, at=T0 + 3600)
    # Records of other kinds on the venue are not stops.
    journal.append(
        {"ts": T0 + 3700, "kind": "tick", "venue": "kraken", "pack": "p", "bar_ts": 0, "detail": {"pair": "XBTUSD"}}
    )

    shown = {a.venue: a for a in _rate_limited(alerts.collect(home, now=T0 + 4000))}

    assert set(shown) == {"kraken", "coinbase"}
    kraken, coinbase = shown["kraken"], shown["coinbase"]
    assert (kraken.count, kraken.first_ts, kraken.last_ts) == (3, T0, T0 + 3600)
    assert (coinbase.count, coinbase.first_ts, coinbase.last_ts) == (1, T0 + 1800, T0 + 1800)
    assert kraken.id != coinbase.id
    assert {(a.severity, a.code, a.pair, a.acknowledged) for a in shown.values()} == {
        ("warning", alerts.RATE_LIMITED_CODE, None, False)
    }


def test_after_an_ack_the_alert_dates_its_occurrence_from_the_first_later_stop(home: Path) -> None:
    _journal_stop(T0)
    _journal_stop(T0 + 60)
    _journal_stop(T0 + 30, venue="coinbase")
    [kraken] = [a for a in _rate_limited(alerts.collect(home, now=T0 + 90)) if a.venue == "kraken"]
    alerts.acknowledge(home, kraken.id, now=T0 + 100)

    # A stop in the ack's own second is one the ack saw: the run stays acknowledged.
    _journal_stop(T0 + 100)
    shown = {a.venue: a for a in _rate_limited(alerts.collect(home, now=T0 + 200))}
    assert (shown["kraken"].acknowledged, shown["kraken"].count, shown["kraken"].first_ts) == (True, 3, T0)
    assert shown["kraken"].last_ts == T0 + 100

    # Later stops open a new occurrence that starts at the first of them.
    _journal_stop(T0 + 400)
    _journal_stop(T0 + 300)
    shown = {a.venue: a for a in _rate_limited(alerts.collect(home, now=T0 + 500))}
    kraken = shown["kraken"]
    assert (kraken.acknowledged, kraken.count, kraken.first_ts, kraken.last_ts) == (False, 5, T0 + 300, T0 + 400)

    # Kraken's ack leaves Coinbase's alert as it was.
    coinbase = shown["coinbase"]
    assert (coinbase.acknowledged, coinbase.count, coinbase.first_ts) == (False, 1, T0 + 30)


# ---- Operations and notifications -----------------------------------------------------


def _operations(home: Path, monkeypatch) -> tuple[kb_notifications.FakeNotifier, Callable[[int], dict]]:
    """Start the app on ``home`` with a fake notifier; return it and a poll of Operations.

    The poll sets the app's clock, reads ``GET /api/v1/operations`` and returns
    its one ``rate_limited`` row. Calling this again on the same home is a
    restart: a new app and notifier over the same journal, ack file and
    delivery store.
    """

    from krellbot.api.app import create_app

    app = create_app(home=home, port=TEST_PORT, bootstrap_token=BOOT_TOKEN)
    fake = kb_notifications.FakeNotifier()
    app.state.krellbot.alert_notifier = fake
    auth = _session(app)
    clock = [T0]
    monkeypatch.setattr("krellbot.api.app._now_seconds", lambda: clock[0])

    def poll(now: int) -> dict:
        clock[0] = now
        status, body, _cookies = _asgi_call(app, method="GET", path="/api/v1/operations", headers=auth)
        assert status == 200, body
        [row] = _rate_limited(json.loads(body)["alerts"])
        return row

    return fake, poll


def test_one_run_of_stops_notifies_once_and_a_later_stop_after_an_ack_notifies_again(home: Path, monkeypatch) -> None:
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    fake, poll = _operations(home, monkeypatch)

    # The first stop: Operations lists it and it notifies once across polls.
    _stop_kraken_on_its_rate_limit(home, at=T0)
    for step in range(4):
        row = poll(T0 + 10 + step * POLL_SECONDS)
    assert (row["venue"], row["count"], row["first_ts"], row["acknowledged"]) == ("kraken", 1, T0, False)
    [first] = _sent(fake)
    assert first["alert_id"] == row["id"]
    assert first["body"] == f"count=1 code={alerts.RATE_LIMITED_CODE} venue=kraken ack=in-app"

    # The stops go on: the same occurrence, so nothing more is sent.
    _journal_stop(T0 + 900)
    _stop_kraken_on_its_rate_limit(home, at=T0 + 1800)
    for step in range(3):
        row = poll(T0 + 1810 + step * POLL_SECONDS)
    assert (row["count"], row["first_ts"], row["last_ts"]) == (3, T0, T0 + 1800)
    assert len(_sent(fake)) == 1, fake.sent

    # Acknowledged, it stays acknowledged while no stop follows.
    alerts.acknowledge(home, row["id"], now=T0 + 1830)
    for later in (T0 + 1835, T0 + 3600, T0 + 7200):
        assert poll(later)["acknowledged"] is True
    assert len(_sent(fake)) == 1, fake.sent

    # A later stop is a new occurrence: the alert opens again, dated from that
    # stop with the count kept, and notifies once more.
    _stop_kraken_on_its_rate_limit(home, at=T0 + 86_400)
    for step in range(3):
        row = poll(T0 + 86_410 + step * POLL_SECONDS)
    assert (row["acknowledged"], row["count"], row["first_ts"], row["last_ts"]) == (
        False,
        4,
        T0 + 86_400,
        T0 + 86_400,
    )
    assert [sent["alert_id"] for sent in _sent(fake)] == [row["id"], row["id"]]


def test_a_stop_after_an_ack_that_no_poll_saw_notifies_once(home: Path, monkeypatch) -> None:
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    fake, poll = _operations(home, monkeypatch)

    _stop_kraken_on_its_rate_limit(home, at=T0)
    row = poll(T0 + 10)
    assert len(_sent(fake)) == 1, fake.sent

    # Acknowledged, then stopped again before Operations or the notifier runs:
    # no pass sees the ack, so the delivery record for the first stop remains.
    alerts.acknowledge(home, row["id"], now=T0 + 20)
    _stop_kraken_on_its_rate_limit(home, at=T0 + 900)
    for step in range(4):
        row = poll(T0 + 910 + step * POLL_SECONDS)
    assert (row["acknowledged"], row["count"], row["first_ts"], row["last_ts"]) == (False, 2, T0 + 900, T0 + 900)
    assert [sent["alert_id"] for sent in _sent(fake)] == [row["id"], row["id"]]

    # More stops in the same open occurrence send nothing.
    _stop_kraken_on_its_rate_limit(home, at=T0 + 1800)
    for step in range(3):
        row = poll(T0 + 1810 + step * POLL_SECONDS)
    assert (row["count"], row["first_ts"], row["last_ts"]) == (3, T0 + 900, T0 + 1800)
    assert len(_sent(fake)) == 2, fake.sent

    # A restart reads the same occurrence from the journal and the ack file, so
    # the new app's notifier sends nothing for it.
    restarted, poll = _operations(home, monkeypatch)
    for step in range(3):
        row = poll(T0 + 1900 + step * POLL_SECONDS)
    assert (row["acknowledged"], row["count"], row["first_ts"]) == (False, 3, T0 + 900)
    assert _sent(restarted) == []

    # A second ack followed at once by a stop opens a third occurrence: one send.
    alerts.acknowledge(home, row["id"], now=T0 + 2000)
    _stop_kraken_on_its_rate_limit(home, at=T0 + 3600)
    for step in range(3):
        row = poll(T0 + 3610 + step * POLL_SECONDS)
    assert (row["acknowledged"], row["count"], row["first_ts"], row["last_ts"]) == (
        False,
        4,
        T0 + 3600,
        T0 + 3600,
    )
    assert [sent["alert_id"] for sent in _sent(restarted)] == [row["id"]]


def test_notifications_stay_off_until_the_operator_turns_a_channel_on(home: Path) -> None:
    _stop_kraken_on_its_rate_limit(home, at=T0)
    fake = kb_notifications.FakeNotifier()

    collected = alerts.collect(home, now=T0 + 10)
    assert len(_rate_limited(collected)) == 1
    assert kb_notifications.maybe_notify(home, collected, notifier=fake, now=T0 + 10) == 0
    assert fake.attempts == []


# ---- what is not a stop ---------------------------------------------------------------


def test_a_record_without_an_integer_time_or_a_venue_raises_nothing(home: Path) -> None:
    journal_dir = home / "journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    rows = [
        {"ts": "1700000000", "kind": "rate_limit", "venue": "kraken", "pack": "", "bar_ts": 0, "detail": "rate limit"},
        {"ts": True, "kind": "rate_limit", "venue": "kraken", "pack": "", "bar_ts": 0, "detail": "rate limit"},
        {"ts": T0, "kind": "rate_limit", "venue": "", "pack": "", "bar_ts": 0, "detail": "rate limit"},
        {"ts": T0, "kind": "rate_limit", "pack": "", "bar_ts": 0, "detail": "rate limit"},
    ]
    (journal_dir / "2023-11.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows) + "not json\n", encoding="utf-8"
    )

    assert _rate_limited(alerts.collect(home, now=T0 + 10)) == []


def test_an_empty_home_lists_no_rate_limit_alert_and_creates_no_file(home: Path) -> None:
    assert _rate_limited(alerts.collect(home, now=T0)) == []
    assert list(home.iterdir()) == []
