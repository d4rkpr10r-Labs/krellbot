"""The workstation arms live on each qualified live venue.

Web ``live.arm`` takes every venue in ``QUALIFIED_LIVE_VENUES``: Kraken and
Coinbase (D16). A venue outside it is refused with
``live_arm_venue_unsupported``, as before. From a pack that lists both
venues' markets, in either order, it arms the pair listed for the venue
chosen.

Taking a venue opens no other gate. Each case below changes exactly one thing
from an arm that succeeds, and refuses a Coinbase arm exactly as it refuses a
Kraken arm:

* the paper-only release, as shipped;
* ``allow_live`` off in the user policy;
* a typed confirmation other than ``LIVE``;
* a strategy without a stop;
* a strategy whose ``max_account_pct`` is zero or missing;
* the kill switch;
* ``KRELLBOT_ENABLE_LIVE`` not ``"1"``;
* no unexpired grant for that exact venue and pair;
* the key probe: no key, a key that can withdraw or cannot trade, or a venue
  that does not answer;
* the loopback API's host, origin, session and CSRF checks.

Deploy's guardrails, which now offer each qualified venue too, answer for
the venue chosen.

Fake transports, a fake keyring and an isolated ``KRELLBOT_HOME`` only.
``PAPER_ONLY_RELEASE`` is lifted only through the ``live_capable_release``
fixture. Every case checks that no order request reached a transport.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport
from fakes.fake_kraken import FakeKrakenTransport
from fakes.live_grant import write_grant

from krellbot import release_policy
from krellbot.api import app as api_app
from krellbot.application import live_gate, live_guardrails, user_policy
from krellbot.application.distribution_venues import PAPER_ONLY_VENUES, QUALIFIED_LIVE_VENUES
from krellbot.application.live_preflight import SUPPORTED_PREFLIGHT_VENUES
from krellbot.storage import live_marker
from tests.test_ns06_api import TEST_PORT, _build_app, _post_json, _session_from_cookies, asgi_call

# D16's live venues, spelled out, so a constant that lost one cannot pass these tests vacuously.
D16_LIVE_VENUES = ("kraken", "coinbase")

HOST = f"127.0.0.1:{TEST_PORT}"
ORIGIN = f"http://127.0.0.1:{TEST_PORT}"
BOOTSTRAP_TOKEN = "boot-web-live-arm-venues"

KRAKEN_TEST_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_TEST_SECRET_B64 = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
KRAKEN_TRADE_ONLY_PERMISSIONS = (
    "query-funds",
    "query-open-trades",
    "modify-trades",
    "close-trades",
    "query-closed-trades",
)
# Kraken endpoints that place, change or cancel an order.
KRAKEN_ORDER_ENDPOINTS = frozenset(
    {
        "AddOrder",
        "AddOrderBatch",
        "EditOrder",
        "AmendOrder",
        "CancelOrder",
        "CancelOrderBatch",
        "CancelAll",
        "CancelAllOrdersAfter",
    }
)

COINBASE_TEST_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_TEST_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="

CREDENTIAL_ENV = tuple(
    f"KRELLBOT_{venue.upper()}_{part}"
    for venue in (*D16_LIVE_VENUES, "binance")
    for part in ("KEY", "SECRET", "KEYFILE")
)


# ---------------------------------------------------------------------------
# Fake venues
# ---------------------------------------------------------------------------


class _UnreachableKraken(FakeKrakenTransport):
    """Records each private call, then fails as a dropped connection does."""

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        super().post(url, form, headers)
        raise OSError("fake kraken unreachable")


def _kraken_transport(key_state: str) -> FakeKrakenTransport:
    if key_state == "unreachable":
        return _UnreachableKraken()
    permissions = {
        "trade_only": KRAKEN_TRADE_ONLY_PERMISSIONS,
        "withdraw_capable": (*KRAKEN_TRADE_ONLY_PERMISSIONS, "withdraw-funds"),
        "cannot_trade": ("query-funds",),
    }[key_state]
    return FakeKrakenTransport(api_key_info={"permissions": list(permissions)})


def _coinbase_transport(key_state: str) -> FakeCoinbaseTransport:
    if key_state == "unreachable":
        return FakeCoinbaseTransport(raise_on_get={"key_permissions"})
    can_trade, can_transfer = {
        "trade_only": (True, False),
        "withdraw_capable": (True, True),
        "cannot_trade": (False, False),
    }[key_state]
    # Get API Key Permissions answers one object for the key.
    return FakeCoinbaseTransport(
        key_permissions={
            "can_view": True,
            "can_trade": can_trade,
            "can_transfer": can_transfer,
            "portfolio_uuid": "fake-portfolio",
            "portfolio_type": "DEFAULT",
        }
    )


def _kraken_endpoint(call) -> str:
    return call.url.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class LiveVenue:
    name: str
    pair: str
    key: str
    secret: str
    transport: Callable[[str], object]
    # True when the key probe reached this venue's transport.
    probed: Callable[[object], bool]
    # Every request that would place, change or cancel an order.
    order_requests: Callable[[object], list[str]]

    def calls(self, transport) -> list[str]:
        """Every request the venue's transport saw."""
        return [call.url for call in transport.calls] + list(getattr(transport, "gets", []))


