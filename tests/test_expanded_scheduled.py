"""Exercise both public contracts through the authenticated local workstation."""

import io
import json
import time
from copy import deepcopy
from decimal import Decimal

import pytest

from krellbot import cli, secrets, tls
from krellbot.data.candles import TF_MS
from tests.test_expanded_registry import pack
from tests.test_expanded_spot_rules import CONSTANTS, MARKETS, TIERS
from tests.test_hyperliquid_spot_candles import META, NOW, bars
from tests.test_paper_venue_acceptance import _arm, _command, _read_position_and_run, workstation  # noqa: F401
from tests.test_public_spot_feeds import row

PATH = "/api/v1/paper/capabilities"


def test_v2_is_opt_in_and_observed_fee_is_unknown_until_refreshed(workstation):  # noqa: F811
    assert len(workstation(PATH)[1]["coverage"]["spot"]) == 24
    for bad in ("?registry=3", "?registry=2&registry=1"):
        assert workstation(PATH + bad)[0] == 400
    status, result = workstation(PATH + "?registry=2")
    rows = result["coverage"]["spot"]
    assert status == 200 and result["schema_version"] == "2"
    assert set(rows) == secrets.VENUES | MARKETS.keys()
    for venue, pair in MARKETS.items():
        assert rows[venue]["schedule"] == "hourly"
        assert rows[venue]["instruments"] == {pair: list(TF_MS)}
        assert rows[venue]["coverage"] == "public"
        assert rows[venue]["fee_bps"] == (7 if venue == "hyperliquid" else None)
        assert not rows[venue]["history_fetch"]


def test_only_a_bad_registry_is_refused_and_other_query_names_are_ignored(workstation):  # noqa: F811
    v1, v2 = (workstation(PATH + query)[1] for query in ("", "?registry=2"))
    for query in ("?x=1", "?registry=1&x=1", "?x=2&registry=1"):
        status, result = workstation(PATH + query)
        assert (status, result["coverage"]) == (200, v1["coverage"]), query
    for query in ("?registry=2&x=1", "?x=1&registry=2"):
        status, result = workstation(PATH + query)
        assert (status, result["coverage"]) == (200, v2["coverage"]), query
    for query in ("?registry=", "?registry=02", "?registry=3", "?registry=1&registry=1", "?registry=2&x=1&registry=1"):
        status, result = workstation(PATH + query)
        assert (status, result) == (400, {"code": "unknown_registry"}), query


def wire(monkeypatch, tf, *, broken=False, stale=False, stop=False):
    now = NOW + TF_MS[tf] if stop else NOW
    monkeypatch.setattr(time, "time_ns", lambda: (now + 5) * 1000000)
    monkeypatch.setattr(time, "time", lambda: now / 1000 + 0.005)
    history = bars(tf)
    for candle, price in zip(history[2:5], ("92000", "91000", "92000")):
        candle["c"] = price
    if stop:
        history[1].update(o="84000", l="80000", h="86000", c="85000")
    meta = deepcopy(META)
    if not broken:
        meta["tokens"][1]["szDecimals"] = 5

    def reply(request, timeout):
        assert request.get_header("Authorization") is None
        url = request.full_url
        if url == "https://api.hyperliquid.xyz/info":
            data = json.loads(request.data)
            payload = meta if data["type"] == "spotMeta" else history[4:] if stale else history
        elif url == "https://api.hollaex.com/v2/constants":
            payload = CONSTANTS
        elif url == "https://api.hollaex.com/v2/tiers":
            payload = {} if broken else TIERS
        elif url.startswith("https://api.hollaex.com/v2/chart?"):
            payload = [
                {**row("hollaex", bar["t"]), "close": bar["c"], "open": bar["o"], "high": bar["h"], "low": bar["l"]}
                for bar in (history[4:] if stale else history[1:] if stop else history[2:])
            ]
        else:
            pytest.fail("unexpected request " + url)
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(tls, "urlopen", reply)


def prepare(client, venue, tf):
    doc = {**pack(venue), "timeframe": tf}
    status, created = client("/api/v1/strategies/drafts", {"pack": doc})
    assert status == 200, created
    revision = created["revision_id"]
    assert client(f"/api/v1/strategies/drafts/{revision}/validate", {})[1]["state"] == "validated"
    status, rejected = _command(client, "live.arm", venue, MARKETS[venue], revision)
    assert not rejected["ok"]
    _arm(client, venue, MARKETS[venue], revision)


