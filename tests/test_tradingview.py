"""A signed local TradingView entry alert arms only the configured paper revision, and only once.

Main's session gate runs first; the signature, freshness, rule, ticker and
per-rule history checks only add to it. The signing key lives in the OS
keychain (here the in-tree fake, with the tests-only opt-in). Isolated home,
fake keyring, no venue transport, and an injected app clock.
"""

import asyncio
import hmac
import itertools
import json
import re
import secrets
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot import config, journal
from krellbot.api.app import create_app
from krellbot.api.tailnet import TailnetAccess
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from tests.test_ns06_api import TEST_PORT, _default_host_header, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app
from tests.test_recurring_spot_orders import fixture, plan, step
from tests.test_strategy_bundle_round_trip import UNRELATED_READ_PATH, _request

PATH = "/api/v1/alerts/tradingview"
NOW = fixture.NOW_S
KEY = "b" * 64
RULE = "sui-start"
BALANCE = "750.5"  # starting cash, spelled as configured
INSTANCE = "d" * 32  # this start of the workstation, as its status shows it
SERVICE, USERNAME = "krellbot:tradingview", "signing-key"


def alert(ts=NOW, **fields):
    return {
        "schema_version": "1",
        "rule_id": RULE,
        "ticker": "KRAKEN:SUIUSD",
        "signal": "entry",
        "occurred_at": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **fields,
    }


def encoded(data):
    return json.dumps(data).encode()


def signature(revision, body, *, generation=0, key=KEY, balance=BALANCE, instance=INSTANCE):
    prefix = f"tradingview.paper.v1\n{instance}\n{revision}\n{balance}\n{generation}\n".encode()
    return ("X-Krellbot-Signature", hmac.digest(bytes.fromhex(key), prefix + body, "sha256").hex())


def post(app, headers, body, *extra, path=PATH, content_type="application/json"):
    base = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Content-Type", content_type), ("Content-Length", str(len(body)))]
    status, answer_headers, raw, _ = asgi_call(
        app, method="POST", path=path, body=body, headers=[*base, *headers, *extra]
    )
    return status, dict(answer_headers), json.loads(raw)


def deliver(app, headers, revision, data=None, *, generation=0):
    body = encoded(alert() if data is None else data)
    return post(app, headers, body, signature(revision, body, generation=generation))


def status_of(app, headers, path=PATH):
    status, answer_headers, raw, _ = asgi_call(app, method="GET", path=path, headers=_default_host_header() + headers)
    return status, dict(answer_headers), json.loads(raw)


def from_peer(app, host):
    """``app`` as a request from ``host`` reaches it: only the ASGI scope's client changes."""

    async def call(scope, receive, send):
        await app({**scope, "client": (host, 12345)}, receive, send)

    return call


def receipts(home):
    return [r for r in journal.read_records_lenient(home) if r.get("kind") == "paper_command"]


def history(home):
    return home / "journal" / "tradingview-v1" / (sha256(RULE.encode()).hexdigest() + ".json")


def start(home):
    app = _build_app(home)
    app.state.krellbot.clock = lambda: NOW
    app.state.krellbot.keys_allow_fake_backend = True  # tests-only FakeKeyring opt-in
    return app, _auth_headers(*_bootstrap_session(app))


@pytest.fixture
def configured(home, monkeypatch, fresh_keyring):
    from krellbot.api import tradingview as api

    monkeypatch.setattr(api, "_new_instance", lambda size: INSTANCE)  # every start in the test shows INSTANCE
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    drafts = StrategyDraftService(home)
    revision = drafts.create(plan())["revision_id"]
    assert drafts.validate(revision)["runnable"]
    for name, value in {"REVISION": revision, "BALANCE": BALANCE, "RULE": RULE}.items():
        monkeypatch.setenv("KRELLBOT_TRADINGVIEW_" + name, value)
    fresh_keyring.set_password(SERVICE, USERNAME, KEY)
    return revision, *start(home)


