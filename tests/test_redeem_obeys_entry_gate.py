"""Redemption must agree with the tick's decision about the verified licence."""

import pytest

from krellbot import license as kb_license
from krellbot.application import license_activation as activation
from tests.test_m1r_fa_activation import _FakeInstall, _FakeRefresh


@pytest.mark.parametrize("status", ["active", "past_due"])
def test_entry_refusal_prevents_success_message_and_catalogue_install(home, monkeypatch, status):
    reply = {"status": status, "grace_until": "300", "period_end": 200}
    install = _FakeInstall()
    monkeypatch.setattr(activation, "refresh_license", _FakeRefresh(verified=reply))
    monkeypatch.setattr(activation, "install_catalog", install)
    checks = []

    def refuse(cache, *, now):
        checks.append((cache["status"], cache["grace_until"], now))
        return False

    monkeypatch.setattr(kb_license, "entries_allowed", refuse)
    outcome = activation.redeem("fixture-key", home=home, now=250)
    assert outcome == activation.ActivateOutcome("dead", "license not accepted", False)
    assert install.calls == []
    assert checks == [(status, 300, 250)]
    assert reply["grace_until"] == "300"


@pytest.mark.parametrize(
    "status,grace,now,expected",
    [
        ("active", "300", 300, "paid"),
        ("past_due", 300, 300, "grace"),
        ("active", 300, 301, "dead"),
        ("revoked", 300, 250, "dead"),
        ("active", float("inf"), 250, "dead"),
    ],
)
def test_redeem_respects_the_inclusive_grace_deadline(home, monkeypatch, status, grace, now, expected):
    reply = {"status": status, "period_end": 200, "grace_until": grace}
    install = _FakeInstall()
    monkeypatch.setattr(activation, "refresh_license", _FakeRefresh(verified=reply))
    monkeypatch.setattr(activation, "install_catalog", install)
    outcome = activation.redeem("fixture-key", home=home, now=now)
    assert outcome.status == expected
    assert install.calls == ([] if expected == "dead" else ["fixture-key"])


@pytest.mark.parametrize("now,allowed", [(300, True), (301, False)])
def test_redeem_and_settings_agree_on_the_verified_cache_across_expiry(home, monkeypatch, now, allowed):
    from krellbot.application import entitlements
    from tests.test_license_net import _PINNED_PAYLOAD_BYTES, _PINNED_SIG, _RecordingTransport

    transport = _RecordingTransport({"payload": _PINNED_PAYLOAD_BYTES.decode(), "sig": _PINNED_SIG})
    install = _FakeInstall()
    monkeypatch.setattr(activation, "UrllibJsonTransport", lambda: transport)
    monkeypatch.setattr(activation, "install_catalog", install)

    result = activation.redeem("fixture-key", home=home, now=now)
    snapshot = entitlements.snapshot(home, now=now)
    assert len(transport.calls) == 1
    assert entitlements.license_status(home) == snapshot.license.status == "active"
    assert snapshot.license.paid_catalogue_entries_allowed is allowed
    assert result.status == ("paid" if allowed else "dead")
    assert install.calls == (["fixture-key"] if allowed else [])
