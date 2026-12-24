"""A pasted address cannot redirect public reads or subscribe to real execution."""

import http.client
import io
import json
import sys
import urllib.error
from decimal import localcontext
from email.message import Message
from types import SimpleNamespace

import pytest

from krellbot.api.predictions import _FALLBACK_MESSAGES, _PUBLIC_MESSAGES
from krellbot.application import wallet_research
from krellbot.application.observation_scheduler import RequestWindow
from krellbot.predictions import public_http
from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport
from tests.test_markets_read_api import HOST, Reply, call, session
from tests.test_ns06_api import _build_app

BASE = "/api/v1/prediction-wallets"
ADDRESS = "0x" + "a" * 40
NOW = 1765670000
TRADES = f"https://data-api.polymarket.com/trades?user={ADDRESS}&limit=100&takerOnly=false"
GAMMA = "https://gamma-api.polymarket.com/markets"


def trade(**changes):
    return {
        "proxyWallet": ADDRESS,
        "asset": "789",
        "conditionId": "0x" + "b" * 64,
        "side": "BUY",
        "size": "5.0",
        "price": 0.62,
        "timestamp": NOW - 1,
        "transactionHash": "0x" + "e" * 64,
        "bio": "private",
        "name": "private",
        **changes,
    }


def post(app, headers, action, address=ADDRESS, **extra):
    body = json.dumps({"action": action, "address": address, **extra}).encode()
    return call(
        app, BASE, [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(body)))], "POST", body
    )


def refused(reply, status, code):
    """A refusal names a stable code and a public message, never provider text or the address."""
    got, headers, body = reply
    assert (got, body["error"]["code"]) == (status, code), body
    assert body["error"]["message"] in (*_PUBLIC_MESSAGES, *_FALLBACK_MESSAGES.values())
    assert "private" not in json.dumps(body) and ADDRESS not in json.dumps(body)
    assert headers["cache-control"] == "no-store"
    return headers


class Public:
    """Polymarket's public trades endpoint behind main's shared transport. Records each GET."""

    def __init__(self):
        self.requests = []
        self.raw = json.dumps([trade(), trade(), trade(size=7)]).encode()
        self.status = 200
        self.retry_after = None
        self.unreachable = False

    def opener(self, *handlers):
        # The transport refuses redirects itself, so the reader never follows one.
        assert handlers[0].redirect_request(None, None, 302, "", {}, "https://example.invalid") is None
        return SimpleNamespace(open=self.open)

    def open(self, request, timeout):
        assert request.get_method() == "GET" and request.data is None and timeout == 5
        assert not request.has_header("Authorization") and not request.has_header("Cookie")
        self.requests.append(request.full_url)
        if self.unreachable:
            raise urllib.error.URLError("private")
        if self.status != 200:
            headers = Message()
            if self.retry_after:
                headers["Retry-After"] = self.retry_after
            raise urllib.error.HTTPError(request.full_url, self.status, "private", headers, io.BytesIO(b"private"))
        return Reply(self.raw)


class NoSecondClient:
    """Stands in for a direct HTTPS client. The shared transport's handler reads only this attribute."""

    debuglevel = 0

    def __init__(self, *args, **kwargs):
        raise AssertionError("Wallet reads use the shared public transport only.")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: NOW
    public = Public()
    monkeypatch.setattr(public_http.urllib.request, "build_opener", public.opener)
    monkeypatch.setattr(http.client, "HTTPSConnection", NoSecondClient)
    return app, session(app), public