def test_signed_entry_alert_arms_the_configured_paper_revision_once(home, monkeypatch, configured):
    revision, app, headers = configured
    status, answer_headers, answer = status_of(app, headers)
    assert status == 200 and answer_headers["cache-control"] == "no-store"
    assert answer == {
        "mode": "paper",
        "revision_id": revision,
        "rule_id": RULE,
        "starting_cash": BALANCE,
        "generation": 0,
        "frozen": False,
        "instance": INSTANCE,
    }
    body = encoded(alert())
    signed = signature(revision, body)
    # Main's gate still decides first, and its refusals are not cached either.
    for i in range(3):
        status, answer_headers, answer = post(app, [*headers[:i], *headers[i + 1 :]], body, signed)
        assert status == 403 and "code" not in answer and answer_headers["cache-control"] == "no-store"
    for refused in (headers[:2], [("Origin", "http://example.com"), *headers[1:]]):
        status, answer_headers, answer = status_of(app, refused)
        assert status == 403 and "code" not in answer and answer_headers["cache-control"] == "no-store"
    assert not config.load_config(home).armed

    status, answer_headers, answer = post(app, headers, body, signed)
    assert (status, answer) == (200, {"code": "armed", "mode": "paper"})
    assert answer_headers["cache-control"] == "no-store"
    (armed,) = config.load_config(home).armed
    assert (armed.mode, armed.venue, armed.pair) == ("paper", "kraken", "SUIUSD")
    assert (armed.pack_sha256, armed.starting_cash) == (revision, Decimal(BALANCE))
    assert Path(armed.pack_path).parts[-2:] == ("agent-packs", f"{revision}.json")  # the verified copy
    assert json.loads(history(home).read_text())["code"] == "armed"
    assert StrategyDraftService(home).get(revision)["state"] == "deployed"
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    assert len(fixture._wallet(home, "kraken")["recent_fills"]) == 1
    (receipt,) = receipts(home)
    detail = receipt["detail"]
    assert (detail["command"], detail["actor"], detail["outcome"], detail["code"]) == (
        "arm",
        "tradingview",
        "applied",
        "armed",
    )
    assert (detail["revision_id"], detail["occurred"], detail["generation"]) == (revision, NOW, 0)
    written = b"".join(p.read_bytes() for p in (home / "journal").rglob("*") if p.is_file())
    assert KEY.encode() not in written and signed[1].encode() not in written

    restarted, auth = start(home)
    for data in (alert(), alert(NOW - 1)):
        status, _, answer = deliver(restarted, auth, revision, data)
        assert (status, answer["code"]) == (409, "alert_already_seen")
    assert len(config.load_config(home).armed) == 1


def test_alerts_stay_off_without_a_paper_target_and_a_keychain_signing_key(
    home, monkeypatch, configured, fresh_keyring
):
    from krellbot.api import tradingview as api

    revision, app, headers = configured
    monkeypatch.setattr(api, "_monotonic", itertools.count(0, 61).__next__)  # never near the rate limit
    body = encoded(alert())
    signed = signature(revision, body)

    def off():
        status, _, answer = post(app, headers, body, signed)
        read, _, shown = status_of(app, headers)
        return (status, answer["code"], read, shown["code"]) == (403, "alerts_disabled", 403, "alerts_disabled")

    good = {"REVISION": revision, "RULE": RULE, "BALANCE": BALANCE}
    for name, unusable in (
        ("REVISION", None),
        ("RULE", None),
        ("RULE", "Sui-Start"),
        ("BALANCE", None),
        ("BALANCE", "0"),
        ("BALANCE", "1e3"),
    ):
        if unusable is None:
            monkeypatch.delenv("KRELLBOT_TRADINGVIEW_" + name)
        else:
            monkeypatch.setenv("KRELLBOT_TRADINGVIEW_" + name, unusable)
        assert off(), (name, unusable)
        monkeypatch.setenv("KRELLBOT_TRADINGVIEW_" + name, good[name])
    fresh_keyring.delete_password(SERVICE, USERNAME)
    monkeypatch.setenv("KRELLBOT_TRADINGVIEW_SECRET", KEY)  # an environment key is never read
    assert off()
    for unusable in ("b" * 62, "B" * 64, KEY + "\n"):
        fresh_keyring.set_password(SERVICE, USERNAME, unusable)
        assert off()
    fresh_keyring.set_password(SERVICE, USERNAME, KEY)
    app.state.krellbot.keys_allow_fake_backend = False  # not the computer's own keychain
    assert off()
    assert not config.load_config(home).armed and not history(home).exists() and not receipts(home)
    app.state.krellbot.keys_allow_fake_backend = True
    assert status_of(app, headers)[0] == 200


