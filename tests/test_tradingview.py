"""A signed local alert can arm only the explicitly selected paper revision."""

import hmac
import json
from datetime import datetime, timezone

import pytest

from krellbot import config
from krellbot.application import live_gate
from krellbot.application.strategy import StrategyDraftService
from tests.test_ns06_api import _default_host_header, _post_json, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app
from tests.test_recurring_spot_orders import fixture, plan, step

PATH = "/api/v1/alerts/tradingview"
NOW = fixture.NOW_S
KEY = "b" * 64
RULE = "sui-start"


def alert(ts=NOW, **fields):
    return {
        "schema_version": "1",
        "rule_id": RULE,
        "ticker": "KRAKEN:SUIUSD",
        "signal": "entry",
        "occurred_at": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **fields,
    }


def delivery(revision, data=None, generation=0):
    data = alert() if data is None else data
    prefix = f"tradingview.paper.v1\n{revision}\n1000\n{generation}\n".encode()
    signature = hmac.digest(bytes.fromhex(KEY), prefix + json.dumps(data).encode(), "sha256").hex()
    return ("X-Krellbot-Signature", signature)


def start(home):
    app = _build_app(home)
    app.state.krellbot.clock = lambda: NOW
    return app, _auth_headers(*_bootstrap_session(app))


@pytest.fixture
def configured(home, monkeypatch, fresh_keyring):
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    drafts = StrategyDraftService(home)
    revision = drafts.create(plan())["revision_id"]
    assert drafts.validate(revision)["runnable"]
    for key, value in {"REVISION": revision, "SECRET": KEY, "BALANCE": "1000", "RULE": RULE}.items():
        monkeypatch.setenv("KRELLBOT_TRADINGVIEW_" + key, value)
    return revision, *start(home)


def test_disabled_or_unsigned_delivery_is_forbidden(home, monkeypatch, configured):
    revision, app, headers = configured
    assert _post_json(app, PATH, alert(), headers=headers)[0] == 403
    monkeypatch.delenv("KRELLBOT_TRADINGVIEW_REVISION")
    app, headers = start(home)
    assert _post_json(app, PATH, alert(), headers=[*headers, delivery(revision)])[0] == 403
    assert not config.load_config(home).armed


def test_authenticated_alert_arms_exact_paper_revision_and_ticks_once(home, monkeypatch, configured):
    revision, app, headers = configured
    status, _, raw, _ = asgi_call(app, method="GET", path=PATH, headers=_default_host_header() + headers)
    state = json.loads(raw)
    assert status == 200 and state["revision_id"] == revision and state["generation"] == 0
    assert KEY not in str(state)
    signature = delivery(revision)
    for i in range(3):
        assert _post_json(app, PATH, alert(), headers=[*headers[:i], *headers[i + 1 :], signature])[0] == 403
    status, _, response, _ = _post_json(app, PATH, alert(), headers=[*headers, signature])
    assert status == 200 and json.loads(response)["code"] == "armed"
    (armed,) = config.load_config(home).armed
    assert armed.mode == "paper" and armed.venue == "kraken" and armed.pair == "SUIUSD"
    assert armed.pack_sha256 == revision
    assert StrategyDraftService(home).get(revision)["state"] == "deployed"
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    assert len(fixture._wallet(home, "kraken")["recent_fills"]) == 1
    receipts = "".join(f.read_text() for f in (home / "journal").glob("*.jsonl"))
    assert "tradingview" in receipts and "armed" in receipts
    assert KEY not in receipts and signature[1] not in receipts
    restarted, auth = start(home)
    for data in (alert(), alert(NOW - 1)):
        status, _, raw, _ = _post_json(restarted, PATH, data, headers=[*auth, delivery(revision, data)])
        assert status == 409 and json.loads(raw)["code"] == "alert_already_seen"


@pytest.mark.parametrize(
    "data",
    [
        alert(NOW - 61),
        alert(NOW + 1),
        alert(mode="live"),
        alert(rule_id="foreign"),
        alert(ticker="KRAKEN:BTCUSD"),
        alert(signal="exit"),
    ],
)
def test_signed_but_wrong_alert_never_arms(home, configured, data):
    revision, app, headers = configured
    assert _post_json(app, PATH, data, headers=[*headers, delivery(revision, data)])[0] == 400
    assert not config.load_config(home).armed


