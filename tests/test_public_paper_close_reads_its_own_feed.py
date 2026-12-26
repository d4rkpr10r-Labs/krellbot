"""A frozen Hyperliquid or HollaEx paper lot keeps its managed exit or closes once, priced from its own feed."""

import json
from decimal import Decimal

import pytest

from krellbot import cli, config, run
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from tests import test_expanded_scheduled as public

workstation = public.workstation
pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize("venue", public.MARKETS)
@pytest.mark.parametrize("choice", ["managed", "close"])
def test_a_frozen_public_lot_keeps_its_exit_or_closes_once_from_its_own_feed(
    home, workstation, monkeypatch, venue, choice
):
    # ``wire`` answers only these venues' public endpoints, without credentials, and fails on any other request.
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    pair = public.MARKETS[venue]
    live_gate.engage_kill(home, reason="test", now=public.NOW // 1000)
    if choice == "managed":
        assert PaperService(home).disarm(venue=venue, pair=pair).ok
        public.wire(monkeypatch, "1h", stop=True)
        assert public.cli.cmd_tick(["--venue", venue]) == 0
    else:
        _, result = workstation(
            "/api/v1/commands",
            {
                "schema_version": "1",
                "command": "positions.close",
                "correlation_id": "test-close",
                "expected_revision": None,
                "payload": {"venue": venue, "pair": pair, "confirmation": pair},
            },
        )
        assert (result["ok"], result["code"]) == (True, "position_closed"), result
    wallet = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    buy, sale = wallet["recent_fills"]
    assert sale["side"] == "sell" and not wallet["open_orders"]
    assert Decimal(sale["qty"]) == Decimal(buy["managed_qty"])
    assert live_gate.freeze_state(home).engaged


def _arm(venue, pair, mode):
    return config.ArmedPack(
        pack_path="pack.json",
        pack_sha256="0" * 64,
        pack_id="pack",
        pack_version="1.0.0",
        venue=venue,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=Decimal(1000) if mode == "paper" else None,
        requires_license=False,
        armed_at_ts=0,
    )


@pytest.mark.parametrize(
    ("venue", "pair", "mode", "reader"),
    [
        ("hyperliquid", "UBTC-USDC", "paper", "_public_tick_fetch"),
        ("hollaex", "BTC-USDT", "paper", "_public_tick_fetch"),
        ("kraken", "SOLUSD", "paper", "_default_fetch"),
        ("kraken", "SOLUSD", "live", "_default_fetch"),
        ("coinbase", "BTC-USD", "live", "_default_fetch"),
        ("hyperliquid", "UBTC-USDC", "live", "_default_fetch"),
    ],
)
def test_close_reads_its_own_feed_only_for_a_public_paper_market(home, monkeypatch, venue, pair, mode, reader):
    opened = []

    def venue_for_tick(opened_home, armed_list, *, transport, fetch):
        opened.append((opened_home, armed_list, type(transport), fetch))

    monkeypatch.setattr(cli, "venue_for_tick", venue_for_tick)
    arms = [_arm(venue, pair, mode)]
    run._default_close_venue(home)(arms)
    assert opened == [(home, arms, type(cli._default_transport()), getattr(cli, reader))]
    # One live arm in the list keeps the default reader for all of it.
    run._default_close_venue(home)([*arms, _arm(venue, pair, "live")])
    assert opened[1][3] is cli._default_fetch