def test_a_new_signing_key_applies_from_the_next_alert(home, configured, fresh_keyring):
    revision, app, headers = configured
    fresh_keyring.set_password(SERVICE, USERNAME, "c" * 64)
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (403, "invalid_signature")
    body = encoded(alert())
    assert post(app, headers, body, signature(revision, body, key="c" * 64))[2]["code"] == "armed"


def test_reading_the_signing_key_registers_it_for_redaction(home, monkeypatch, configured):
    from krellbot import sanitize

    _, app, headers = configured
    monkeypatch.setattr(sanitize, "_REGISTERED", set())  # nothing an earlier test registered
    assert sanitize.redact(f"key {KEY}") == f"key {KEY}"
    assert status_of(app, headers)[0] == 200
    assert sanitize.redact(f"key {KEY}") == "key ***"


def test_two_homes_with_the_same_key_refuse_each_others_alerts(home, monkeypatch, tmp_path_factory, configured):
    from krellbot.api import tradingview as api

    revision = configured[0]
    monkeypatch.setattr(api, "_new_instance", secrets.token_hex)  # each start picks its own, as in use
    other_home = tmp_path_factory.mktemp("other-home")
    fixture._sol_like_rules(other_home, "kraken", "SUIUSD")
    drafts = StrategyDraftService(other_home)
    assert drafts.create(plan())["revision_id"] == revision and drafts.validate(revision)["runnable"]
    first, other, restarted = start(home), start(other_home), start(home)
    shown = [status_of(*workstation)[2]["instance"] for workstation in (first, other, restarted)]
    assert len(set(shown)) == 3 and all(re.fullmatch("[0-9a-f]{32}", value) for value in shown)
    body = encoded(alert())
    signed = signature(revision, body, instance=shown[0])
    for elsewhere in (other, restarted):
        assert post(*elsewhere, body, signed)[2]["code"] == "invalid_signature"
    assert post(*first, body, signed)[2]["code"] == "armed"
    assert not config.load_config(other_home).armed


@pytest.mark.parametrize(
    "case", ["missing", "twice", "uppercase", "other_key", "altered", "other_balance", "other_instance"]
)
def test_an_unsigned_or_wrongly_signed_alert_is_refused_before_anything_is_written(home, configured, case):
    revision, app, headers = configured
    body = encoded(alert())
    good = signature(revision, body)
    extra = {
        "missing": [],
        "twice": [good, good],
        "uppercase": [("X-Krellbot-Signature", good[1].upper())],
        "other_key": [signature(revision, body, key="c" * 64)],
        "altered": [signature(revision, encoded(alert(NOW - 1)))],
        "other_balance": [signature(revision, body, balance="750.50")],
        "other_instance": [signature(revision, body, instance="e" * 32)],
    }[case]
    status, answer_headers, answer = post(app, headers, body, *extra)
    code = "signature_required" if case in {"missing", "twice", "uppercase"} else "invalid_signature"
    assert (status, answer["code"], answer["mode"]) == (403, code, "paper")
    assert answer["message"] and answer_headers["cache-control"] == "no-store"
    assert KEY not in json.dumps(answer) and good[1] not in json.dumps(answer)
    assert not config.load_config(home).armed and not history(home).exists() and not receipts(home)


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (alert(NOW - 61), "invalid_alert_time"),
        (alert(NOW + 31), "invalid_alert_time"),
        (alert(mode="live"), "invalid_alert"),
        (alert(rule_id="foreign"), "wrong_rule_or_signal"),
        (alert(ticker="KRAKEN:BTCUSD"), "wrong_ticker"),
        (alert(signal="exit"), "wrong_rule_or_signal"),
    ],
)
def test_a_signed_but_stale_future_or_foreign_alert_never_arms(home, configured, data, code):
    revision, app, headers = configured
    status, _, answer = deliver(app, headers, revision, data)
    assert (status, answer["code"]) == (400, code) and answer["message"]
    assert not config.load_config(home).armed and not history(home).exists()


@pytest.mark.parametrize("ts", [NOW - 60, NOW + 30])
def test_an_alert_a_minute_old_or_30_seconds_ahead_still_arms(home, configured, ts):
    revision, app, headers = configured
    assert deliver(app, headers, revision, alert(ts))[2]["code"] == "armed"
    assert json.loads(history(home).read_text())["occurred"] == ts
    (receipt,) = receipts(home)
    assert (receipt["ts"], receipt["detail"]["occurred"]) == (NOW, ts)  # journaled at the workstation's time


