"""A Kraken key that cannot read closed orders and trades is refused, and named.

Every Kraken snapshot reads TradesHistory. The order lookups, including the
check each order send runs first, read ClosedOrders whenever the order is
not open (``venues/kraken.py``). ``docs/live-trading.md`` lists the
permission those reads need, Query Closed Orders & Trades, which
GetApiKeyInfo spells ``query-closed-trades``. A key without it used to pass
the key check, alone or with any read-only extra, and preflight then
refused it as "venue unreachable; cannot read balances".

The key check now refuses that key and names the permission, in the words it
uses for any other missing permission. Settings, preflight, the live arm and
the hourly tick each refuse it as they refuse a key without
``modify-trades``, at the key check, before any balance, trade or order is
read or sent. Every refusal the check made before is unchanged, including
that of a key that also lacks a trade permission.

Fake transports, a fake keyring and an isolated ``KRELLBOT_HOME`` only.
"""

from __future__ import annotations

import itertools
import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_kraken import FakeKrakenTransport
from fakes.live_grant import write_grant
from starlette.testclient import TestClient

from krellbot.venues.base import (
    KeyPerms,
    KeyTradeOffError,
    KrakenKeyUnknownPermissionError,
    WithdrawCapableError,
)
from krellbot.venues.kraken import KrakenVenue

KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
CLOSED_TRADES = "query-closed-trades"
# The four permissions the key check required before this one.
TRADE = ("query-funds", "query-open-trades", "modify-trades", "close-trades")
EVERY_REQUIRED = (*TRADE, CLOSED_TRADES)
WITHOUT_MODIFY = tuple(p for p in EVERY_REQUIRED if p != "modify-trades")
# Kraken's funding permissions: each one makes a key withdraw-capable.
FUNDING = ("withdraw-funds", "add-funds", "earn-funds", "add-withdraw-address", "update-withdraw-address")
# The read-only permissions the key check accepts beside the required ones.
# None of them reads closed orders or trades.
READ_ONLY_EXTRAS = ("query-ledger", "export-data", "create-ws-token", "query-affiliate-participants")
# Every non-empty choice of them.
SOME_READ_ONLY_EXTRAS = [
    extras for size in range(1, len(READ_ONLY_EXTRAS) + 1) for extras in itertools.combinations(READ_ONLY_EXTRAS, size)
]
PAIR = "SUIUSD"
TEST_PORT = 8080
ORIGIN = f"http://127.0.0.1:{TEST_PORT}"
TOKEN = "boot-closed-trades-permission"


def _kraken(permissions) -> FakeKrakenTransport:
    """A Kraken account reached with a key that holds ``permissions``.

    Without ``query-closed-trades`` the account answers TradesHistory and
    ClosedOrders with a permission error, as Kraken answers a call the key
    may not make.
    """
    permissions = list(permissions)
    denied = set() if CLOSED_TRADES in permissions else {"TradesHistory", "ClosedOrders"}
    return FakeKrakenTransport(
        api_key_info={"permissions": permissions},
        permission_error_on=denied,
        balances={"USD": "1000", "ZUSD": "1000"},
    )


def _venue(transport: FakeKrakenTransport, home: Path) -> KrakenVenue:
    return KrakenVenue(KEY, SECRET, transport, now_ms=lambda: 1_700_000_000_000_000, min_interval_ms=0, home=home)


def _endpoints(transport: FakeKrakenTransport) -> list[str]:
    return [call.url.rsplit("/", 1)[-1] for call in transport.calls]


def _store_key(keyring) -> None:
    keyring.set_password("krellbot:kraken", "key", KEY)
    keyring.set_password("krellbot:kraken", "secret", SECRET)


def _workstation(home: Path) -> tuple[object, TestClient, dict[str, str]]:
    """The loopback API with a session; Settings may store into the fake keyring."""
    from krellbot.api.app import create_app

    app = create_app(home=home, port=TEST_PORT, bootstrap_token=TOKEN)
    app.state.krellbot.keys_allow_fake_backend = True
    client = TestClient(app, base_url=ORIGIN)
    boot = client.post("/api/v1/session/bootstrap", json={"token": TOKEN}, headers={"Origin": ORIGIN})
    assert boot.status_code == 200, boot.text
    session = boot.cookies.get("krellbot_session") or client.cookies.get("krellbot_session")
    assert session
    headers = {
        "Origin": ORIGIN,
        "X-Krellbot-CSRF": boot.json()["csrf_token"],
        "Cookie": f"krellbot_session={session}",
    }
    return app, client, headers