def test_authenticated_tracking_needs_explicit_public_refresh_and_can_be_removed(tmp_path, setup):
    app, headers, public = setup
    assert call(app, BASE, [HOST])[0] == 403
    refused(call(app, BASE + "?url=private", headers), 400, "invalid_wallet_request")
    assert post(app, headers[:-1], "track")[0] == 403
    refused(post(app, headers, "track", secret="private"), 400, "invalid_wallet_request")
    refused(post(app, headers, "watch"), 400, "invalid_wallet_request")
    refused(post(app, headers, ["track"]), 400, "invalid_wallet_request")
    for wrong in ("0x" + "a" * 64, ADDRESS + "/private", "0X" + "a" * 40, None, 7):
        refused(post(app, headers, "track", wrong), 400, "invalid_wallet_address")
    refused(post(app, headers, "refresh"), 409, "wallet_not_tracked")
    refused(post(app, headers, "remove"), 409, "wallet_not_tracked")
    status, _, panel = post(app, headers, "track", "0x" + "A" * 40)
    assert status == 200 and panel["wallets"][0]["address"] == ADDRESS and public.requests == []
    # Reading the panel and tracking again in another case read nothing and keep one wallet.
    assert call(app, BASE, headers)[2] == panel == post(app, headers, "track")[2]
    assert public.requests == []
    refused(post(app, headers, "refresh", url="private"), 400, "invalid_wallet_request")
    with localcontext() as ctx:
        ctx.prec = 1
        status, response, panel = post(app, headers, "refresh", "0x" + "A" * 40)
    assert status == 200 and response["cache-control"] == "no-store"
    assert public.requests == [TRADES]
    assert "private" not in str(panel)
    [wallet] = panel["wallets"]
    assert wallet["last_read_ms"] == NOW * 1000 and wallet["received"] == 3
    assert {leg["size"] for leg in wallet["trades"]} == {"5", "7"}
    assert len({leg["sha256"] for leg in wallet["trades"]}) == 2
    assert all(leg["price"] == "0.62" and leg["first_seen_ms"] == NOW * 1000 for leg in wallet["trades"])
    assert "private" not in (tmp_path / "markets" / "polymarket-wallets-v1.json").read_text()
    other = _build_app(tmp_path)
    second_session = session(other)
    assert call(other, BASE, second_session)[2] == panel
    assert post(other, second_session, "remove")[2]["wallets"] == []
    assert not (tmp_path / "ops.sqlite").exists() and len(public.requests) == 1


def test_only_the_fixed_public_trades_host_is_reachable():
    transport = PublicPredictionTransport(wallet_research.SOURCE)
    for elsewhere in (
        "https://gamma-api.polymarket.com/markets",
        "https://clob.polymarket.com/book",
        "http://data-api.polymarket.com/trades",
        "https://data-api.polymarket.com.example/trades",
    ):
        with pytest.raises(ValueError, match="endpoint"):
            transport.get_json(elsewhere)
    # Market reads cannot reach the trades host either.
    with pytest.raises(ValueError, match="endpoint"):
        PublicPredictionTransport("polymarket").get_json(TRADES)


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        ({"proxyWallet": "0x" + "b" * 40}, 502, "wallet_bad_response"),
        ({"side": "REDEEM"}, 502, "wallet_bad_response"),
        ({"price": "Infinity"}, 502, "wallet_bad_response"),
        ({"price": "1e-300000"}, 502, "wallet_bad_response"),
        ({"asset": "private"}, 502, "wallet_bad_response"),
        # The local clock reads NOW + 60. A trade up to a day ahead of it means this clock is behind. One further
        # ahead, such as a time in milliseconds, or one from before Polymarket existed, is a bad reply.
        ({"timestamp": NOW + 121}, 409, "wallet_clock_error"),
        ({"timestamp": NOW + 60 + 86_400}, 409, "wallet_clock_error"),
        ({"timestamp": NOW + 60 + 86_401}, 502, "wallet_bad_response"),
        ({"timestamp": 10**20}, 502, "wallet_bad_response"),
        ({"timestamp": (NOW + 60) * 1000}, 502, "wallet_bad_response"),
        ({"timestamp": 1_577_836_799}, 502, "wallet_bad_response"),
        ({"timestamp": 86_400}, 502, "wallet_bad_response"),
        ({"timestamp": True}, 502, "wallet_bad_response"),
        ({"size": 0}, 502, "wallet_bad_response"),
        ({"conditionId": "?"}, 502, "wallet_bad_response"),
        ("redirect", 502, "prediction_upstream_error"),
        ("missing", 502, "prediction_upstream_error"),
        ("unreachable", 503, "prediction_unavailable"),
        ("malformed", 502, "prediction_bad_response"),
        ("too_large", 502, "prediction_bad_response"),
        ("too_many", 502, "wallet_bad_response"),
        ("offline", 403, "prediction_offline"),
    ],
)
def test_malformed_or_failed_public_read_preserves_previous_observations(setup, monkeypatch, failure, status, code):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    old = post(app, headers, "refresh")[2]
    app.state.krellbot.clock = lambda: NOW + 60
    if failure == "redirect":
        public.status = 302
    elif failure == "missing":
        public.status = 404
    elif failure == "unreachable":
        public.unreachable = True
    elif failure == "malformed":
        public.raw = b"private"
    elif failure == "too_large":
        public.raw = b"[]" + b" " * public_http.MAX_BODY
    elif failure == "too_many":
        public.raw = json.dumps([trade()] * 101).encode()
    elif failure == "offline":
        monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    else:
        public.raw = json.dumps([trade(), trade(**failure)]).encode()
    refused(post(app, headers, "refresh"), status, code)
    assert call(app, BASE, headers)[2] == old
    assert len(public.requests) == (1 if failure == "offline" else 2)