def test_duplicate_signature_tampering_and_rate_limit(home, configured):
    revision, app, headers = configured
    signature = delivery(revision)
    assert _post_json(app, PATH, alert(), headers=[*headers, signature, signature])[0] == 403
    for _ in range(11):
        assert _post_json(app, PATH, alert(NOW - 1), headers=[*headers, signature])[0] == 403
    assert _post_json(app, PATH, alert(), headers=[*headers, signature])[0] == 429
    assert not config.load_config(home).armed


def test_freeze_and_release_discard_all_signed_prior_alerts(home, configured):
    revision, app, headers = configured
    signature = delivery(revision)
    live_gate.engage_kill(home, reason="test", now=NOW)
    frozen = live_gate.freeze_state(home)
    assert (
        _post_json(app, PATH, alert(), headers=[*headers, delivery(revision, generation=frozen.generation)])[0] == 409
    )
    live_gate.release_kill(home)
    assert _post_json(app, PATH, alert(), headers=[*headers, signature])[0] == 403
    current = live_gate.freeze_state(home).generation
    assert _post_json(app, PATH, alert(), headers=[*headers, delivery(revision, generation=current)])[0] == 409
    assert not config.load_config(home).armed


def test_unchanged_revision_and_state_are_mandatory(home, configured):
    revision, app, headers = configured
    path = StrategyDraftService(home).revision_path(revision)
    path.write_text(json.dumps(plan(amount="50")))
    assert _post_json(app, PATH, alert(), headers=[*headers, delivery(revision)])[0] == 409
    assert not config.load_config(home).armed


def test_signed_alert_still_refuses_proxies_queries_and_oversized_messages(home, configured):
    revision, app, headers = configured
    auth = [*headers, delivery(revision)]
    assert _post_json(app, PATH, alert(), headers=[*auth, ("Forwarded", "for=127.0.0.1")])[0] == 403
    assert _post_json(app, PATH + "?mode=live", alert(), headers=auth)[0] == 403
    assert _post_json(app, PATH, alert(extra="x" * 4096), headers=auth)[0] == 413
    assert not config.load_config(home).armed


def test_freeze_racing_with_snapshot_cancels_before_arm(home, monkeypatch, configured):
    from krellbot.application import tradingview_delivery

    revision, app, headers = configured
    snapshot = tradingview_delivery.snapshot_pack

    def race(home, raw):
        live_gate.engage_kill(home, reason="race", now=NOW)
        live_gate.release_kill(home)
        return snapshot(home, raw)

    monkeypatch.setattr(tradingview_delivery, "snapshot_pack", race)
    assert _post_json(app, PATH, alert(), headers=[*headers, delivery(revision)])[0] == 409
    assert not config.load_config(home).armed


def test_corrupt_ledger_cannot_enable_replay(home, configured):
    revision, app, headers = configured
    from hashlib import sha256

    path = home / "journal" / "tradingview-v1" / (sha256(RULE.encode()).hexdigest() + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"occurred":1}')
    assert _post_json(app, PATH, alert(), headers=[*headers, delivery(revision)])[0] == 409
    assert not config.load_config(home).armed


def test_policy_refusal_is_journaled_and_consumes_the_alert(home, configured):
    revision, app, headers = configured
    policy = home / "user-policy.json"
    policy.write_text(
        json.dumps({"schema_version": "1", "allow_paper_arm": False, "allow_live": False, "allow_key_export": False})
    )
    auth = [*headers, delivery(revision)]
    assert _post_json(app, PATH, alert(), headers=auth)[0] == 409
    policy.unlink()
    assert _post_json(app, PATH, alert(), headers=auth)[0] == 409
    assert not config.load_config(home).armed


def test_utc_timestamp_is_accepted_with_python_310_isoformat(home, configured, monkeypatch):
    from krellbot.application import tradingview_delivery

    class LegacyDateTime(datetime):
        @classmethod
        def fromisoformat(cls, text):
            if text.endswith("Z"):
                raise ValueError
            return super().fromisoformat(text)

    monkeypatch.setattr(tradingview_delivery, "datetime", LegacyDateTime)
    revision, app, headers = configured
    assert _post_json(app, PATH, alert(), headers=[*headers, delivery(revision)])[0] == 200
    assert len(config.load_config(home).armed) == 1