@pytest.mark.parametrize("venue", MARKETS)
@pytest.mark.parametrize("tf", TF_MS)
def test_scheduled_v2_runs(home, workstation, monkeypatch, fresh_keyring, venue, tf):  # noqa: F811
    wire(monkeypatch, tf)
    prepare(workstation, venue, tf)
    assert cli.cmd_tick(["--venue", venue]) == 0
    position, run = _read_position_and_run(workstation)
    base, quote = MARKETS[venue].split("-")
    state = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    [fill] = state["recent_fills"]
    [stop] = state["open_orders"]
    assert run["recent_fills"][0]["side"] == "buy"
    assert run["last_refusal_code"] is None
    assert 0 < Decimal(position["free_cash"]) == Decimal(state["balances"][quote]) < 1000
    assert position["holdings"][0]["symbol"] == base
    assert Decimal(stop["qty"]) == Decimal(fill["managed_qty"])
    assert Decimal(stop["qty"]) <= Decimal(state["balances"][base])
    assert workstation(f"/api/v1/paper/fills?venue={venue}&pair={MARKETS[venue]}")[0] == 200
    assert cli.cmd_tick(["--venue", venue]) == 0
    assert len(json.loads((home / "run" / f"paper-{venue}.json").read_bytes())["recent_fills"]) == 1


@pytest.mark.parametrize("venue", MARKETS)
@pytest.mark.parametrize("fault", ["stale", "broken"])
def test_stale_bar_or_invalid_terms_leave_cash_unspent(home, workstation, monkeypatch, fresh_keyring, venue, fault):  # noqa: F811
    prepare(workstation, venue, "1h")
    wire(monkeypatch, "1h", broken=fault == "broken", stale=fault == "stale")
    cli.cmd_tick(["--venue", venue])
    position, run = _read_position_and_run(workstation)
    assert Decimal(position["free_cash"]) == 1000
    assert position["holdings"] == [] and not run["recent_fills"]


@pytest.mark.parametrize("venue", MARKETS)
def test_paper_fees_reconcile_against_actual_wallet(home, workstation, monkeypatch, fresh_keyring, venue):  # noqa: F811
    from krellbot.application.paper import project_paper_pnl_position_chart, project_portfolio_history

    wire(monkeypatch, "1h")
    prepare(workstation, venue, "1h")
    assert cli.cmd_tick(["--venue", venue]) == 0
    base, quote = MARKETS[venue].split("-")
    state = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    [fill] = state["recent_fills"]
    expected = Decimal(state["balances"][quote]) + Decimal(state["balances"][base]) * Decimal(fill["price"])
    assert Decimal(project_paper_pnl_position_chart(home)["pnl"][-1]["value"]) == expected - 1000
    assert Decimal(project_portfolio_history(home)["equity"][-1]["value"]) == expected
    query = f"?venue={venue}&pair={MARKETS[venue]}"
    fills = workstation("/api/v1/paper/fills" + query)[1]["fills"]
    assert fills[0]["fee_asset"] == fill["fee_asset"]
    assert Decimal(fills[0]["fee"]) == Decimal(fill["fee"])
    assumptions = workstation("/api/v1/paper/assumptions" + query)[1]
    # HollaEx's 0.125% tier fee is 12.5 bps: not a whole number of basis points, so not sent as one.
    assert assumptions["fee_bps"] == (None if venue == "hollaex" else 7)
    assert assumptions["quote"] == quote
    ledger = workstation("/api/v1/paper/pnl-ledger" + query)[1]
    assert all(item["status"] == "matches" for item in ledger["wallet"]["rows"]), ledger["wallet"]
    assert ledger["runs"][0]["quantity_check"]["status"] == "matches", ledger