KRAKEN = LiveVenue(
    name="kraken",
    pair="XXBTZUSD",
    key=KRAKEN_TEST_KEY,
    secret=KRAKEN_TEST_SECRET_B64,
    transport=_kraken_transport,
    probed=lambda t: any(_kraken_endpoint(call) == "GetApiKeyInfo" for call in t.calls),
    order_requests=lambda t: [call.url for call in t.calls if _kraken_endpoint(call) in KRAKEN_ORDER_ENDPOINTS],
)
COINBASE = LiveVenue(
    name="coinbase",
    pair="BTC-USD",
    key=COINBASE_TEST_KEY,
    secret=COINBASE_TEST_SECRET,
    transport=_coinbase_transport,
    probed=lambda t: any(call.method == "GET" and "key_permissions" in call.url for call in t.calls),
    # Every Coinbase request that places, edits or cancels an order is a POST.
    order_requests=lambda t: [call.url for call in t.calls if call.method == "POST"],
)
LIVE_VENUES = {venue.name: venue for venue in (KRAKEN, COINBASE)}


def _other(venue: LiveVenue) -> LiveVenue:
    return COINBASE if venue is KRAKEN else KRAKEN


# ---------------------------------------------------------------------------
# One arm attempt, with exactly one gate changed
# ---------------------------------------------------------------------------


