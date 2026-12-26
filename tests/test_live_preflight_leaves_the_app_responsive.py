"""A live preflight that waits on the exchange leaves the rest of the app answering.

The check can wait on Kraken for minutes: its rate limit sleeps 300 s, then
600 s. These tests hold the order check inside a fake exchange until they let
it go, with every request on one event loop, using events and no sleeps:

* the session's CSRF read and ``operations.kill`` are answered while it waits;
* every refusal that came before the check still comes first while it waits,
  with the same answer (host, origin, session, CSRF, body, kill switch);
* the keyring and the saved revision are read on the event loop; only the
  exchange and the candles are reached from the check's own thread;
* the waiting check holds no worker of the loop's shared thread pool and does
  not keep the process from exiting;
* a second preflight is refused at once, before it reads the keyring or calls
  the exchange, and the place is given back when the first one is done;
* a request cancelled while its check runs keeps the place until the check
  is done;
* a failure the check does not expect still answers 500 without its text, and
  gives the place back.

Fake keyring, fake exchange and fake candles only. The network is refused.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from types import SimpleNamespace

import pytest
import test_live_preflight_real_transport as api
from fakes.fake_kraken import FakeKrakenTransport

from krellbot.application import live_gate
from krellbot.application.strategy import StrategyDraftService
from krellbot.data import scheduled_venues
from krellbot.pack.model import Candle

# Every wait is bounded, so a build that blocks the event loop, or never answers
# a request, fails instead of hanging.
WAIT = 10.0
SCENARIO_WAIT = 30.0
PAIR = "XXBTZUSD"
HOUR_MS = 3_600_000
ACCEPTED = {
    "error": [],
    "result": {"descr": {"order": "buy 0.00165838 XBTUSD @ market", "close": "close position @ stop loss 57000.0"}},
}
IN_PROGRESS = {
    "schema_version": "1",
    "code": "preflight_in_progress",
    "ok": False,
    "effect": "refused",
    "message": "Another preflight is still running. Try again when it finishes.",
}


class HeldExchange(FakeKrakenTransport):
    """Kraken fake that holds every order check until ``release`` is set."""

    def __init__(self, replies: list[dict]) -> None:
        super().__init__(
            replies,
            api_key_info={"permissions": list(api._TRADE_ONLY_PERMS)},
            balances={"ZUSD": "1000"},
        )
        self.entered = threading.Event()
        self.release = threading.Event()
        self.waiting = False
        self.timed_out = False
        self.thread: threading.Thread | None = None

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        if url.endswith("/AddOrder"):
            self.thread = threading.current_thread()
            self.waiting = True
            self.entered.set()
            self.timed_out = not self.release.wait(WAIT)
            self.waiting = False
        return super().post(url, form, headers)


class _RecordingPool(ThreadPoolExecutor):
    """The loop's default pool, which ``asyncio.to_thread`` commands share."""

    def __init__(self) -> None:
        super().__init__(max_workers=2)
        self.taken: list[object] = []

    def submit(self, fn, /, *args, **kwargs):
        self.taken.append(fn)
        return super().submit(fn, *args, **kwargs)


def _pack() -> dict:
    return {
        "schema_version": 1,
        "id": "preflight-responsive",
        "version": "1.0.0",
        "label": "Preflight responsive",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 10, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": "kraken", "pair": PAIR}],
    }


def _candles() -> list[Candle]:
    close = Decimal(60000)
    return [
        Candle(ts_ms=n * HOUR_MS, open=close, high=close + 1, low=close - 1, close=close, volume=Decimal(100))
        for n in range(3)
    ]


def _command(command: str, **payload: object) -> dict:
    return {"schema_version": "1", "command": command, "correlation_id": f"{command}-1", "payload": payload}


def _preflight(revision: str) -> dict:
    return _command("live.preflight", venue="kraken", account_id="kraken", revision_id=revision, mode="sandbox")


def _run(scenario):
    """Run one test's requests on a fresh event loop, and fail when they never finish."""

    return asyncio.run(asyncio.wait_for(scenario, SCENARIO_WAIT))