def _write_pack(home: Path) -> Path:
    body = {
        "schema_version": 1,
        "id": "closed-trades-permission",
        "version": "1.0.0",
        "label": "Closed trades permission",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "kraken", "pair": PAIR}],
    }
    target = home / "closed-trades-permission.json"
    target.write_text(json.dumps(body), encoding="utf-8")
    return target


# ---- the key check ---------------------------------------------------------


def test_the_key_check_refuses_a_key_without_it_and_names_it(home):
    transport = _kraken(TRADE)

    with pytest.raises(KeyTradeOffError) as refused:
        _venue(transport, home).check_key()

    assert str(refused.value) == "kraken key missing required trade permissions: ['query-closed-trades']; refused"
    assert _endpoints(transport) == ["GetApiKeyInfo"]


@pytest.mark.parametrize("extras", SOME_READ_ONLY_EXTRAS, ids="+".join)
def test_read_only_extras_do_not_stand_in_for_it(home, extras):
    """The four trade permissions with any read-only extras passed before; each such key is refused now."""
    with pytest.raises(KeyTradeOffError) as refused:
        _venue(_kraken([*TRADE, *extras]), home).check_key()

    assert str(refused.value) == "kraken key missing required trade permissions: ['query-closed-trades']; refused"


@pytest.mark.parametrize("missing", EVERY_REQUIRED)
def test_each_missing_permission_is_named_the_same_way(home, missing):
    granted = [p for p in EVERY_REQUIRED if p != missing]

    with pytest.raises(KeyTradeOffError) as refused:
        _venue(_kraken(granted), home).check_key()

    assert str(refused.value) == f"kraken key missing required trade permissions: ['{missing}']; refused"


@pytest.mark.parametrize("missing", TRADE)
def test_a_key_that_also_lacks_a_trade_permission_is_refused_as_before(home, missing):
    """The trade permissions are checked first, so the refusal names only the missing one, as it did before."""
    granted = [p for p in TRADE if p != missing]

    with pytest.raises(KeyTradeOffError) as refused:
        _venue(_kraken(granted), home).check_key()

    assert str(refused.value) == f"kraken key missing required trade permissions: ['{missing}']; refused"


@pytest.mark.parametrize("extras", [(), READ_ONLY_EXTRAS], ids=["required-only", "with-read-only-extras"])
def test_a_key_with_every_required_permission_still_passes(home, extras):
    transport = _kraken([*EVERY_REQUIRED, *extras])

    assert _venue(transport, home).check_key() == KeyPerms(can_trade=True, can_withdraw=False)
    assert _endpoints(transport) == ["GetApiKeyInfo"]


@pytest.mark.parametrize("granted", [TRADE, EVERY_REQUIRED], ids=["without-closed-trades", "with-closed-trades"])
@pytest.mark.parametrize("funding", FUNDING)
def test_a_withdraw_capable_key_is_refused_as_before(home, granted, funding):
    with pytest.raises(WithdrawCapableError) as refused:
        _venue(_kraken([*granted, funding]), home).check_key()

    assert type(refused.value) is WithdrawCapableError
    assert str(refused.value) == f"kraken key grants forbidden permissions: ['{funding}']; refused"


@pytest.mark.parametrize("granted", [TRADE, EVERY_REQUIRED], ids=["without-closed-trades", "with-closed-trades"])
def test_an_unrecognised_permission_is_refused_as_before(home, granted):
    with pytest.raises(KrakenKeyUnknownPermissionError) as refused:
        _venue(_kraken([*granted, "transfer-funds"]), home).check_key()

    assert str(refused.value) == "kraken key grants unrecognized permissions: ['transfer-funds']; refused"


# ---- where the workstation checks a key -------------------------------------