@pytest.mark.parametrize("pair", ["SOL-USD", "LINK-USD"])
@pytest.mark.parametrize("tf", TF_MS)
def test_versioned_coinbase_usd_holds_the_qualified_base(home, workstation, monkeypatch, fresh_keyring, pair, tf):  # noqa: F811
    from krellbot.data.coinbase_public import COINBASE_GRANULARITY
    from tests.test_paper_venue_acceptance import _validate_pack

    assert pair not in workstation(PATH)[1]["coverage"]["spot"]["coinbase"]["instruments"]
    assert tf in workstation(PATH + "?registry=2")[1]["coverage"]["spot"]["coinbase"]["instruments"][pair]
    revision = _validate_pack(workstation, "coinbase", pair)
    if tf != "1h":
        doc = pack("hollaex")
        del doc["venue_registry_version"]
        doc["timeframe"] = tf
        doc["markets"] = [{"venue": "coinbase", "pair": pair}]
        revision = workstation("/api/v1/strategies/drafts", {"pack": doc})[1]["revision_id"]
        assert workstation(f"/api/v1/strategies/drafts/{revision}/validate", {})[1]["state"] == "validated"
    _arm(workstation, "coinbase", pair, revision)
    monkeypatch.setattr(time, "time_ns", lambda: (NOW + 5) * 1000000)
    monkeypatch.setattr(time, "time", lambda: NOW / 1000 + 0.005)
    base = pair.split("-")[0]
    product = "https://api.coinbase.com/api/v3/brokerage/market/products/" + pair

    class Coinbase:
        def get(self, url, params):
            if url == product:
                assert params == {}
                return {
                    "product_id": pair,
                    "base_currency_id": base,
                    "quote_currency_id": "USD",
                    "base_min_size": "0.001",
                    "quote_min_size": "1",
                    "base_increment": "0.001",
                    "quote_increment": "0.01",
                }
            assert url == product + "/candles" and params["granularity"] == COINBASE_GRANULARITY[tf]
            if "start" in params:
                return {"candles": []}
            return {
                "candles": [
                    {
                        "start": str((NOW - (3 - i) * TF_MS[tf]) // 1000),
                        "open": "12",
                        "high": "14",
                        "low": "9",
                        "close": price,
                        "volume": "15",
                    }
                    for i, price in enumerate(["11", "10", "13"])
                ]
            }

    assert cli.cmd_tick(["--venue", "coinbase"], transport=Coinbase()) == 0
    position, run = _read_position_and_run(workstation)
    assert run["recent_fills"][0]["side"] == "buy" and run["pair"] == pair
    assert position["holdings"][0]["symbol"] == base and 0 < Decimal(position["free_cash"]) < 1000


@pytest.mark.parametrize("venue", MARKETS)
def test_all_unregistered_symbols_refuse_before_any_market_call(venue):
    from tests.test_paper_venue_acceptance import _NO_TRANSPORT

    with pytest.raises(ValueError, match="unsupported venue for fetch"):
        cli._default_fetch(venue, "BTCUSD", "1h", _NO_TRANSPORT)


@pytest.mark.parametrize("venue", MARKETS)
def test_resting_exit_consumes_only_attributed_lot_after_restart(home, workstation, monkeypatch, fresh_keyring, venue):  # noqa: F811
    from krellbot.application.paper import project_portfolio_history

    wire(monkeypatch, "1h")
    prepare(workstation, venue, "1h")
    assert cli.cmd_tick(["--venue", venue]) == 0
    wire(monkeypatch, "1h", stop=True)
    assert cli.cmd_tick(["--venue", venue]) == 0
    state = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    [buy, sale] = state["recent_fills"]
    assert sale["kind"] == "stop" and sale["order_coid"] == buy["coid"]
    assert not state["open_orders"] and Decimal(sale["qty"]) == Decimal(buy["managed_qty"])
    base, quote = MARKETS[venue].split("-")
    expected = Decimal(state["balances"][quote]) + Decimal(state["balances"][base]) * Decimal(sale["price"])
    assert Decimal(project_portfolio_history(home)["equity"][-1]["value"]) == expected
    query = f"?venue={venue}&pair={MARKETS[venue]}"
    assert workstation("/api/v1/paper/pnl-ledger" + query)[1]["runs"][0]["quantity_check"]["status"] == "matches"


@pytest.mark.parametrize("venue", MARKETS)
def test_a_usd_loss_limit_reads_a_v2_wallet_as_its_own_quote_pool(home, workstation, monkeypatch, fresh_keyring, venue):  # noqa: F811
    from krellbot.application import global_loss, live_gate
    from krellbot.application.exposure import paper_exposure

    global_loss.save(home, {"revision": 0, "limits": {"USD": "10"}, "max_age_seconds": 300})
    wire(monkeypatch, "1h")
    prepare(workstation, venue, "1h")
    assert cli.cmd_tick(["--venue", venue]) == 0
    [fill] = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())["recent_fills"]
    assert fill["side"] == "buy"
    assert not live_gate.freeze_state(home).engaged
    assert global_loss.refusal(home) is None
    exposure = paper_exposure(home, observed=False)
    assert exposure["sources"]["spot"] == "available"
    [pool] = exposure["pools"]
    assert (pool["pool_id"], pool["currency"]) == ("spot:" + venue, MARKETS[venue].split("-")[1])
    assert pool["status"] == "matches" and pool["positions"][0]["market"] == MARKETS[venue]