async def _request(app, method: str, path: str, body: bytes, headers: list[tuple[str, str]]) -> tuple[int, bytes]:
    """One ASGI request on the running loop. The client stays until its answer is complete."""

    asked = False
    answered = asyncio.Event()
    status = 500
    chunks: list[bytes] = []

    async def receive() -> dict:
        nonlocal asked
        if asked:
            await answered.wait()
            return {"type": "http.disconnect"}
        asked = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = int(message["status"])
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                answered.set()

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
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers],
        "root_path": "",
    }
    try:
        await app(scope, receive, send)
    except Exception:
        # The server's error page raises again once it has answered 500.
        if not answered.is_set():
            raise
    return status, b"".join(chunks)


async def _post(app, session: list[tuple[str, str]], payload: dict) -> tuple[int, bytes]:
    body = json.dumps(payload).encode("utf-8")
    headers = [
        ("Host", f"127.0.0.1:{api.TEST_PORT}"),
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(body))),
        *session,
    ]
    return await _request(app, "POST", "/api/v1/commands", body, headers)


async def _get(app, session: list[tuple[str, str]], path: str) -> tuple[int, bytes]:
    return await _request(app, "GET", path, b"", [("Host", f"127.0.0.1:{api.TEST_PORT}"), *session])


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network refused in live preflight tests")

    monkeypatch.setattr("krellbot.tls.urlopen", refuse)


@pytest.fixture
def workstation(home, fresh_keyring, monkeypatch):
    monkeypatch.delenv("KRELLBOT_KRAKEN_KEY", raising=False)
    monkeypatch.delenv("KRELLBOT_KRAKEN_SECRET", raising=False)
    api._store_kraken_key(fresh_keyring)
    keyring_reads: list[threading.Thread] = []
    read = fresh_keyring.get_password

    def counted_read(service: str, username: str) -> str | None:
        keyring_reads.append(threading.current_thread())
        return read(service, username)

    monkeypatch.setattr(fresh_keyring, "get_password", counted_read)
    candles = SimpleNamespace(failure=None)

    def fetch(venue, pair, timeframe, transport, *, include_forming=True):
        if candles.failure is not None:
            raise candles.failure
        return _candles()

    monkeypatch.setattr(scheduled_venues, "fetch_public_candles", fetch)
    drafts = StrategyDraftService(home=home)
    revision = drafts.create(_pack())["revision_id"]
    drafts.validate(revision)
    app = api._build_app(home)
    exchange = HeldExchange([ACCEPTED, ACCEPTED])
    api._enable_keys(app, exchange)
    return SimpleNamespace(
        app=app,
        home=home,
        exchange=exchange,
        revision=revision,
        session=api._bootstrap(app),
        keyring_reads=keyring_reads,
        candles=candles,
    )


def _endpoints(exchange: FakeKrakenTransport, start: int = 0) -> list[str]:
    return [call.url.rsplit("/", 1)[-1] for call in exchange.calls[start:]]


def test_the_freeze_and_the_session_read_answer_while_a_preflight_waits_on_the_exchange(workstation):
    w = workstation

    async def scenario():
        preflight = asyncio.ensure_future(_post(w.app, w.session, _preflight(w.revision)))
        assert await asyncio.to_thread(w.exchange.entered.wait, WAIT)
        csrf = await _get(w.app, w.session, "/api/v1/session/csrf")
        kill = await _post(w.app, w.session, _command("operations.kill", reason="freeze during a preflight"))
        still_waiting = w.exchange.waiting
        w.exchange.release.set()
        return still_waiting, csrf, kill, await preflight

    still_waiting, csrf, kill, preflight = _run(scenario())

    # Both were answered while the order check was still waiting on the exchange.
    assert still_waiting is True
    assert w.exchange.timed_out is False
    session_csrf = dict(w.session)["X-Krellbot-CSRF"]
    assert csrf[0] == 200 and json.loads(csrf[1])["csrf_token"] == session_csrf
    assert kill[0] == 200
    frozen = json.loads(kill[1])
    assert (frozen["code"], frozen["ok"], frozen["effect"]) == ("kill_switch_engaged", True, "changed")
    assert live_gate.kill_state(w.home).engaged is True

    # The check that was already running finishes: it only validates, so nothing was placed.
    status, body = preflight
    answer = json.loads(body)
    assert status == 200
    assert answer["ok"] is True and answer["order_checked"] is True
    assert [call.form["validate"] for call in w.exchange.calls if call.url.endswith("/AddOrder")] == ["true"]

    # The next one meets the freeze before any work.
    calls = len(w.exchange.calls)
    status, body = _run(_post(w.app, w.session, _preflight(w.revision)))
    assert status == 200 and json.loads(body)["code"] == "kill_switch_engaged"
    assert _endpoints(w.exchange, calls) == []


