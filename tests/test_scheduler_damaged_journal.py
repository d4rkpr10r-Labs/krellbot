"""An unreadable journal line cannot take down scheduler startup or certify readiness."""

import json

import pytest

from krellbot import cli, doctor
from krellbot.service import container

HOUR = 1_699_999_200
RECENT = b'{"kind":"tick","ts":1699999190}\n'


def _write(home, data):
    path = home / "journal" / "2026-12.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.mark.parametrize(
    "bad", [b"\xff", b"[" * 5000 + b"]" * 5000, b"null", b'{"kind":"tick","ts":1e400}', b'{"kind":"tick","ts":"bad"}']
)
def test_status_preserves_recent_tick_on_either_side_of_damage(home, monkeypatch, capsys, bad):
    monkeypatch.setattr(cli, "_now_seconds_tick", lambda: HOUR)
    old = b'{"kind":"tick","ts":123}\n'
    for data in (old + bad + b"\n" + RECENT, RECENT + bad + b"\n" + old):
        path = _write(home, data)
        assert cli.cmd_service_status(home=home, write_root=home) == 0
        status = json.loads(capsys.readouterr().out)
        assert status["last_tick_age_s"] == 10
        assert status["last_tick_stale"] is False
        assert path.read_bytes() == data


@pytest.mark.parametrize("last,expected", [(RECENT, []), (b"", ["tick"]), (b'{"kind":"tick","ts":123}\n', ["tick"])])
def test_scheduler_keeps_catch_up_policy_and_first_heartbeat(home, last, expected):
    _write(home, b"\xff\n" + last)
    now = HOUR + 120
    calls = []

    def sleep(seconds):
        nonlocal now
        now += seconds

    assert (
        container.run_loop(
            home,
            tick=lambda: calls.append("tick") or 0,
            heartbeat=lambda: calls.append("heartbeat") or 0,
            clock=lambda: now,
            sleep=sleep,
            stopping=lambda: now >= HOUR + 901,
            log=lambda line: None,
        )
        == 0
    )
    assert calls == [*expected, "heartbeat"]


@pytest.mark.parametrize("bad", [b"\xff", b"[" * 5000 + b"]" * 5000, b'{"kind":"tick","ts":{}}', b"broken"])
def test_doctor_warns_without_certifying_incomplete_history_and_recovers(home, monkeypatch, bad):
    monkeypatch.setattr(doctor, "_keychain_backend", lambda: ("fake", None))
    monkeypatch.setattr(
        doctor, "_keys_status", lambda _: {"kraken": {"present": True, "trade": True, "withdraw": False}}
    )
    monkeypatch.setattr(doctor, "_ui_bind_available", lambda: True)

    def report():
        return json.loads(doctor.run(home=home, write_root=home, clock=lambda: HOUR, as_json=True)[1])

    data = RECENT + bad + b"\n"
    path = _write(home, data)
    result = report()
    assert result["last_tick_age_s"] == 10
    assert result["install_ready"] is True
    assert result["trading_ready"] is False
    assert result["projection_status"] != "match"
    assert "journal history incomplete" in result["warnings"]
    assert path.read_bytes() == data
    path.write_bytes(RECENT)
    assert report()["trading_ready"] is True


def test_damage_between_freshness_and_ledger_reads_cannot_pass_as_a_match(home, fresh_keyring, monkeypatch):
    path = _write(home, RECENT)
    compare = doctor.import_legacy.compare_legacy_projection

    def damaged_during_check(home):
        path.write_bytes(RECENT + b"\xff\n")
        return compare(home)

    monkeypatch.setattr(doctor.import_legacy, "compare_legacy_projection", damaged_during_check)
    code, body = doctor.run(home=home, write_root=home, clock=lambda: HOUR, as_json=True)
    result = json.loads(body)
    assert code == 1
    assert result["projection_status"] == "not_compared"
    assert "journal history incomplete" in result["warnings"]
    assert result["trading_ready"] is False