def worker_window(home, clock_ms):
    """The observation worker's Polymarket reads of the market hosts."""
    return RequestWindow(home, "polymarket", PublicPredictionTransport("polymarket"), limit=10, clock_ms=clock_ms)


def test_refresh_shares_the_workers_request_window_but_pauses_only_the_trades_host(tmp_path, setup):
    app, headers, public = setup
    worker = worker_window(tmp_path, lambda: (NOW + 20) * 1000)
    trades_pause = tmp_path / "run" / "observation-backoff-polymarket-trades.json"
    # A reader's own pause key never names a provider's record, or a path.
    for key in ("polymarket", "kalshi", "../polymarket-trades", "polymarket-trades/x"):
        with pytest.raises(ValueError, match="pause record"):
            RequestWindow(tmp_path, "polymarket", None, limit=10, clock_ms=lambda: NOW * 1000, pause_key=key)
    assert post(app, headers, "track")[0] == 200
    assert post(app, headers, "refresh")[0] == 200
    # The refresh took a slot in the same rolling second the observation worker uses.
    assert json.loads(worker.path.read_bytes()) == [NOW * 1000]
    app.state.krellbot.clock = lambda: NOW + 20
    public.status, public.retry_after = 429, "60"
    reply = refused(post(app, headers, "refresh"), 429, "prediction_rate_limited")
    assert reply["retry-after"] == "60"
    # The trades host is paused. The worker's reads of the market hosts are not, and its record is untouched.
    assert trades_pause.exists() and not worker.paused() and not worker.backoff.exists()
    public.status = 200
    assert len(worker.get_json(GAMMA)) == 3
    # The worker's success leaves the trades host's pause as it was, so a refresh still waits without a read.
    refused(post(app, headers, "refresh"), 429, "provider_backoff")
    assert public.requests == [TRADES, TRADES, GAMMA]
    app.state.krellbot.clock = lambda: NOW + 81
    status, _, panel = post(app, headers, "refresh")
    assert status == 200 and panel["wallets"][0]["last_read_ms"] == (NOW + 81) * 1000
    assert not trades_pause.exists() and len(public.requests) == 4


def test_a_working_trades_host_never_shortens_the_workers_back_off(tmp_path, setup):
    app, headers, public = setup
    worker = worker_window(tmp_path, lambda: NOW * 1000)
    # Four failures in a row against the market hosts. That pause has ended, and the next failure pauses 16 s.
    worker.backoff.parent.mkdir(parents=True, exist_ok=True)
    worker.backoff.write_text(json.dumps([4, NOW * 1000]))
    assert post(app, headers, "track")[0] == 200
    assert post(app, headers, "refresh")[0] == 200
    assert json.loads(worker.backoff.read_bytes()) == [4, NOW * 1000]
    public.status = 503
    with pytest.raises(PredictionReadError):
        worker.get_json(GAMMA)
    assert json.loads(worker.backoff.read_bytes()) == [5, (NOW + 16) * 1000]
    assert public.requests == [TRADES, GAMMA]


