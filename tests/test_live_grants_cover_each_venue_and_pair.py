"""Real workstation routes, independent fake markets, no venue requests."""

import itertools
import json
import multiprocessing
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

from krellbot.application import live_gate as gate
from krellbot.application import live_guardrails as rails
from krellbot.storage import live_marker
from tests import test_live_authorization_api as api
from tests.fakes.live_grant import write_grant
from tests.fixtures.one_grant_per_home import live_gate as old
from tests.fixtures.one_grant_per_home import live_guardrails as old_rails

pytestmark = pytest.mark.usefixtures("live_capable_release")
URL = "/api/v1/operations/live-authorization"
A = ("kraken", "XXBTZUSD")
B = ("kraken", "SUIUSD")
C = ("coinbase", "BTC-USD")
NOW = 1800000000


def market(key):
    return dict(zip(("venue", "pair"), key, strict=True))


def grant(home, key, expiry):
    assert gate.grant_authorization(home, **market(key), expires_at=expiry, confirmation="LIVE", now=NOW).ok


def call(app, headers, method, data):
    status, _, body, _ = api.asgi_call(
        app,
        method=method,
        path=URL,
        headers=[("Host", f"127.0.0.1:{api.TEST_PORT}"), ("Content-Type", "application/json"), *headers],
        body=json.dumps(data).encode(),
    )
    assert status == 200, body
    return json.loads(body)


def rail(home, key, module=rails):
    snap = module.snapshot(home, venue=key[0], pack_data={"markets": [market(key)]}, now=NOW)
    return next(r for r in snap.rails if r.id == "grant_expiry")


@pytest.mark.parametrize("key", [A, C])
def test_only_the_exact_market_can_clear_its_rail(home, key):
    grant(home, key, NOW + 20)
    assert not rail(home, key).blocking
    for other in [(key[0], "other"), ("coinbase" if key == A else "kraken", key[1])]:
        assert rail(home, other).blocking


@pytest.mark.parametrize("actions", list(itertools.permutations("GRE")))
def test_every_order_preserves_a_sibling_expiry(home, actions):
    for i, k in enumerate([A, B, C]):
        grant(home, k, NOW + 10 + i)
    for action in actions:
        if action == "G":
            grant(home, A, NOW + 30)
        elif action == "R":
            assert gate.revoke_authorization(home, **market(A), now=NOW).ok
        else:
            before = gate.auth_path(home).read_bytes()
            assert B not in gate.read_authorization(home, now=NOW + 11)
            assert before == gate.auth_path(home).read_bytes()
        assert C in gate.read_authorization(home, now=NOW + 11)
        assert C not in gate.read_authorization(home, now=NOW + 12)
        assert B in gate.read_authorization(home, now=NOW + 10)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"venue": A[0]},
        {"pair": A[1]},
        *[{**market(A), field: value} for field in ("venue", "pair") for value in ("", " ", False, 1, None, [])],
    ],
)
def test_incomplete_revoke_never_changes_the_file(home, bad):
    grant(home, A, NOW + 10)
    grant(home, B, NOW + 20)
    before = gate.auth_path(home).read_bytes()
    result = gate.revoke_authorization(home, **bad)
    assert not result.ok and result.message
    app = api._build_app(home)
    response = call(app, api._bootstrap(app), "DELETE", bad)
    assert not response["ok"] and response["message"]
    assert gate.auth_path(home).read_bytes() == before


def test_migration_never_normalizes_or_extends_a_legacy_grant(home):
    legacy = ("Kraken ", " SUIUSD")
    path = write_grant(home, **market(legacy), expires_at=NOW + 1)
    assert gate.read_authorization(home, now=NOW) == [legacy]
    grant(home, B, NOW + 20)
    assert json.loads(path.read_bytes())["schema_version"] == "2"
    assert set(gate.read_authorization(home, now=NOW)) == {legacy, B}
    assert gate.read_authorization(home, now=NOW + 1) == [B]
    assert gate.revoke_authorization(home, **market(B), now=NOW).ok
    assert gate.read_authorization(home, now=NOW) == [legacy]


def test_previous_reader_refuses_both_then_can_replace_or_remove(home, monkeypatch):
    monkeypatch.setattr(old_rails, "live_gate", old)
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    grant(home, A, NOW + 10)
    grant(home, C, NOW + 20)
    before = gate.auth_path(home).read_bytes()
    assert old.read_authorization(home, now=NOW) == []
    for key in [A, C]:
        for check in [old.check_live_send, old.check_live_tick]:
            assert (
                check(
                    home, **market(key), now=NOW, **({"entries_paused": False} if check is old.check_live_tick else {})
                ).code
                == "live_not_authorized"
            )
        assert rail(home, key, old_rails).blocking
    assert gate.auth_path(home).read_bytes() == before
    assert old.grant_authorization(home, **market(B), confirmation="LIVE", expires_at=NOW + 10, now=NOW).ok
    assert gate.read_authorization(home, now=NOW) == [B]
    grant(home, C, NOW + 20)
    assert old.revoke_authorization(home).ok
    assert not gate.read_authorization(home, now=NOW)


def test_busy_marker_lock_cannot_rewrite_grants(home, monkeypatch):
    path = write_grant(home, **market(A), expires_at=NOW + 10)
    before = path.read_bytes()
    monkeypatch.setattr(live_marker, "LOCK_TIMEOUT_S", 0.05)
    with live_marker.locked(home), ThreadPoolExecutor(1) as pool:
        result = pool.submit(gate.revoke_authorization, home, **market(A)).result(timeout=5)
        assert not result.ok and "lock" in result.message.lower()
    assert path.read_bytes() == before