def test_the_rate_limit_counts_accepted_and_refused_requests_per_rolling_minute(home, monkeypatch, configured):
    from krellbot.api import tradingview as api

    revision, app, headers = configured
    clock = [1000]
    monkeypatch.setattr(api, "_monotonic", lambda: clock[0])
    assert deliver(app, headers, revision)[2]["code"] == "armed"
    # Main's gate and the loopback check refuse these before anything counts.
    assert post(app, headers[1:], encoded(alert()))[0] == 403
    assert post(app, headers, encoded(alert()), ("X-Forwarded-For", "127.0.0.1"))[2]["code"] == "alerts_disabled"
    clock[0] += 30
    for _ in range(11):  # twelve requests a minute in all, accepted or refused
        assert post(app, headers, encoded(alert()))[2]["code"] == "signature_required"
    clock[0] += 29
    status, answer_headers, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (429, "alert_rate_limit")
    # The oldest request leaves the minute first, in one second; the newest in 31.
    assert (answer_headers["cache-control"], answer_headers["retry-after"]) == ("no-store", "1")
    clock[0] += 1
    assert deliver(app, headers, revision)[2]["code"] == "alert_already_seen"


def test_a_freeze_discards_alerts_signed_before_it(home, configured):
    revision, app, headers = configured
    live_gate.engage_kill(home, reason="test", now=NOW)
    frozen = live_gate.freeze_state(home).generation
    status, _, answer = deliver(app, headers, revision, generation=frozen)
    assert (status, answer["code"]) == (409, "kill_switch_engaged")
    live_gate.release_kill(home)
    assert deliver(app, headers, revision)[2]["code"] == "invalid_signature"
    current = live_gate.freeze_state(home).generation
    assert deliver(app, headers, revision, generation=current)[2]["code"] == "alert_already_seen"
    assert not config.load_config(home).armed


@pytest.mark.parametrize("release", [False, True])
def test_a_freeze_during_the_request_leaves_nothing_armed(home, monkeypatch, configured, release):
    from krellbot.application import tradingview_delivery

    revision, app, headers = configured
    snapshot = tradingview_delivery.snapshot_pack

    def freeze_then_snapshot(home, raw):
        live_gate.engage_kill(home, reason="race", now=NOW)
        if release:
            live_gate.release_kill(home)
        return snapshot(home, raw)

    monkeypatch.setattr(tradingview_delivery, "snapshot_pack", freeze_then_snapshot)
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (409, "kill_switch_engaged")
    assert not config.load_config(home).armed


def test_an_unreadable_freeze_state_refuses_without_consuming_the_alert(home, configured):
    revision, app, headers = configured
    freeze = live_gate.kill_path(home).with_name("entry-freeze.json")
    freeze.parent.mkdir(parents=True, exist_ok=True)
    freeze.write_text("{")
    shown = status_of(app, headers)[2]
    assert (shown["generation"], shown["frozen"]) == (None, True)
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (409, "entries_frozen")
    assert not config.load_config(home).armed and not history(home).exists()
    freeze.unlink()
    assert deliver(app, headers, revision)[2]["code"] == "armed"


def test_a_changed_revision_file_never_arms(home, configured):
    revision, app, headers = configured
    StrategyDraftService(home).revision_path(revision).write_text(json.dumps(plan(amount="50")))
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (409, "revision_unavailable")
    assert not config.load_config(home).armed


def test_only_the_verified_revision_bytes_decide_the_arm(home, monkeypatch, configured):
    revision, app, headers = configured
    real = StrategyDraftService.pack_for_arm

    def read_as_it_changed(self, revision_id):  # the file changed between main's read and the verified one
        path, pack = real(self, revision_id)
        return path, {**pack, "markets": [{**pack["markets"][0], "pair": "XXBTZUSD"}]}

    monkeypatch.setattr(StrategyDraftService, "pack_for_arm", read_as_it_changed)
    assert deliver(app, headers, revision)[2]["code"] == "armed"
    (armed,) = config.load_config(home).armed
    assert (armed.pair, armed.pack_sha256) == ("SUIUSD", revision)