@pytest.mark.parametrize("venue", MARKETS)
def test_the_entry_freeze_report_counts_a_registry_v2_paper_buy(home, workstation, monkeypatch, fresh_keyring, venue):  # noqa: F811
    from krellbot.application import live_gate
    from krellbot.application.freeze_report import committed

    wire(monkeypatch, "1h")
    prepare(workstation, venue, "1h")
    assert cli.cmd_tick(["--venue", venue]) == 0
    live_gate.engage_kill(home, reason="test", now=NOW // 1000)
    assert committed(home)["markets"] == [{"venue": venue, "market": MARKETS[venue], "buy_fills": 1}]


@pytest.mark.parametrize("venue", MARKETS)
def test_a_raised_v2_stop_reports_the_price_its_market_step_rests(home, workstation, monkeypatch, fresh_keyring, venue):  # noqa: F811
    wire(monkeypatch, "1h")
    prepare(workstation, venue, "1h")
    assert cli.cmd_tick(["--venue", venue]) == 0
    [before] = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())["open_orders"]
    requested = Decimal(before["stop_price"]) + Decimal("3.37")
    payload = {"venue": venue, "pair": MARKETS[venue], "new_stop": str(requested)}
    body = {"schema_version": "1", "command": "paper.raise_stop", "correlation_id": "raise", "expected_revision": None}
    status, result = workstation("/api/v1/commands", {**body, "payload": payload})
    [after] = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())["open_orders"]
    assert Decimal(before["stop_price"]) < Decimal(after["stop_price"]) < requested
    assert status == 200 and result["ok"], result
    assert result["message"] == f"Stop raised to {after['stop_price']} (was {before['stop_price']})"


@pytest.mark.parametrize(("venue", "steps"), [("hollaex", ("0.00005", "0.05")), ("hyperliquid", ("0.00001", None))])
def test_size_preview_names_only_the_steps_v2_markets_use(home, workstation, monkeypatch, fresh_keyring, venue, steps):  # noqa: F811
    wire(monkeypatch, "1h")
    prepare(workstation, venue, "1h")
    assert cli.cmd_tick(["--venue", venue]) == 0
    status, preview = workstation(f"/api/v1/paper/size-preview?venue={venue}&pair={MARKETS[venue]}")
    assert status == 200, preview
    # Hyperliquid's price step follows the price (five significant figures), so no one step is named.
    assert (preview["quantity_increment"], preview["price_increment"]) == steps


@pytest.mark.parametrize(("taker", "bps"), [("0.1", 10), ("0.125", None)])
def test_paper_assumptions_send_the_hollaex_tier_fee_only_as_whole_basis_points(home, monkeypatch, taker, bps):
    from krellbot.application.paper import project_paper_assumptions
    from tests.test_expanded_spot_rules import NOW as TERMS_AT
    from tests.test_expanded_spot_rules import mocked, qualify

    mocked(monkeypatch, tiers={"1": {"id": "1", "fees": {"taker": {"btc-usdt": taker}}}})
    qualify(home, "hollaex")
    monkeypatch.setattr(time, "time", lambda: TERMS_AT + 1)
    body = project_paper_assumptions(home, venue="hollaex", pair="BTC-USDT")
    assert body["fee_bps"] == bps and type(body["fee_bps"]) is type(bps)
