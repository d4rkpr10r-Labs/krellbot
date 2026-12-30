"""Doctor must not report an unusable licence cache as active."""

import json

import pytest

from krellbot import doctor
from krellbot import license as kb_license
from krellbot.application import entitlements
from tests.test_doctor_health_aggregation import NOW, _run, synthetic_non_storage  # noqa: F401


@pytest.mark.parametrize(
    "status,grace,expected",
    [
        ("active", float("inf"), "other"),
        ("past_due", True, "other"),
        ("active", str(NOW), "other"),
        ("unknown\noperator text", NOW, "other"),
        ("active", NOW, "active"),
        ("revoked", NOW, "revoked"),
    ],
)
def test_doctor_reports_only_the_cache_status_settings_can_show(home, status, grace, expected):
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps({"status": status, "period_end": 1, "grace_until": grace}).encode()
    path.write_bytes(raw)
    state = entitlements.snapshot(home, now=NOW).license
    assert doctor._license_status(home) == state.status == expected
    assert state.paid_catalogue_entries_allowed is (expected == "active")
    assert path.read_bytes() == raw


@pytest.mark.usefixtures("synthetic_non_storage")
def test_diagnostics_never_echo_an_unrecognized_status(home):
    kb_license.write_cache(home, status="unknown\noperator text", period_end=1, grace_until=NOW)
    for as_json in (True, False):
        _, body = _run(home, as_json=as_json)
        assert "operator text" not in body
        if as_json:
            report = json.loads(body)
            assert report["license_status"] == "other"
            assert "license_status: other" in report["bundle_preview"]
        else:
            assert "license cache: other" in body