def test_a_revision_that_is_not_validated_never_arms(home, monkeypatch, configured):
    _, app, headers = configured
    unchecked = StrategyDraftService(home).create(plan(amount="60"))["revision_id"]
    monkeypatch.setenv("KRELLBOT_TRADINGVIEW_REVISION", unchecked)
    status, _, answer = deliver(app, headers, unchecked)
    assert (status, answer["code"]) == (409, "revision_unavailable")
    assert not config.load_config(home).armed and not history(home).exists()


def test_a_proxied_queried_oversized_or_non_json_alert_is_refused(home, configured):
    revision, app, headers = configured
    body = encoded(alert())
    signed = signature(revision, body)
    for proxy in (("Forwarded", "for=127.0.0.1"), ("X-Forwarded-For", "127.0.0.1"), ("Tailscale-User-Login", "x")):
        status, _, answer = post(app, headers, body, signed, proxy)
        assert (status, answer["code"]) == (403, "alerts_disabled")
        read, _, shown = status_of(app, [*headers, proxy])
        assert (read, shown) == (status, answer)
    for query in ("?mode=live", "?&"):
        status, _, answer = post(app, headers, body, signed, path=PATH + query)
        assert (status, answer["code"]) == (403, "alerts_disabled")
        read, _, shown = status_of(app, headers, path=PATH + query)
        assert (read, shown) == (status, answer)
    remote = from_peer(app, "192.0.2.1")  # main's gate checks headers only; this check reads the peer
    status, _, answer = post(remote, headers, body, signed)
    assert (status, answer["code"]) == (403, "alerts_disabled")
    read, _, shown = status_of(remote, headers)
    assert (read, shown) == (status, answer)
    for content_type in ("text/plain", "application/json; charset=utf-8"):
        status, _, answer = post(app, headers, body, signed, content_type=content_type)
        assert (status, answer["code"]) == (400, "expected_json")
    large = body + b" " * (4097 - len(body))
    status, _, answer = post(app, headers, large, signature(revision, large))
    assert (status, answer["code"]) == (413, "alert_too_large")
    assert not config.load_config(home).armed


def test_an_alert_of_exactly_4_kib_still_arms(home, configured):
    revision, app, headers = configured
    body = encoded(alert())
    body += b" " * (4096 - len(body))
    status, _, answer = post(app, headers, body, signature(revision, body))
    assert (status, answer["code"]) == (200, "armed")


FULL_RECORD = '{"code":"armed","fingerprint":"f","generation":0,"occurred":%s,"revision_id":"r"}'


@pytest.mark.parametrize(
    "stored",
    ['{"occurred":1}', "{", "[]", '{"occurred":true}', *(FULL_RECORD % value for value in ("true", "0", "-1"))],
)
def test_unreadable_alert_history_refuses_without_arming(home, configured, stored):
    revision, app, headers = configured
    path = history(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stored)
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (409, "alert_history_unavailable")
    assert not config.load_config(home).armed and path.read_text() == stored