def test_a_clock_set_back_is_named_and_reads_nothing(setup):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    saved = post(app, headers, "refresh")[2]
    app.state.krellbot.clock = lambda: NOW + 5
    reply = refused(post(app, headers, "refresh"), 409, "wallet_refresh_too_soon")
    assert reply["retry-after"] == "10"
    app.state.krellbot.clock = lambda: NOW - 3600
    refused(post(app, headers, "refresh"), 409, "wallet_clock_error")
    assert call(app, BASE, headers)[2] == saved and len(public.requests) == 1


def test_a_clock_before_polymarket_existed_is_named_and_reads_nothing(setup):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    app.state.krellbot.clock = lambda: 86_400  # A clock reset to 1970.
    refused(post(app, headers, "refresh"), 409, "wallet_clock_error")
    assert public.requests == [] and call(app, BASE, headers)[2]["wallets"][0]["last_read_ms"] is None


def test_a_trade_up_to_a_minute_after_the_local_clock_keeps_both_times_as_read(setup):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    # Polymarket's clock runs a little ahead of this computer's.
    public.raw = json.dumps([trade(timestamp=NOW + 1), trade(timestamp=NOW + 60, size=7)]).encode()
    status, _, panel = post(app, headers, "refresh")
    assert status == 200
    # Neither time is moved: the trade time is Polymarket's, the first-seen time is this computer's.
    legs = [(leg["timestamp"], leg["first_seen_ms"]) for leg in panel["wallets"][0]["trades"]]
    assert legs == [(NOW + 60, NOW * 1000), (NOW + 1, NOW * 1000)]
    assert call(app, BASE, headers)[2] == panel