def test_every_earlier_refusal_still_comes_first_while_a_preflight_runs(workstation):
    w = workstation
    session = dict(w.session)
    host = ("Host", f"127.0.0.1:{api.TEST_PORT}")
    origin = ("Origin", session["Origin"])
    csrf = ("X-Krellbot-CSRF", session["X-Krellbot-CSRF"])
    cookie = ("Cookie", session["Cookie"])
    good = json.dumps(_preflight(w.revision)).encode("utf-8")
    bad = json.dumps(_command("live.preflight", venue="kraken", revision_id=5, mode="sandbox")).encode("utf-8")
    cases = [
        (403, "loopback only", [("Host", "evil.example"), origin, csrf, cookie], good),
        (403, "origin not loopback", [host, ("Origin", "http://evil.example"), csrf, cookie], good),
        (403, "session required", [host, origin, csrf], good),
        (403, "csrf required", [host, origin, cookie], good),
        (400, "invalid body", [host, origin, csrf, cookie], bad),
    ]

    async def scenario():
        first = asyncio.ensure_future(_post(w.app, w.session, _preflight(w.revision)))
        assert await asyncio.to_thread(w.exchange.entered.wait, WAIT)
        calls, reads = len(w.exchange.calls), len(w.keyring_reads)
        answers = []
        for _, _, headers, body in cases:
            sized = [("Content-Type", "application/json"), ("Content-Length", str(len(body))), *headers]
            answers.append(await _request(w.app, "POST", "/api/v1/commands", body, sized))
        await _post(w.app, w.session, _command("operations.kill", reason="freeze during a preflight"))
        frozen = await _post(w.app, w.session, _preflight(w.revision))
        untouched = (len(w.exchange.calls), len(w.keyring_reads), w.exchange.waiting) == (calls, reads, True)
        w.exchange.release.set()
        await first
        return answers, frozen, untouched

    answers, frozen, untouched = _run(scenario())

    assert [(status, json.loads(body)) for status, body in answers] == [
        (status, {"detail": detail}) for status, detail, _, _ in cases
    ]
    status, body = frozen
    assert status == 200 and json.loads(body)["code"] == "kill_switch_engaged"
    assert untouched is True


def test_the_keyring_and_the_saved_revision_are_read_on_the_event_loop(workstation, monkeypatch):
    w = workstation
    w.exchange.release.set()  # nothing is held here
    draft_reads: list[threading.Thread] = []
    pack_for_arm = StrategyDraftService.pack_for_arm

    def recorded_pack_for_arm(self, revision_id):
        draft_reads.append(threading.current_thread())
        return pack_for_arm(self, revision_id)

    monkeypatch.setattr(StrategyDraftService, "pack_for_arm", recorded_pack_for_arm)
    reads = len(w.keyring_reads)

    status, body = _run(_post(w.app, w.session, _preflight(w.revision)))

    assert status == 200 and json.loads(body)["order_checked"] is True
    # ``asyncio.run`` drives the event loop on this thread. The adapter is built
    # here, where the keyring is read, so it takes its nonce file from the home
    # here; the draft is read here too, where ``paper.arm`` reads and marks
    # drafts. Only the exchange and the candles are reached from the check's
    # own thread.
    loop_thread = threading.current_thread()
    assert w.keyring_reads[reads:] == [loop_thread, loop_thread]
    assert draft_reads == [loop_thread]
    assert w.exchange.thread is not None and w.exchange.thread is not loop_thread