def test_a_broken_or_busy_alert_store_never_holds_a_persons_arm(home, configured):
    revision, app, headers = configured
    history(home).parent.mkdir(parents=True)
    history(home).write_text("{")
    assert deliver(app, headers, revision)[2]["code"] == "alert_history_unavailable"
    path, _ = StrategyDraftService(home).pack_for_arm(revision)
    with config.home_file_lock(home, ".tradingview.lock") as held:
        assert held
        result = PaperService(home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert result.code == "armed" and len(config.load_config(home).armed) == 1


def test_an_alert_never_changes_an_existing_arm(home, configured):
    revision, app, headers = configured
    path, _ = StrategyDraftService(home).pack_for_arm(revision)
    assert PaperService(home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(500)).code == "armed"
    before = config.load_config(home).armed
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (409, "already_armed")
    assert config.load_config(home).armed == before


def test_an_interrupted_arm_spends_the_alert_and_leaves_its_record_pending(home, monkeypatch, configured):
    revision, app, headers = configured
    arm = PaperService.arm

    def interrupted(self, *args, **kwargs):
        raise OSError("CANARY disk detail")

    monkeypatch.setattr(PaperService, "arm", interrupted)
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (503, "check_paper_status") and "CANARY" not in json.dumps(answer)
    assert json.loads(history(home).read_text())["code"] == "pending"
    monkeypatch.setattr(PaperService, "arm", arm)
    assert deliver(app, headers, revision)[2]["code"] == "alert_already_seen"
    assert not config.load_config(home).armed and not receipts(home)


def test_a_policy_refusal_is_journaled_and_consumes_the_alert(home, configured):
    revision, app, headers = configured
    policy = home / "user-policy.json"
    policy.write_text(
        json.dumps({"schema_version": "1", "allow_paper_arm": False, "allow_live": False, "allow_key_export": False})
    )
    status, _, answer = deliver(app, headers, revision)
    assert (status, answer["code"]) == (409, "user_policy_denied") and answer["message"]
    assert json.loads(history(home).read_text())["code"] == "user_policy_denied"
    policy.unlink()
    assert deliver(app, headers, revision)[2]["code"] == "alert_already_seen"
    (receipt,) = receipts(home)
    assert (receipt["detail"]["actor"], receipt["detail"]["outcome"], receipt["detail"]["code"]) == (
        "tradingview",
        "refused",
        "user_policy_denied",
    )
    assert not config.load_config(home).armed


def test_a_held_alert_lock_refuses_the_alert_and_a_second_app_cannot_repeat_it(home, monkeypatch, configured):
    from krellbot.application import tradingview_delivery

    revision, app, headers = configured
    other, other_headers = start(home)  # a second workstation on the same home
    lock = config.home_file_lock
    monkeypatch.setattr(
        tradingview_delivery, "config", SimpleNamespace(home_file_lock=lambda home, name: lock(home, name, timeout=0))
    )
    with lock(home, ".tradingview.lock") as held:
        assert held
        status, _, answer = deliver(app, headers, revision)
        assert (status, answer["code"]) == (409, "alert_busy")
    assert not config.load_config(home).armed and not history(home).exists()
    assert deliver(app, headers, revision)[2]["code"] == "armed"
    assert deliver(other, other_headers, revision)[2]["code"] == "alert_already_seen"
    assert len(config.load_config(home).armed) == 1


def test_an_alert_that_goes_stale_while_waiting_for_the_lock_never_arms(home, monkeypatch, configured):
    revision, app, headers = configured
    real = config.home_file_lock

    @contextmanager
    def slow(home, filename, **options):
        with real(home, filename, **options) as acquired:
            if filename == ".tradingview.lock":
                app.state.krellbot.clock = lambda: NOW + 2  # two seconds went by while it waited
            yield acquired

    monkeypatch.setattr(config, "home_file_lock", slow)
    status, _, answer = deliver(app, headers, revision, alert(NOW - 59))
    assert (status, answer["code"]) == (400, "invalid_alert_time")
    assert not config.load_config(home).armed and not history(home).exists()


def test_a_draft_that_cannot_be_marked_deployed_still_reports_the_standing_arm(home, monkeypatch, configured):
    revision, app, headers = configured

    def refuse(self, revision_id):
        raise DraftNotRunnable(revision_id, reason="test")

    monkeypatch.setattr(StrategyDraftService, "mark_deployed", refuse)
    assert deliver(app, headers, revision)[:3:2] == (200, {"code": "armed", "mode": "paper"})
    assert len(config.load_config(home).armed) == 1


def test_alert_routes_read_files_and_the_keychain_off_the_event_loop(home, monkeypatch, configured, fresh_keyring):
    from krellbot.api import tradingview as api
    from krellbot.application import tradingview_delivery

    revision, app, headers = configured
    calls = []

    def on_loop():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False
        return True

    def watch(owner, name):
        original = getattr(owner, name)

        def watched(*args, **kwargs):
            calls.append((name, on_loop()))
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, watched)

    for owner, name in ((api, "freeze_state"), (tradingview_delivery, "freeze_state")):
        watch(owner, name)
    watch(fresh_keyring, "get_password")
    watch(PaperService, "arm")
    assert status_of(app, headers)[0] == 200
    assert deliver(app, headers, revision)[2]["code"] == "armed"
    assert {name for name, _ in calls} == {"freeze_state", "get_password", "arm"}
    assert not any(loop for _, loop in calls), calls