def test_an_oversized_or_non_object_body_changes_nothing(setup):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    before = call(app, BASE, headers)[2]
    repeated = b'{"action": "track", "action": "remove", "address": "' + ADDRESS.encode() + b'"}'
    padded = json.dumps({"action": "remove", "address": ADDRESS, "pad": "x" * 1024}).encode()
    for body, status, code in (
        (padded, 413, "payload_too_large"),
        (b"[]", 400, "invalid_request"),
        (repeated, 400, "invalid_request"),
    ):
        sent = [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
        refused(call(app, BASE, sent, "POST", body), status, code)
    assert call(app, BASE, headers)[2] == before and public.requests == []


def test_history_is_capped_and_digest_pins_source_legs(tmp_path, setup):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    for i in range(6):
        app.state.krellbot.clock = lambda i=i: NOW + i * 120
        public.raw = json.dumps([trade(timestamp=NOW + i * 100 - j) for j in range(100)]).encode()
        status, _, report = post(app, headers, "refresh")
        assert status == 200
    [wallet] = report["wallets"]
    assert len(wallet["trades"]) == 500 and wallet["trades"][0]["timestamp"] == NOW + 500
    assert wallet["trades"][-1]["timestamp"] == NOW + 1
    app.state.krellbot.clock = lambda: NOW + 720
    [again] = post(app, headers, "refresh")[2]["wallets"]
    assert wallet["history_sha256"] == again["history_sha256"] and wallet["trades"] == again["trades"]
    file = tmp_path / "markets" / "polymarket-wallets-v1.json"
    file.write_text(file.read_text().replace("0.62", "0.82"))
    refused(call(app, BASE, headers), 503, "wallet_history_unreadable")
    refused(post(app, headers, "track"), 503, "wallet_history_unreadable")
    assert "0.82" in file.read_text()


def test_a_trade_moved_to_another_wallet_is_refused_by_its_leg_digest(tmp_path, setup):
    app, headers, _ = setup
    other = "0x" + "c" * 40
    for wallet in (ADDRESS, other):
        assert post(app, headers, "track", wallet)[0] == 200
    assert post(app, headers, "refresh")[0] == 200
    file = tmp_path / "markets" / "polymarket-wallets-v1.json"
    data = json.loads(file.read_bytes())
    mine, theirs = data["wallets"]
    assert (mine["address"], theirs["address"]) == (ADDRESS, other)
    theirs["trades"].append(mine["trades"].pop())
    theirs.update(last_read_ms=mine["last_read_ms"], received=1)
    for item in (mine, theirs):
        item["history_sha256"] = wallet_research.digest([item["address"], item["trades"]])
    del data["sha256"]
    data["sha256"] = wallet_research.digest(data)
    file.write_bytes(wallet_research._bytes(data))
    refused(call(app, BASE, headers), 503, "wallet_history_unreadable")


def test_a_dangling_link_at_the_history_path_is_refused_not_read_as_empty(tmp_path, setup):
    app, headers, public = setup
    (tmp_path / "markets").mkdir()
    history, moved = tmp_path / "markets" / "polymarket-wallets-v1.json", tmp_path / "moved.json"
    history.symlink_to(moved)
    refused(call(app, BASE, headers), 503, "wallet_history_unreadable")
    refused(post(app, headers, "track"), 503, "wallet_history_unreadable")
    assert history.is_symlink() and not moved.exists() and public.requests == []


def test_a_local_request_budget_failure_is_named_as_storage_not_provider_data(tmp_path, setup):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    # A directory where the shared request budget belongs cannot be replaced, so no slot is reserved.
    (tmp_path / "run" / "observation-requests-polymarket.json").mkdir(parents=True)
    refused(post(app, headers, "refresh"), 503, "wallet_write_error")
    assert public.requests == [] and call(app, BASE, headers)[2]["wallets"][0]["last_read_ms"] is None


def test_shared_lock_limits_and_empty_page_preserve_tracked_legs(tmp_path, setup):
    from krellbot.run.lock import TickLock

    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    wallet = post(app, headers, "refresh")[2]["wallets"][0]
    reply = refused(post(app, headers, "refresh"), 409, "wallet_refresh_too_soon")
    assert reply["retry-after"] == "15"
    app.state.krellbot.clock = lambda: NOW + 16
    with TickLock(tmp_path, "wallet-research") as locked:
        assert locked
        refused(post(app, headers, "refresh"), 409, "wallet_busy")
        refused(post(app, headers, "remove"), 409, "wallet_busy")
    assert len(public.requests) == 1
    public.raw = b"[]"
    after = post(app, headers, "refresh")[2]["wallets"][0]
    assert after["received"] == 0 and after["trades"] == wallet["trades"]
    assert after["last_read_ms"] == (NOW + 16) * 1000
    for i in range(7):
        assert post(app, headers, "track", f"0x{i:040x}")[0] == 200
    refused(post(app, headers, "track", "0x" + "f" * 40), 409, "wallet_limit")
    assert len(call(app, BASE, headers)[2]["wallets"]) == 8


def test_home_backup_and_restore_keep_the_history_readable(tmp_path, setup):
    from krellbot.storage import home_backup

    app, headers, _ = setup
    assert post(app, headers, "track")[0] == 200
    saved = post(app, headers, "refresh")[2]
    manifest = home_backup.create(tmp_path, tmp_path.parent / f"{tmp_path.name}.tar.gz", now=NOW)
    names = {item["path"] for item in manifest["files"]}
    assert "markets/polymarket-wallets-v1.json" in names and "run/wallet-research.lock" not in names
    restored = tmp_path.parent / f"{tmp_path.name}-restored"
    home_backup.restore(tmp_path.parent / f"{tmp_path.name}.tar.gz", restored)
    reopened = _build_app(restored)
    assert call(reopened, BASE, session(reopened))[2] == saved
    original = tmp_path / "markets" / "polymarket-wallets-v1.json"
    copy = restored / "markets" / "polymarket-wallets-v1.json"
    assert copy.read_bytes() == original.read_bytes()
    if sys.platform != "win32":
        # Owner-only, like the watchlist and every other file the home writes.
        assert original.stat().st_mode & 0o777 == copy.stat().st_mode & 0o777 == 0o600
