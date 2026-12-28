"""Unreadable verified licence dates are refused before the cache is replaced."""

import pytest

from tests.test_license_net import _PINNED_OBJECT, _RecordingTransport


@pytest.mark.parametrize("field", ["period_end", "grace_until"])
def test_redeem_refuses_an_overflowing_verified_date_without_replacing_the_cache(home, monkeypatch, field):
    from krellbot import license
    from krellbot.application import license_activation

    cache = license.write_cache(home, status="active", period_end=40, grace_until=300)
    before = cache.read_bytes()
    transport = _RecordingTransport({"payload": "fixture", "sig": "fixture"})
    monkeypatch.setattr(license, "verify_signed", lambda *_: {**_PINNED_OBJECT, field: float("inf")})
    monkeypatch.setattr(
        license_activation,
        "refresh_license",
        lambda path, key, *, now: license.refresh(
            path, key=key, url="https://store.invalid/activate", transport=transport, now=now
        ),
    )
    monkeypatch.setattr(license_activation, "install_catalog", lambda *_: pytest.fail("unusable licence installed"))

    outcome = license_activation.redeem("fixture-key", home=home, now=1)

    assert outcome == license_activation.ActivateOutcome("dead", "license not accepted", catalog_downloaded=False)
    assert len(transport.calls) == 1
    assert cache.read_bytes() == before