def test_a_waiting_check_takes_no_shared_worker_and_does_not_hold_up_exit(workstation):
    w = workstation

    async def scenario():
        loop = asyncio.get_running_loop()
        shared = _RecordingPool()
        loop.set_default_executor(shared)
        preflight = asyncio.ensure_future(_post(w.app, w.session, _preflight(w.revision)))
        with ThreadPoolExecutor(max_workers=1) as own:
            assert await loop.run_in_executor(own, w.exchange.entered.wait, WAIT)
        taken = list(shared.taken)
        w.exchange.release.set()
        return taken, await preflight

    taken, preflight = _run(scenario())

    # Kraken's rate limit can keep the check asleep for minutes. It holds no worker
    # of the shared pool, whose threads the process also joins before it exits,
    # and its own thread is a daemon, which the process leaves behind at exit.
    assert taken == []
    assert w.exchange.thread is not None and w.exchange.thread.daemon is True
    status, body = preflight
    assert status == 200 and json.loads(body)["ok"] is True


def test_a_second_preflight_is_refused_at_once_while_one_runs(workstation):
    w = workstation

    async def scenario():
        first = asyncio.ensure_future(_post(w.app, w.session, _preflight(w.revision)))
        assert await asyncio.to_thread(w.exchange.entered.wait, WAIT)
        calls, reads = len(w.exchange.calls), len(w.keyring_reads)
        second = await _post(w.app, w.session, _preflight(w.revision))
        untouched = (len(w.exchange.calls), len(w.keyring_reads), w.exchange.waiting) == (calls, reads, True)
        w.exchange.release.set()
        return second, untouched, await first

    second, untouched, first = _run(scenario())

    status, body = second
    assert status == 200
    assert json.loads(body) == IN_PROGRESS
    # Refused before it read the keyring or called the exchange.
    assert untouched is True
    status, body = first
    assert status == 200 and json.loads(body)["ok"] is True

    # The place is given back: the next preflight is checked in full.
    calls = len(w.exchange.calls)
    status, body = _run(_post(w.app, w.session, _preflight(w.revision)))
    answer = json.loads(body)
    assert status == 200
    assert answer["ok"] is True and answer["order_checked"] is True
    assert _endpoints(w.exchange, calls)[-1] == "AddOrder"


def test_a_cancelled_preflight_keeps_its_place_until_its_check_is_done(workstation):
    w = workstation

    async def scenario():
        first = asyncio.ensure_future(_post(w.app, w.session, _preflight(w.revision)))
        assert await asyncio.to_thread(w.exchange.entered.wait, WAIT)
        first.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await first
        calls = len(w.exchange.calls)
        while_running = await _post(w.app, w.session, _preflight(w.revision))
        untouched = len(w.exchange.calls) == calls
        w.exchange.release.set()
        check = w.exchange.thread
        await asyncio.to_thread(check.join, WAIT)
        after = await _post(w.app, w.session, _preflight(w.revision))
        return first.cancelled(), while_running, untouched, check.is_alive(), after

    cancelled, while_running, untouched, alive, after = _run(scenario())

    assert cancelled is True
    status, body = while_running
    assert status == 200 and json.loads(body) == IN_PROGRESS
    assert untouched is True
    assert alive is False
    status, body = after
    answer = json.loads(body)
    assert status == 200
    assert answer["ok"] is True and answer["order_checked"] is True


def test_an_unexpected_failure_answers_500_without_its_text_and_gives_the_place_back(workstation):
    w = workstation
    w.exchange.release.set()  # nothing is held here
    w.candles.failure = LookupError("private candle detail")

    status, body = _run(_post(w.app, w.session, _preflight(w.revision)))

    assert status == 500
    assert body == b"Internal Server Error"
    assert "AddOrder" not in _endpoints(w.exchange)

    w.candles.failure = None
    status, body = _run(_post(w.app, w.session, _preflight(w.revision)))
    answer = json.loads(body)
    assert status == 200
    assert answer["ok"] is True and answer["order_checked"] is True