def _nothing(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del home, monkeypatch, venue


def _deny_live_in_user_policy(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del monkeypatch, venue
    user_policy.save_policy(
        home,
        {"schema_version": "1", "allow_paper_arm": True, "allow_live": False, "allow_key_export": False},
    )


def _engage_kill_switch(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del monkeypatch, venue
    live_gate.engage_kill(home, reason="operator stop", now=int(time.time()))


def _unset_enable_live(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del home, venue
    monkeypatch.delenv("KRELLBOT_ENABLE_LIVE", raising=False)


def _enable_live_zero(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del home, venue
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "0")


def _remove_grant(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del monkeypatch, venue
    live_gate.auth_path(home).unlink()


def _expire_grant(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del monkeypatch
    write_grant(home, venue=venue.name, pair=venue.pair, expires_at=int(time.time()) - 1)


def _grant_another_pair(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del monkeypatch
    write_grant(home, venue=venue.name, pair=_other(venue).pair)


def _grant_the_other_venue(home: Path, monkeypatch: pytest.MonkeyPatch, venue: LiveVenue) -> None:
    del monkeypatch
    write_grant(home, venue=_other(venue).name, pair=venue.pair)


@dataclass(frozen=True)
class Gate:
    id: str
    code: str
    breaks: Callable[[Path, pytest.MonkeyPatch, LiveVenue], None] = _nothing
    confirmation: str = "LIVE"
    stop_pct: int = 50
    # None leaves max_account_pct out of the pack.
    max_account_pct: int | None = 100
    key_state: str = "trade_only"
    key_stored: bool = True
    # True when the refusal is the key probe's verdict on the venue.
    probes_the_venue: bool = False


EVERY_GATE_OPEN = Gate("every_gate_open", "armed")

GATES = (
    Gate("user_policy_denies_live", user_policy.CODE_POLICY_DENIED, breaks=_deny_live_in_user_policy),
    Gate("confirmation_is_not_LIVE", live_gate.CODE_CONFIRMATION_REQUIRED, confirmation="live"),
    Gate("strategy_has_no_stop", live_guardrails.CODE_STOP_REQUIRED, stop_pct=0),
    Gate("max_account_pct_is_0", live_guardrails.CODE_MAX_ACCOUNT_PCT, max_account_pct=0),
    Gate("max_account_pct_missing", live_guardrails.CODE_MAX_ACCOUNT_PCT, max_account_pct=None),
    Gate("kill_switch_engaged", live_gate.CODE_KILL_SWITCH, breaks=_engage_kill_switch),
    Gate("enable_live_unset", live_gate.CODE_LIVE_DISABLED, breaks=_unset_enable_live),
    Gate("enable_live_is_0", live_gate.CODE_LIVE_DISABLED, breaks=_enable_live_zero),
    Gate("no_grant", live_gate.CODE_LIVE_NOT_AUTHORIZED, breaks=_remove_grant),
    Gate("grant_expired", live_gate.CODE_LIVE_NOT_AUTHORIZED, breaks=_expire_grant),
    Gate("grant_names_another_pair", live_gate.CODE_LIVE_NOT_AUTHORIZED, breaks=_grant_another_pair),
    Gate("grant_names_the_other_venue", live_gate.CODE_LIVE_NOT_AUTHORIZED, breaks=_grant_the_other_venue),
    Gate("no_key_stored", api_app.CODE_LIVE_ARM_KEY_MISSING, key_stored=False),
    Gate(
        "key_can_withdraw",
        api_app.CODE_LIVE_ARM_KEY_WITHDRAW_CAPABLE,
        key_state="withdraw_capable",
        probes_the_venue=True,
    ),
    Gate(
        "key_cannot_trade",
        api_app.CODE_LIVE_ARM_KEY_TRADE_OFF,
        key_state="cannot_trade",
        probes_the_venue=True,
    ),
    Gate(
        "venue_unreachable",
        api_app.CODE_LIVE_ARM_KEY_UNREACHABLE,
        key_state="unreachable",
        probes_the_venue=True,
    ),
)


@dataclass
class Attempt:
    home: Path
    status: int
    body: dict
    armed_state_before: tuple[bytes | None, bytes | None]
    transport: object

    @property
    def armed_state_changed(self) -> bool:
        return _armed_state(self.home) != self.armed_state_before


@pytest.fixture(autouse=True)
def _no_ambient_credentials_or_live_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keys come from the fake keyring only, and each test sets the live flag itself."""
    for name in (*CREDENTIAL_ENV, "KRELLBOT_ENABLE_LIVE"):
        monkeypatch.delenv(name, raising=False)


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def _armed_state(home: Path) -> tuple[bytes | None, bytes | None]:
    """What a live arm writes: the armed config and the live-state marker."""
    return _read(home / "config.json"), _read(live_marker.marker_path(home))


def _write_pack(
    home: Path,
    venue: LiveVenue,
    *,
    stop_pct: int = 50,
    max_account_pct: int | None = 100,
    markets: tuple[LiveVenue, ...] | None = None,
) -> Path:
    """Write a pack for ``venue`` that lists ``venue``'s market, or each of ``markets`` in that order.

    ``max_account_pct=None`` leaves it out of the pack's risk block.
    """
    risk: dict[str, object] = {"max_account_pct": max_account_pct, "stop": {"type": "pct", "pct": stop_pct}}
    if max_account_pct is None:
        del risk["max_account_pct"]
    listed = (venue,) if markets is None else markets
    body = {
        "schema_version": 1,
        "id": f"{venue.name}-live-arm",
        "version": "1.0.0",
        "label": f"{venue.name} live arm",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": risk,
        "markets": [{"venue": market.name, "pair": market.pair} for market in listed],
    }
    target = home / f"{venue.name}-live-arm.json"
    target.write_text(json.dumps(body), encoding="utf-8")
    return target


def _store_key(keyring, venue: LiveVenue) -> None:
    keyring.set_password(f"krellbot:{venue.name}", "key", venue.key)
    keyring.set_password(f"krellbot:{venue.name}", "secret", venue.secret)


def _workstation(home: Path, transport: object):
    app = _build_app(home, bootstrap_token=BOOTSTRAP_TOKEN)
    app.state.krellbot.keys_transport = transport
    app.state.krellbot.keys_allow_fake_backend = True
    return app


def _session(app) -> dict[str, str]:
    """Bootstrap a workstation session: the headers a signed-in browser tab sends."""
    status, _headers, body, cookies = _post_json(
        app,
        "/api/v1/session/bootstrap",
        {"token": BOOTSTRAP_TOKEN},
        headers=[("Origin", ORIGIN)],
    )
    assert status == 200, body
    return {
        "Origin": ORIGIN,
        "X-Krellbot-CSRF": json.loads(body)["csrf_token"],
        "Cookie": f"krellbot_session={_session_from_cookies(cookies)}",
    }


def _post(app, path: str, payload: dict, session: dict[str, str], *, host: str = HOST) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8")
    headers = [
        ("Host", host),
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(body))),
        *session.items(),
    ]
    status, _headers, raw, _cookies = asgi_call(app, method="POST", path=path, body=body, headers=headers)
    return status, json.loads(raw)


def _arm(
    app,
    session: dict[str, str],
    *,
    venue: str,
    pack: Path,
    confirmation: str = "LIVE",
    host: str = HOST,
) -> tuple[int, dict]:
    payload = {
        "schema_version": "1",
        "command": "live.arm",
        "correlation_id": "web-live-arm-venue",
        "payload": {"pack_path": pack.name, "venue": venue, "mode": "live", "confirmation": confirmation},
    }
    return _post(app, "/api/v1/commands", payload, session, host=host)


def _attempt(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    keyring,
    venue: LiveVenue,
    gate: Gate,
) -> Attempt:
    """Open every gate for ``venue``, change only ``gate``, then send one web live arm."""
    home = root / venue.name
    home.mkdir()
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=venue.name, pair=venue.pair)
    if gate.key_stored:
        _store_key(keyring, venue)
    pack = _write_pack(home, venue, stop_pct=gate.stop_pct, max_account_pct=gate.max_account_pct)
    gate.breaks(home, monkeypatch, venue)

    transport = venue.transport(gate.key_state)
    app = _workstation(home, transport)
    session = _session(app)
    before = _armed_state(home)
    status, body = _arm(app, session, venue=venue.name, pack=pack, confirmation=gate.confirmation)
    return Attempt(home=home, status=status, body=body, armed_state_before=before, transport=transport)


def _venue_neutral(body: dict, venue: LiveVenue) -> dict:
    """``body`` with this venue's name and pair replaced, to compare refusals across venues."""

    def neutral(value: object) -> object:
        if isinstance(value, str):
            return value.replace(venue.pair, "<pair>").replace(venue.name, "<venue>")
        return value

    return {key: neutral(value) for key, value in body.items()}


# ---------------------------------------------------------------------------
# 1. The venue check takes each qualified live venue
# ---------------------------------------------------------------------------


def test_web_live_arm_takes_exactly_the_qualified_live_venues() -> None:
    assert set(D16_LIVE_VENUES) <= QUALIFIED_LIVE_VENUES
    assert live_gate.WEB_LIVE_ARM_VENUES == QUALIFIED_LIVE_VENUES
    # Each venue the arm takes can be preflighted first.
    assert live_gate.WEB_LIVE_ARM_VENUES <= SUPPORTED_PREFLIGHT_VENUES


@pytest.mark.parametrize("venue", sorted(QUALIFIED_LIVE_VENUES))
def test_web_live_arm_venue_check_accepts_each_qualified_live_venue(venue: str) -> None:
    assert live_gate.check_web_live_arm_venue(venue) is None


@pytest.mark.parametrize("venue", D16_LIVE_VENUES)
def test_web_live_arm_venue_check_accepts_kraken_and_coinbase(venue: str) -> None:
    assert live_gate.check_web_live_arm_venue(venue) is None


@pytest.mark.parametrize("venue", D16_LIVE_VENUES)
def test_the_workstation_arms_live_on_each_qualified_venue(
    home: Path,
    fresh_keyring,
    live_capable_release,
    monkeypatch: pytest.MonkeyPatch,
    venue: str,
) -> None:
    del live_capable_release
    live_venue = LIVE_VENUES[venue]
    attempt = _attempt(home, monkeypatch, fresh_keyring, live_venue, EVERY_GATE_OPEN)

    assert attempt.status == 200, attempt.body
    assert attempt.body["code"] == "armed"
    assert attempt.body["ok"] is True
    assert attempt.body["venue"] == live_venue.name
    assert attempt.body["pair"] == live_venue.pair
    config = json.loads((attempt.home / "config.json").read_text(encoding="utf-8"))
    assert [(arm["venue"], arm["pair"], arm["mode"]) for arm in config["armed"]] == [
        (live_venue.name, live_venue.pair, "live")
    ]
    # The key was checked on this venue, and arming sent no order.
    assert live_venue.probed(attempt.transport)
    assert live_venue.order_requests(attempt.transport) == []


@pytest.mark.parametrize("listed_first", D16_LIVE_VENUES, ids=lambda name: f"{name}_listed_first")
@pytest.mark.parametrize("venue", D16_LIVE_VENUES, ids=lambda name: f"arm_{name}")
def test_a_pack_listing_both_venues_arms_the_pair_listed_for_the_chosen_venue(
    home: Path,
    fresh_keyring,
    live_capable_release,
    monkeypatch: pytest.MonkeyPatch,
    venue: str,
    listed_first: str,
) -> None:
    """Whichever venue's market the pack lists first, the arm takes the pair listed for the venue chosen."""
    del live_capable_release
    live_venue = LIVE_VENUES[venue]
    first = LIVE_VENUES[listed_first]
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    # The grant names the chosen venue's own pair, and only that.
    write_grant(home, venue=live_venue.name, pair=live_venue.pair)
    _store_key(fresh_keyring, live_venue)
    pack = _write_pack(home, live_venue, markets=(first, _other(first)))
    # The pack lists both venues' markets, ``first`` first, so the venue chosen cannot be read off the order.
    markets = json.loads(pack.read_text(encoding="utf-8"))["markets"]
    assert [market["venue"] for market in markets] == [first.name, _other(first).name]
    transport = live_venue.transport("trade_only")
    app = _workstation(home, transport)
    session = _session(app)

    status, body = _arm(app, session, venue=live_venue.name, pack=pack)

    assert (status, body["code"]) == (200, "armed"), body
    assert (body["venue"], body["pair"]) == (live_venue.name, live_venue.pair)
    config = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert [(arm["venue"], arm["pair"], arm["mode"]) for arm in config["armed"]] == [
        (live_venue.name, live_venue.pair, "live")
    ]
    assert live_venue.probed(transport)
    assert live_venue.order_requests(transport) == []


@pytest.mark.parametrize("venue", D16_LIVE_VENUES)
def test_a_typed_grant_from_operations_lets_the_workstation_arm_each_qualified_venue(
    home: Path,
    fresh_keyring,
    live_capable_release,
    monkeypatch: pytest.MonkeyPatch,
    venue: str,
) -> None:
    """The workstation's own grant route, not a hand-written file, opens the arm for that venue."""
    del live_capable_release
    live_venue = LIVE_VENUES[venue]
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    _store_key(fresh_keyring, live_venue)
    pack = _write_pack(home, live_venue)
    transport = live_venue.transport("trade_only")
    app = _workstation(home, transport)
    session = _session(app)
    grant = {"venue": live_venue.name, "pair": live_venue.pair, "expires_at": int(time.time()) + 3600}

    status, untyped = _post(app, "/api/v1/operations/live-authorization", {**grant, "confirmation": "live"}, session)
    assert status == 200, untyped
    assert untyped["ok"] is False
    assert untyped["code"] == live_gate.CODE_CONFIRMATION_REQUIRED
    status, refused = _arm(app, session, venue=live_venue.name, pack=pack)
    assert (status, refused["code"]) == (403, live_gate.CODE_LIVE_NOT_AUTHORIZED)
    assert not (home / "config.json").exists()

    status, typed = _post(app, "/api/v1/operations/live-authorization", {**grant, "confirmation": "LIVE"}, session)
    assert status == 200, typed
    assert typed["code"] == live_gate.CODE_AUTHORIZED
    status, armed = _arm(app, session, venue=live_venue.name, pack=pack)
    assert (status, armed["code"]) == (200, "armed"), armed
    assert live_venue.order_requests(transport) == []


# ---------------------------------------------------------------------------
# 2. A venue outside QUALIFIED_LIVE_VENUES is refused as before
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("venue", [*sorted(PAPER_ONLY_VENUES), "not-a-venue"])
def test_web_live_arm_venue_check_refuses_a_venue_outside_the_qualified_ones(venue: str) -> None:
    refused = live_gate.check_web_live_arm_venue(venue)
    assert refused is not None
    assert refused.ok is False
    assert refused.code == live_gate.CODE_LIVE_ARM_VENUE_UNSUPPORTED
    # The refusal names the venues the arm takes, and only those.
    assert all(name in refused.message for name in QUALIFIED_LIVE_VENUES)
    assert venue not in refused.message


class _RecordingTransport:
    """A venue transport that should never be reached."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def post(self, url: str, *args: object, **kwargs: object) -> dict:
        self.calls.append(url)
        raise AssertionError("the venue check must refuse before any venue is contacted")

    def get(self, url: str, *args: object, **kwargs: object) -> dict:
        self.calls.append(url)
        raise AssertionError("the venue check must refuse before any venue is contacted")


def test_the_workstation_refuses_live_arm_on_binance_with_the_unsupported_venue_refusal(
    home: Path,
    fresh_keyring,
    live_capable_release,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every other gate is open for Binance; only the venue check refuses."""
    del live_capable_release
    assert "binance" not in QUALIFIED_LIVE_VENUES
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    binance = LiveVenue(
        name="binance",
        pair="BTCUSDT",
        key="FAKE_BINANCE_KEY",
        secret="FAKE_BINANCE_SECRET",
        transport=lambda _state: _RecordingTransport(),
        probed=lambda _t: False,
        order_requests=lambda t: list(t.calls),
    )
    write_grant(home, venue=binance.name, pair=binance.pair)
    _store_key(fresh_keyring, binance)
    pack = _write_pack(home, binance)
    transport = binance.transport("trade_only")
    app = _workstation(home, transport)
    session = _session(app)
    before = _armed_state(home)

    status, body = _arm(app, session, venue="binance", pack=pack)

    assert status == 403, body
    assert body["ok"] is False
    assert body["effect"] == "refused"
    assert body["code"] == live_gate.CODE_LIVE_ARM_VENUE_UNSUPPORTED
    assert all(name in body["message"] for name in QUALIFIED_LIVE_VENUES)
    assert _armed_state(home) == before
    assert transport.calls == []


# ---------------------------------------------------------------------------
# 3. Taking the venue opens no other gate
# ---------------------------------------------------------------------------


def test_the_paper_only_release_refuses_a_coinbase_arm_exactly_as_a_kraken_arm(
    home: Path,
    fresh_keyring,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As shipped: every other gate open, a trade-only key stored, and still nothing arms."""
    assert release_policy.PAPER_ONLY_RELEASE is True
    kraken = _attempt(home, monkeypatch, fresh_keyring, KRAKEN, EVERY_GATE_OPEN)
    coinbase = _attempt(home, monkeypatch, fresh_keyring, COINBASE, EVERY_GATE_OPEN)

    for venue, attempt in ((KRAKEN, kraken), (COINBASE, coinbase)):
        assert attempt.status == 403, (venue.name, attempt.body)
        assert attempt.body["ok"] is False
        assert attempt.body["effect"] == "refused"
        assert attempt.body["code"] == release_policy.CODE_PAPER_ONLY_RELEASE
        assert attempt.body["message"] == release_policy.paper_only_message()
        assert not attempt.armed_state_changed
        # Refused before any venue is contacted.
        assert venue.calls(attempt.transport) == []
    assert coinbase.body == kraken.body


@pytest.mark.parametrize("gate", GATES, ids=[gate.id for gate in GATES])
def test_each_live_gate_refuses_a_coinbase_arm_exactly_as_a_kraken_arm(
    home: Path,
    fresh_keyring,
    live_capable_release,
    monkeypatch: pytest.MonkeyPatch,
    gate: Gate,
) -> None:
    del live_capable_release
    kraken = _attempt(home, monkeypatch, fresh_keyring, KRAKEN, gate)
    coinbase = _attempt(home, monkeypatch, fresh_keyring, COINBASE, gate)

    for venue, attempt in ((KRAKEN, kraken), (COINBASE, coinbase)):
        assert attempt.status == 403, (venue.name, attempt.body)
        assert attempt.body["ok"] is False
        assert attempt.body["code"] == gate.code, (venue.name, attempt.body)
        assert not attempt.armed_state_changed
        assert venue.order_requests(attempt.transport) == []
        if gate.probes_the_venue:
            assert venue.probed(attempt.transport)
        else:
            assert venue.calls(attempt.transport) == []
    assert _venue_neutral(coinbase.body, COINBASE) == _venue_neutral(kraken.body, KRAKEN)


# ---------------------------------------------------------------------------
# 4. The loopback API's checks still guard the arm route
# ---------------------------------------------------------------------------


def _without(session: dict[str, str], name: str) -> dict[str, str]:
    return {key: value for key, value in session.items() if key != name}


LOOPBACK_CHECKS = {
    "host_not_loopback": (lambda session: session, "evil.example.com", "loopback only"),
    "origin_not_loopback": (
        lambda session: {**session, "Origin": "http://evil.example.com"},
        HOST,
        "origin not loopback",
    ),
    "no_session_cookie": (lambda session: _without(session, "Cookie"), HOST, "session required"),
    "no_csrf_header": (lambda session: _without(session, "X-Krellbot-CSRF"), HOST, "csrf required"),
    "wrong_csrf": (lambda session: {**session, "X-Krellbot-CSRF": "not-the-token"}, HOST, "csrf required"),
}


@pytest.mark.parametrize("check", sorted(LOOPBACK_CHECKS))
@pytest.mark.parametrize("venue", D16_LIVE_VENUES)
def test_the_loopback_checks_refuse_a_live_arm_on_each_qualified_venue(
    home: Path,
    fresh_keyring,
    live_capable_release,
    monkeypatch: pytest.MonkeyPatch,
    venue: str,
    check: str,
) -> None:
    """With every live gate open, the one failed check refuses; the same arm then succeeds when it passes."""
    del live_capable_release
    live_venue = LIVE_VENUES[venue]
    alter_session, host, detail = LOOPBACK_CHECKS[check]
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=live_venue.name, pair=live_venue.pair)
    _store_key(fresh_keyring, live_venue)
    pack = _write_pack(home, live_venue)
    transport = live_venue.transport("trade_only")
    app = _workstation(home, transport)
    session = _session(app)
    before = _armed_state(home)

    status, body = _arm(app, alter_session(session), venue=live_venue.name, pack=pack, host=host)

    assert status == 403, body
    assert body == {"detail": detail}
    assert _armed_state(home) == before
    assert live_venue.calls(transport) == []

    status, armed = _arm(app, session, venue=live_venue.name, pack=pack)
    assert (status, armed["code"]) == (200, "armed"), armed


# ---------------------------------------------------------------------------
# 5. Deploy's guardrails answer for each qualified venue
# ---------------------------------------------------------------------------


def _get(app, path: str, session: dict[str, str]) -> tuple[int, dict]:
    status, _headers, raw, _cookies = asgi_call(
        app, method="GET", path=path, headers=[("Host", HOST), *session.items()]
    )
    return status, json.loads(raw)


@pytest.mark.parametrize("venue", D16_LIVE_VENUES)
def test_the_guardrails_read_and_evaluation_answer_for_each_qualified_venue(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    venue: str,
) -> None:
    """As shipped, both name the chosen venue and its own stop, block on the release, and contact no venue."""
    assert release_policy.PAPER_ONLY_RELEASE is True
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    transport = _RecordingTransport()
    app = _workstation(home, transport)
    session = _session(app)

    read = _get(app, f"/api/v1/operations/live-guardrails?venue={venue}", session)
    evaluation = _post(
        app,
        "/api/v1/commands",
        {"schema_version": "1", "command": "live.guardrails", "payload": {"venue": venue, "journal": False}},
        session,
    )

    for status, body in (read, evaluation):
        assert status == 200, body
        assert body["venue"] == venue
        assert body["protective_stop"]["venue"] == venue
        assert body["ok"] is False
        assert body["blocking_codes"][0] == live_guardrails.CODE_PAPER_ONLY
        rails = {rail["id"]: rail for rail in body["rails"]}
        assert rails["paper_only_rail"]["blocking"] is True
    assert transport.calls == []