def test_settings_refuses_to_store_the_key_as_it_refuses_any_missing_permission(home, fresh_keyring):
    app, client, headers = _workstation(home)

    replies = {}
    for name, permissions in (("closed-trades", TRADE), ("modify-trades", WITHOUT_MODIFY)):
        transport = _kraken(permissions)
        app.state.krellbot.keys_transport = transport
        response = client.post("/api/v1/keys/kraken", json={"key": KEY, "secret": SECRET}, headers=headers)
        assert response.status_code == 200, response.text
        replies[name] = response.json()
        assert _endpoints(transport) == ["GetApiKeyInfo"]

    assert replies["closed-trades"]["status"] == "refused_trade_off"
    assert replies["closed-trades"]["ok"] is False
    assert replies["closed-trades"] == replies["modify-trades"]
    assert fresh_keyring.get_password("krellbot:kraken", "key") is None
    assert fresh_keyring.get_password("krellbot:kraken", "secret") is None


def test_preflight_refuses_the_key_at_the_key_check_not_as_unreachable(home, fresh_keyring):
    _store_key(fresh_keyring)
    app, client, headers = _workstation(home)
    preflight = {
        "schema_version": "1",
        "command": "live.preflight",
        "correlation_id": "closed-trades-preflight",
        "payload": {"account_id": "kraken", "revision_id": "rev-closed-trades", "mode": "sandbox", "venue": "kraken"},
    }

    replies = {}
    for name, permissions in (("closed-trades", TRADE), ("modify-trades", WITHOUT_MODIFY)):
        transport = _kraken(permissions)
        app.state.krellbot.keys_transport = transport
        response = client.post("/api/v1/commands", json=preflight, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        replies[name] = (body["ok"], body["code"], body["message"])
        assert _endpoints(transport) == ["GetApiKeyInfo"]

    assert replies["closed-trades"] == (False, "preflight_blocked", "key permissions refuse live preflight")
    assert replies["closed-trades"] == replies["modify-trades"]


def test_live_arm_refuses_the_key_as_it_refuses_any_missing_permission(
    home, fresh_keyring, live_capable_release, monkeypatch
):
    del live_capable_release
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=PAIR)
    _store_key(fresh_keyring)
    pack_path = _write_pack(home)
    app, client, headers = _workstation(home)
    arm = {
        "schema_version": "1",
        "command": "live.arm",
        "correlation_id": "closed-trades-live-arm",
        "payload": {"pack_path": str(pack_path), "venue": "kraken", "mode": "live", "confirmation": "LIVE"},
    }
    config = home / "config.json"
    before = config.read_bytes() if config.exists() else None

    replies = {}
    for name, permissions in (("closed-trades", TRADE), ("modify-trades", WITHOUT_MODIFY)):
        transport = _kraken(permissions)
        app.state.krellbot.keys_transport = transport
        response = client.post("/api/v1/commands", json=arm, headers=headers)
        assert response.status_code == 403, response.text
        body = response.json()
        replies[name] = (body["ok"], body["code"], body["message"])
        assert _endpoints(transport) == ["GetApiKeyInfo"]

    assert replies["closed-trades"] == (False, "live_arm_key_trade_off", "key lacks required trade permission; refused")
    assert replies["closed-trades"] == replies["modify-trades"]
    assert (config.read_bytes() if config.exists() else None) == before


def test_the_tick_refuses_the_key_before_it_reads_candles_or_the_account(
    home, fresh_keyring, live_capable_release, monkeypatch, capsys
):
    from krellbot.cli import cmd_tick
    from krellbot.config import ArmedPack, Config, save_config

    del live_capable_release
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=PAIR)
    _store_key(fresh_keyring)
    pack_path = _write_pack(home)
    armed = ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id="closed-trades-permission",
        pack_version="1.0.0",
        venue="kraken",
        pair=PAIR,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=None,
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))

    def no_candles(*_args):
        pytest.fail("a refused key must stop the tick before it fetches candles")

    printed = {}
    for name, permissions in (("closed-trades", TRADE), ("modify-trades", WITHOUT_MODIFY)):
        transport = _kraken(permissions)
        assert cmd_tick(["--venue", "kraken"], fetch=no_candles, transport=transport) == 1
        assert _endpoints(transport) == ["GetApiKeyInfo"]
        printed[name] = capsys.readouterr().out

    assert printed["closed-trades"] == printed["modify-trades"]
