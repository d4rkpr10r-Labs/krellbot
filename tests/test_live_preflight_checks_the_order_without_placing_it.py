"""Use real adapter request shapes with in-memory transports only."""

from decimal import Decimal

import pytest
import test_live_missing_stop_is_replaced_not_sold as fixtures

from krellbot.application import live_preflight as preflight


@pytest.fixture(params=[fixtures._KrakenLive, fixtures._CoinbaseLive])
def preview(request, home, monkeypatch):
    account = request.param(home)
    adapter = account.make_venue()
    transport = preflight.VenueBackedPreflightTransport(account.venue, adapter)
    account.preflight_transport = transport
    calls = []
    reply = (
        {"error": [], "result": {"descr": {"order": "buy"}}}
        if account.venue == "kraken"
        else {"errs": [], "preview_id": "preview"}
    )

    def post(url, body, headers):
        if account.venue == "kraken":
            assert url.endswith("/AddOrder") and body["validate"] == "true"
        else:
            assert url.endswith("/api/v3/brokerage/orders/preview")
        calls.append(body)
        return reply

    monkeypatch.setattr(account.exchange, "post", post)
    monkeypatch.setattr(
        transport, "permissions", lambda: preflight.PreflightPermissions(can_trade=True, can_withdraw=False)
    )
    monkeypatch.setattr(transport, "balances", lambda: {"USD": "1000"})
    pack = {
        "schema_version": 1,
        "id": fixtures.PACK,
        "version": "1.0.0",
        "label": "Preflight",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 10, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": account.venue, "pair": account.pair}],
    }

    def check(**options):
        return preflight.evaluate(
            account_id=account.venue,
            revision_id="draft",
            mode="sandbox",
            transport=transport,
            read_pack=options.pop("read_pack", lambda revision: pack),
            read_bars=lambda *_: fixtures._bars("13"),
            **options,
        )

    return account, check, calls, reply, pack


def test_preview_uses_the_first_entry_and_never_places_an_order(preview):
    account, check, calls, _, _ = preview
    result = check()
    assert result.ok and result.effect == "unchanged"
    assert "accepts this order" in result.message
    [body] = calls
    if account.venue == "kraken":
        assert body["pair"] == account.pair
        assert body["type"] == "buy"
        assert body["close[ordertype]"] == "stop-loss"
        assert Decimal(body["close[price]"]) == Decimal("6.5")
        size = body["volume"]
    else:
        assert body["product_id"] == account.pair
        assert body["side"] == "BUY"
        size = body["order_configuration"]["market_market_ioc"]["base_size"]
    assert Decimal(7) < Decimal(size) < Decimal(8)
    if account.venue == "kraken":
        assert body["cl_ord_id"] == fixtures._coid(account.venue, account.pair, intent="entry", bar_ts=3 * fixtures.H)
        assert size == "7.65783"
    else:
        assert size == "7.60109455"
    assert result.to_dict()["order_checked"] is True


def test_unreadable_preview_never_claims_acceptance(preview):
    _, check, calls, reply, _ = preview
    reply.clear()
    result = check()
    assert not result.ok and result.effect == "refused"
    assert len(calls) == 1


def test_missing_market_never_contacts_the_order_endpoint(preview):
    _, check, calls, _, pack = preview
    pack["markets"] = []
    assert not check().ok
    assert not calls


def test_known_refusals_have_plain_reasons_and_never_echo_raw_errors(preview):
    account, check, calls, reply, _ = preview
    key = "error" if account.venue == "kraken" else "errs"
    reply[key] = ["EOrder:Insufficient funds" if account.venue == "kraken" else "PREVIEW_INSUFFICIENT_FUND"]
    result = check()
    assert not result.ok
    assert "enough" in result.message
    reply[key] = ["private venue details"]
    result = check()
    assert not result.ok
    assert "private venue details" not in result.message
    assert len(calls) == 2


def test_empty_candles_refuse_before_preview(preview, monkeypatch):
    _, check, calls, _, _ = preview
    monkeypatch.setattr(fixtures, "_bars", lambda *_: [])
    assert not check().ok
    assert calls == []


def test_broken_connection_never_claims_success(preview, monkeypatch):
    from http.client import IncompleteRead

    account, check, _, _, _ = preview

    def disconnect(*args, **kwargs):
        raise IncompleteRead(b"private venue details")

    monkeypatch.setattr(account.exchange, "post", disconnect)
    result = check()
    assert not result.ok
    assert "private venue details" not in result.message


def test_missing_revision_never_claims_order_validation(preview):
    _, check, calls, _, _ = preview
    result = check(read_pack=lambda revision: None)
    assert result.to_dict()["order_checked"] is False
    assert "Order not checked" in result.message
    assert calls == []


@pytest.mark.parametrize("read", ["permissions", "balances"])
def test_interrupted_account_reads_are_unreachable(read):
    from http.client import IncompleteRead
    from types import SimpleNamespace

    def disconnect():
        raise IncompleteRead(b"private")

    adapter = SimpleNamespace(check_key=disconnect, snapshot=disconnect)
    transport = preflight.VenueBackedPreflightTransport("kraken", adapter)
    with pytest.raises(preflight.PreflightUnreachableError):
        getattr(transport, read)()


@pytest.mark.parametrize("runnable", [True, False])
def test_handler_uses_only_the_stored_revision_and_closed_candles(preview, home, monkeypatch, runnable):
    import json

    import test_live_preflight_real_transport as api

    from krellbot.application.strategy import StrategyDraftService
    from krellbot.data import scheduled_venues

    account, _, calls, _, pack = preview
    app = api._build_app(home)
    app.state.krellbot.live_transport = account.preflight_transport
    drafts = StrategyDraftService(home=home)
    revision = drafts.create(pack)["revision_id"]
    if runnable:
        drafts.validate(revision)
    reads = []

    def bars(venue, pair, tf, transport, *, include_forming=False):
        reads.append((venue, pair, tf, include_forming))
        return fixtures._bars("13")

    monkeypatch.setattr(scheduled_venues, "fetch_public_candles", bars)
    payload = api._preflight_payload(venue=account.venue, account_id=account.venue, revision_id=revision)
    payload["payload"].update({"pair": "FAKE", "pack_path": "not-a-pack", "pack": {"markets": []}})
    status, _, body, _ = api._post_json(app, "/api/v1/commands", payload, headers=api._bootstrap(app))
    result = json.loads(body)
    assert status == 200
    if runnable:
        assert result["ok"] and result["order_checked"]
        assert reads == [(account.venue, account.pair, "1h", False)]
        assert len(calls) == 1
    else:
        assert not result["ok"]
        assert reads == calls == []


@pytest.mark.parametrize("revision", ["../other-home", "0" * 64])
def test_handler_never_substitutes_a_caller_path_for_a_missing_revision(preview, home, monkeypatch, revision):
    import json

    import test_live_preflight_real_transport as api

    from krellbot.data import scheduled_venues

    account, _, calls, _, pack = preview
    app = api._build_app(home)
    app.state.krellbot.live_transport = account.preflight_transport
    monkeypatch.setattr(
        scheduled_venues, "fetch_public_candles", lambda *a, **kw: pytest.fail("unexpected candle request")
    )
    payload = api._preflight_payload(venue=account.venue, account_id=account.venue, revision_id=revision)
    payload["payload"].update({"pack_path": "other-home", "pack": pack})
    status, _, body, _ = api._post_json(app, "/api/v1/commands", payload, headers=api._bootstrap(app))
    result = json.loads(body)
    assert status == 200
    assert not result.get("order_checked")
    assert "accepts this order" not in result["message"]
    assert calls == []