class _HeldKeychain:
    """Holds the first keychain read in its worker thread until ``release`` is set, and counts every read."""

    def __init__(self, monkeypatch, keyring):
        self.release = threading.Event()
        self.reads = 0
        self._signal = lambda: None
        real = keyring.get_password

        def get_password(service, username):
            self.reads += 1
            if self.reads == 1:
                self._signal()
                if not self.release.wait(60):
                    raise RuntimeError("the held keychain read was never released")
            return real(service, username)

        monkeypatch.setattr(keyring, "get_password", get_password)

    def inside(self):
        """An event of the running loop, set once the first read is held."""
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        self._signal = lambda: loop.call_soon_threadsafe(event.set)
        return event


def test_alert_requests_take_one_worker_at_a_time_and_give_it_back(home, monkeypatch, configured, fresh_keyring):
    revision, app, headers = configured
    held = _HeldKeychain(monkeypatch, fresh_keyring)
    auth = [("Host", f"127.0.0.1:{TEST_PORT}"), *headers]
    body = encoded(alert())
    signed = [*auth, ("Content-Type", "application/json"), signature(revision, body)]
    seen = {}

    async def scenario():
        inside = held.inside()
        first = asyncio.ensure_future(_request(app, "GET", PATH, auth))
        try:
            await asyncio.wait_for(inside.wait(), 30)
            # Refused at once, in no worker, while the first request's keychain read waits.
            seen["busy"] = [
                await asyncio.wait_for(_request(app, "GET", PATH, auth), 10),
                await asyncio.wait_for(_request(app, "POST", PATH, signed, body), 10),
            ]
            seen["unrelated"] = await asyncio.wait_for(_request(app, "GET", UNRELATED_READ_PATH, auth), 10)
            seen["reads"], seen["held"] = held.reads, not first.done()
        finally:
            held.release.set()
        seen["first"] = await asyncio.wait_for(first, 30)
        seen["next"] = await asyncio.wait_for(_request(app, "POST", PATH, signed, body), 30)

    asyncio.run(scenario())
    for status, answer_headers, raw in seen["busy"]:
        assert (status, json.loads(raw)["code"], answer_headers["cache-control"]) == (409, "alert_busy", "no-store")
    assert seen["unrelated"][0] == 200 and seen["held"] and seen["reads"] == 1
    assert seen["first"][0] == 200
    assert (seen["next"][0], json.loads(seen["next"][2])["code"]) == (200, "armed")


def test_a_cancelled_alert_request_keeps_its_worker_until_the_thread_ends(home, monkeypatch, configured, fresh_keyring):
    revision, app, headers = configured
    held = _HeldKeychain(monkeypatch, fresh_keyring)
    auth = [("Host", f"127.0.0.1:{TEST_PORT}"), *headers]
    body = encoded(alert())
    signed = [*auth, ("Content-Type", "application/json"), signature(revision, body)]
    seen = {}

    async def scenario():
        loop = asyncio.get_running_loop()
        inside = held.inside()
        first = asyncio.ensure_future(_request(app, "POST", PATH, signed, body))
        try:
            await asyncio.wait_for(inside.wait(), 30)
            first.cancel()
            seen["first"] = (await asyncio.gather(first, return_exceptions=True))[0]
            seen["while_it_runs"] = await asyncio.wait_for(_request(app, "GET", PATH, auth), 10)
        finally:
            held.release.set()
        deadline = loop.time() + 30
        while True:
            answer = await asyncio.wait_for(_request(app, "GET", PATH, auth), 30)
            if answer[0] != 409 or loop.time() > deadline:
                break
            await asyncio.sleep(0.01)
        seen["after"] = answer

    asyncio.run(scenario())
    assert isinstance(seen["first"], asyncio.CancelledError), seen["first"]
    assert json.loads(seen["while_it_runs"][2])["code"] == "alert_busy"
    assert seen["after"][0] == 200
    # The cancelled request's alert was still handled to the end, once.
    assert len(config.load_config(home).armed) == 1
    assert json.loads(history(home).read_text())["code"] == "armed"


def test_the_alert_routes_do_not_exist_while_tailscale_serve_is_on(home):
    def paths(**options):
        app = create_app(home, port=TEST_PORT, bootstrap_token="token", **options)
        return {getattr(route, "path", None) for route in app.routes}

    tailnet = TailnetAccess.from_options("https://workstation.example.ts.net", "owner@example.com")
    assert PATH in paths()
    assert PATH not in paths(tailnet_access=tailnet)