def _writer(home, key, expiry, barrier):
    # Spawn starts a fresh interpreter, so use the same test-only fixture seam there.
    with patch("krellbot.release_policy.PAPER_ONLY_RELEASE", False):
        app = api._build_app(home)
        headers = api._bootstrap(app)
        barrier.wait(timeout=45)
        for i in range(3):
            assert call(app, headers, "POST", dict(**market(key), expires_at=expiry + i, confirmation="LIVE"))["ok"]
            if i != 2:
                assert call(app, headers, "DELETE", market(key))["ok"]


@pytest.mark.parametrize("processes", [False, True])
def test_route_writers_preserve_the_third_grant_while_ticks_read(home, processes, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    now = api._now()
    grant(home, A, NOW + 100)
    ctx = multiprocessing.get_context("spawn") if processes else threading
    barrier = ctx.Barrier(3)
    args = [(home, k, now + offset, barrier) for k, offset in [(B, 500), (C, 900)]]
    with ThreadPoolExecutor(2) as pool:
        if processes:
            children = [ctx.Process(target=_writer, args=a) for a in args]
            for child in children:
                child.start()
        else:
            jobs = [pool.submit(_writer, *a) for a in args]
        barrier.wait(timeout=45)
        for _ in range(100):
            assert gate.check_live_tick(home, **market(A), entries_paused=False, now=NOW).ok
            rows = json.loads(gate._grant_io(gate.auth_path(home).read_bytes))["grants"]
            assert len(rows) == len({(row["venue"], row["pair"]) for row in rows})
            assert {**market(A), "expires_at": NOW + 100} in rows
        if processes:
            for child in children:
                child.join(timeout=60)
                assert child.exitcode == 0
        else:
            for job in jobs:
                job.result(timeout=60)
    assert gate.grant_expiry(home, *A, now=NOW) == NOW + 100
    assert gate.grant_expiry(home, *B, now=now) == now + 502
    assert gate.grant_expiry(home, *C, now=now) == now + 902


@pytest.mark.parametrize("fault", ["schema", "operator", "expiry", "pair", "json"])
def test_invalid_legacy_grant_explains_the_need_to_grant_again(home, fault):
    path = write_grant(home, **market(A), expires_at=NOW + 20)
    record = json.loads(path.read_bytes())
    if fault == "pair":
        del record["grants"][0]["pair"]
    elif fault == "operator":
        del record["granted_by"]
    elif fault == "expiry":
        record["expires_at"] = NOW
    elif fault == "schema":
        record["schema_version"] = "99"
    path.write_bytes(b"{" if fault == "json" else json.dumps(record).encode())
    assert gate.authorization_state(home, now=NOW).to_dict()["unreadable"]
    assert gate.read_authorization(home, now=NOW) == []


def test_conflicting_rows_never_authorize_a_market_or_hide_its_neighbour(home):
    grant(home, A, NOW + 10)
    grant(home, B, NOW + 20)
    path = gate.auth_path(home)
    data = json.loads(path.read_bytes())
    data["grants"].append({**market(A), "expires_at": NOW + 30})
    path.write_text(json.dumps(data), encoding="utf-8")
    assert gate.read_authorization(home, now=NOW) == [B]


def test_first_revoke_keeps_the_other_legacy_market_at_original_expiry(home):
    path = write_grant(home, **market(A), expires_at=NOW + 10)
    data = json.loads(path.read_bytes())
    data["grants"].append(market(B))
    path.write_text(json.dumps(data), encoding="utf-8")
    assert gate.revoke_authorization(home, **market(A), now=NOW).ok
    assert json.loads(path.read_bytes())["schema_version"] == "2"
    assert gate.read_authorization(home, now=NOW) == [B]
    assert not gate.read_authorization(home, now=NOW + 10)


def test_duplicate_field_does_not_erase_an_unrelated_grant(home):
    path = gate.auth_path(home)
    path.write_bytes(
        b'{"schema_version":"2","granted_by":"operator","grants":['
        b'{"venue":"kraken","pair":"XXBTZUSD","expires_at":1800000010},'
        b'{"venue":"coinbase","pair":"BTC-USD","expires_at":1800000100,"expires_at":1800000200}]}'
    )
    assert gate.read_authorization(home, now=NOW) == [A]
    grant(home, B, NOW + 20)
    assert gate.read_authorization(home, now=NOW) == [A, B]


def test_restore_cannot_race_a_grant_writer_and_resurrect_archived_permission(home, monkeypatch):
    write_grant(home, **market(A), expires_at=NOW + 10)
    monkeypatch.setattr(live_marker, "LOCK_TIMEOUT_S", 0.05)
    with live_marker.locked(home), ThreadPoolExecutor(1) as pool, pytest.raises(OSError):
        pool.submit(gate._drop_saved_grant, home).result(timeout=5)
    gate._drop_saved_grant(home)
    assert not gate.read_authorization(home, now=NOW)


def test_bodyless_delete_refuses_even_with_only_one_grant(home):
    grant(home, A, NOW + 20)
    before = gate.auth_path(home).read_bytes()
    app = api._build_app(home)
    status, _, body, _ = api._delete(app, URL, api._bootstrap(app))
    assert status == 200
    result = json.loads(body)
    assert not result["ok"] and result["message"]
    assert gate.auth_path(home).read_bytes() == before
