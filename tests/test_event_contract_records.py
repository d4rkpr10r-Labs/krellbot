"""Event-contract records: identity, modes, ownership, lifecycle and settlement.

Event contracts are their own instrument class. These pin that their
identity never collides with spot, that a paper account can never become a
provider account, that ownership survives pack revisions, and that money is
only ever settled from the provider's final result.
"""

from __future__ import annotations

import subprocess
import sys
from decimal import Decimal

import pytest

from krellbot.domain import event_contract as ec
from krellbot.domain.event_contract import (
    DEMO,
    EVENT_CONTRACT,
    EXTERNAL_OWNER,
    KALSHI,
    LOCAL_PAPER,
    OFFLINE_REPLAY,
    PRODUCTION,
    PRODUCTION_EXECUTION,
    PRODUCTION_READ_ONLY,
    PROVIDER_DEMO,
    AccountRef,
    EventContractCapabilities,
    EventContractId,
    EventContractMarket,
    OrderProvenance,
    Payoff,
    PositionKey,
    SettlementObservation,
    SettlementPayout,
    SettlementPending,
    SettlementUnresolved,
    UnsupportedSchemaVersion,
    kalshi_payoff,
    lifecycle_from_kalshi,
    settlement_payout,
    strategy_owner,
    trading_eligibility,
)
from krellbot.domain.event_prices import PriceBand, PriceGrid, QuantityRule
from krellbot.domain.records import InstrumentRecord, UnsupportedAssetClass

D = Decimal
REV_A = "a" * 64
REV_B = "b" * 64
NOW = 1_764_532_800_000  # 2025-12-01T00:00:00Z, in ms


def _market_id(env: str = PRODUCTION, ticker: str = "KXNFLGAME-26NOV30CARTB-CAR") -> EventContractId:
    return EventContractId(provider=KALSHI, environment=env, market_ticker=ticker)


def _market(**overrides) -> EventContractMarket:
    fields = {
        "id": _market_id(),
        "event_ticker": "KXNFLGAME-26NOV30CARTB",
        "series_ticker": "KXNFLGAME",
        "title": "Carolina wins",
        "yes_label": "Carolina",
        "provider_status": "active",
        "lifecycle": ec.OPEN,
        "open_ts_ms": NOW - 86_400_000,
        "close_ts_ms": NOW + 86_400_000,
        "expected_expiration_ts_ms": NOW + 3_600_000,
        "latest_expiration_ts_ms": NOW + 86_400_000,
        "settled_ts_ms": None,
        "can_close_early": True,
        "payoff": kalshi_payoff("binary", D("1.0000")),
        "price_grid": PriceGrid((PriceBand(D("0.0000"), D("1.0000"), D("0.0100")),)),
        "quantity_rule": QuantityRule(),
        "result": "",
        "settlement_value": None,
        "settlement_bounds": "default",
        "is_combination": False,
        "exchange_index": 0,
        "rules_primary": "If Carolina wins the game, then the market resolves to Yes.",
        "rules_secondary": "If the game ends in a tie, the market will resolve to $0.50 for each team.",
        "observed_at_ms": NOW,
    }
    fields.update(overrides)
    return EventContractMarket(**fields)


# ---- identity -------------------------------------------------------------------


def test_market_identity_is_provider_environment_and_ticker_never_the_title():
    a = _market(title="Carolina wins")
    b = _market(title="Panthers win (renamed)", yes_label="Panthers")
    assert a.id == b.id
    assert a.id.instrument_id == "event_contract:kalshi:production:KXNFLGAME-26NOV30CARTB-CAR"


def test_demo_and_production_markets_never_share_an_identity():
    assert _market_id(PRODUCTION).instrument_id != _market_id(DEMO).instrument_id


def test_event_contract_ids_cannot_collide_with_spot_instrument_ids():
    spot = InstrumentRecord(venue="kalshi", pair="KXNFLGAME-26NOV30CARTB-CAR", asset_class="spot")
    assert _market_id().instrument_id != spot.instrument_id
    assert _market_id().instrument_id.startswith(f"{EVENT_CONTRACT}:")


def test_spot_instrument_record_still_refuses_event_contracts():
    with pytest.raises(UnsupportedAssetClass):
        InstrumentRecord(venue="kalshi", pair="X", asset_class=EVENT_CONTRACT)


@pytest.mark.parametrize(
    ("provider", "environment", "ticker"),
    [
        ("Kalshi", PRODUCTION, "T"),  # provider names are lower-case identifiers
        (KALSHI, "staging", "T"),
        (KALSHI, PRODUCTION, ""),
        (KALSHI, PRODUCTION, "BAD TICKER"),
        (KALSHI, PRODUCTION, "T" * 129),
    ],
)
def test_malformed_market_identity_is_refused(provider, environment, ticker):
    with pytest.raises(ValueError):
        EventContractId(provider=provider, environment=environment, market_ticker=ticker)


# ---- modes and accounts ------------------------------------------------------------


def test_only_demo_and_production_execution_may_submit_to_a_provider():
    assert ec.mode_submits_to_provider(PROVIDER_DEMO)
    assert ec.mode_submits_to_provider(PRODUCTION_EXECUTION)
    for mode in (OFFLINE_REPLAY, LOCAL_PAPER, PRODUCTION_READ_ONLY):
        assert not ec.mode_submits_to_provider(mode)


def test_local_paper_account_has_no_provider_environment():
    account = AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1")
    assert account.environment is None
    with pytest.raises(ValueError, match="local"):
        AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1", environment=PRODUCTION)


@pytest.mark.parametrize(
    ("mode", "environment"),
    [
        (PROVIDER_DEMO, PRODUCTION),  # demo never routes to production
        (PROVIDER_DEMO, None),
        (PRODUCTION_READ_ONLY, DEMO),
        (PRODUCTION_EXECUTION, DEMO),
    ],
)
def test_provider_accounts_must_name_their_own_environment(mode, environment):
    with pytest.raises(ValueError):
        AccountRef(mode=mode, provider=KALSHI, account="acct", environment=environment)


def test_unknown_mode_is_refused():
    with pytest.raises(ValueError, match="mode"):
        AccountRef(mode="live", provider=KALSHI, account="acct", environment=PRODUCTION)


def test_a_demo_account_cannot_hold_a_production_market():
    demo = AccountRef(mode=PROVIDER_DEMO, provider=KALSHI, account="acct", environment=DEMO)
    with pytest.raises(ValueError, match="environment"):
        PositionKey(account=demo, market=_market_id(PRODUCTION), owner=strategy_owner("edge-pack"))


def test_local_paper_may_trade_against_public_production_data():
    paper = AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1")
    key = PositionKey(account=paper, market=_market_id(PRODUCTION), owner=strategy_owner("edge-pack"))
    assert key.account.mode == LOCAL_PAPER


def test_a_provider_position_keeps_the_shard_it_must_be_routed_to():
    demo = AccountRef(mode=PROVIDER_DEMO, provider=KALSHI, account="acct", environment=DEMO)
    with pytest.raises(ValueError, match="exchange_index"):
        PositionKey(account=demo, market=_market_id(DEMO), owner=strategy_owner("edge-pack"))
    shard_0 = PositionKey(account=demo, market=_market_id(DEMO), owner=strategy_owner("edge-pack"), exchange_index=0)
    shard_3 = PositionKey(account=demo, market=_market_id(DEMO), owner=strategy_owner("edge-pack"), exchange_index=3)
    # A position seen on another shard is not silently merged with this one.
    assert shard_0.storage_key != shard_3.storage_key


def test_position_key_never_crosses_providers():
    paper = AccountRef(mode=LOCAL_PAPER, provider="polymarket", account="paper-1")
    with pytest.raises(ValueError, match="provider"):
        PositionKey(account=paper, market=_market_id(), owner=strategy_owner("edge-pack"))


# ---- ownership ---------------------------------------------------------------------------


def test_a_pack_revision_change_keeps_the_same_owner_and_position():
    paper = AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1")
    first = OrderProvenance(
        owner=strategy_owner("edge-pack"), pack_id="edge-pack", pack_revision=REV_A, decision_id="d1", intent_id="i1"
    )
    second = OrderProvenance(
        owner=strategy_owner("edge-pack"), pack_id="edge-pack", pack_revision=REV_B, decision_id="d2", intent_id="i2"
    )
    key_first = PositionKey(account=paper, market=_market_id(), owner=first.owner)
    key_second = PositionKey(account=paper, market=_market_id(), owner=second.owner)
    assert key_first == key_second
    assert key_first.storage_key == key_second.storage_key
    assert first.pack_revision != second.pack_revision


def test_external_and_strategy_inventory_never_share_a_position_key():
    paper = AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1")
    external = PositionKey(account=paper, market=_market_id(), owner=EXTERNAL_OWNER)
    owned = PositionKey(account=paper, market=_market_id(), owner=strategy_owner("edge-pack"))
    other = PositionKey(account=paper, market=_market_id(), owner=strategy_owner("other-pack"))
    assert len({external.storage_key, owned.storage_key, other.storage_key}) == 3


def test_an_order_is_always_owned_by_a_strategy_never_external_inventory():
    with pytest.raises(ValueError, match="owner"):
        OrderProvenance(owner=EXTERNAL_OWNER, pack_id="p", pack_revision=REV_A, decision_id="d", intent_id="i")


@pytest.mark.parametrize("revision", ["", "abc", "A" * 64, "g" * 64])
def test_order_provenance_names_an_exact_pack_revision(revision):
    with pytest.raises(ValueError, match="revision"):
        OrderProvenance(owner=strategy_owner("p"), pack_id="p", pack_revision=revision, decision_id="d", intent_id="i")


@pytest.mark.parametrize("owner", ["", "strategy:", "strategy:Bad Id", "someone", "external:x"])
def test_owner_ids_are_external_or_a_strategy(owner):
    paper = AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1")
    with pytest.raises(ValueError, match="owner"):
        PositionKey(account=paper, market=_market_id(), owner=owner)


# ---- lifecycle -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "lifecycle"),
    [
        ("initialized", ec.PRE_OPEN),
        ("active", ec.OPEN),
        ("inactive", ec.PAUSED),
        ("closed", ec.CLOSED),
        ("determined", ec.DETERMINED),
        ("disputed", ec.DISPUTED),
        ("amended", ec.AMENDED),
        ("finalized", ec.FINALIZED),
        ("settled", ec.UNKNOWN),  # a filter value, not a market status
        ("", ec.UNKNOWN),
        ("ACTIVE", ec.UNKNOWN),
    ],
)
def test_kalshi_statuses_map_to_domain_lifecycle(status, lifecycle):
    assert lifecycle_from_kalshi(status) == lifecycle


def test_only_an_open_market_accepts_new_exposure():
    for state in ec.LIFECYCLES:
        assert ec.accepts_new_exposure(state) is (state == ec.OPEN)


def test_results_may_still_change_until_finalized():
    assert ec.result_may_change(ec.DETERMINED)
    assert ec.result_may_change(ec.DISPUTED)
    assert ec.result_may_change(ec.AMENDED)
    assert not ec.result_may_change(ec.FINALIZED)
    assert ec.is_final(ec.FINALIZED)
    assert not ec.is_final(ec.DETERMINED)


# ---- payoff and settlement ---------------------------------------------------------------


def test_unit_binary_contracts_are_the_supported_payoff():
    payoff = kalshi_payoff("binary", D("1.0000"))
    assert payoff.supported
    assert payoff.model == ec.BINARY_UNIT
    assert payoff.notional == D("1")


@pytest.mark.parametrize(
    ("market_type", "notional", "reason"),
    [
        ("scalar", D("1"), "scalar_market"),
        ("binary", D("10"), "non_unit_notional"),
        ("weird", D("1"), "unknown_market_type"),
    ],
)
def test_other_payoffs_are_typed_unsupported(market_type, notional, reason):
    payoff = kalshi_payoff(market_type, notional)
    assert not payoff.supported
    assert payoff.unsupported_reason == reason


BINARY = kalshi_payoff("binary", D("1"))


def _obs(lifecycle=ec.FINALIZED, result="yes", value=None) -> SettlementObservation:
    return SettlementObservation(lifecycle=lifecycle, result=result, settlement_value=value)


@pytest.mark.parametrize("state", [ec.OPEN, ec.CLOSED, ec.DETERMINED, ec.DISPUTED, ec.AMENDED, ec.PAUSED, ec.UNKNOWN])
def test_nothing_settles_before_the_provider_finalizes(state):
    outcome = settlement_payout(BINARY, _obs(lifecycle=state, result="yes", value=D("1")))
    assert isinstance(outcome, SettlementPending)


def test_finalized_yes_pays_the_yes_leg_and_nothing_to_no():
    assert settlement_payout(BINARY, _obs(result="yes")) == SettlementPayout(yes=D("1"), no=D("0"))
    assert settlement_payout(BINARY, _obs(result="no")) == SettlementPayout(yes=D("0"), no=D("1"))


def test_provider_settlement_value_is_authoritative_for_fractional_outcomes():
    # A tie that "resolves to $0.50 for each team" pays 0.50 on both legs.
    assert settlement_payout(BINARY, _obs(result="scalar", value=D("0.50"))) == SettlementPayout(
        yes=D("0.50"), no=D("0.50")
    )


@pytest.mark.parametrize(
    ("result", "value", "reason"),
    [
        ("", None, "missing_result"),
        ("", D("1"), "missing_result"),
        ("scalar", None, "missing_settlement_value"),
        ("yes", D("0.50"), "result_value_mismatch"),
        ("no", D("1"), "result_value_mismatch"),
        ("yes", D("1.5"), "value_out_of_range"),
        ("maybe", None, "unknown_result"),
    ],
)
def test_ambiguous_final_settlements_are_unresolved_never_invented_cash(result, value, reason):
    outcome = settlement_payout(BINARY, _obs(result=result, value=value))
    assert outcome == SettlementUnresolved(reason=reason)


def test_unsupported_payoffs_stay_unresolved_after_finalization():
    scalar = kalshi_payoff("scalar", D("1"))
    assert settlement_payout(scalar, _obs(result="scalar", value=D("0.4"))) == SettlementUnresolved(
        reason="unsupported_payoff"
    )


def test_settlement_rules_never_read_titles_or_prices():
    fields = set(SettlementObservation.__dataclass_fields__)
    assert fields == {"lifecycle", "result", "settlement_value"}


# ---- capabilities ---------------------------------------------------------------------------


CAPS = EventContractCapabilities(
    market_data=frozenset({ec.REST_SNAPSHOT}),
    order_types=frozenset({ec.LIMIT}),
    time_in_force=frozenset({ec.GOOD_TILL_CANCELED, ec.IMMEDIATE_OR_CANCEL}),
    cancel=True,
    amend=False,
    reduce_only=True,
    reduce_only_requires_ioc=True,
)


def test_supported_order_shape_passes():
    assert CAPS.check_order(order_type=ec.LIMIT, time_in_force=ec.IMMEDIATE_OR_CANCEL) is None


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"order_type": "market", "time_in_force": ec.IMMEDIATE_OR_CANCEL}, "order_type_unsupported"),
        ({"order_type": ec.LIMIT, "time_in_force": ec.FILL_OR_KILL}, "time_in_force_unsupported"),
        (
            {"order_type": ec.LIMIT, "time_in_force": ec.GOOD_TILL_CANCELED, "reduce_only": True},
            "reduce_only_requires_ioc",
        ),
        ({"order_type": ec.LIMIT, "time_in_force": ec.IMMEDIATE_OR_CANCEL, "stop": True}, "stop_unsupported"),
    ],
)
def test_unsupported_order_shapes_return_a_typed_reason(kwargs, code):
    refusal = CAPS.check_order(**kwargs)
    assert refusal is not None
    assert refusal.code == code
    assert refusal.detail


def test_event_contracts_never_claim_a_native_or_emulated_stop():
    assert CAPS.stop == "unsupported"
    with pytest.raises(ValueError, match="stop"):
        EventContractCapabilities(
            market_data=frozenset({ec.REST_SNAPSHOT}),
            order_types=frozenset({ec.LIMIT}),
            time_in_force=frozenset({ec.IMMEDIATE_OR_CANCEL}),
            cancel=False,
            amend=False,
            reduce_only=False,
            stop="emulated",
        )


# ---- trading eligibility --------------------------------------------------------------------


def test_an_open_unit_binary_market_is_eligible():
    assert trading_eligibility(_market(), now_ms=NOW).eligible


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"lifecycle": ec.CLOSED, "provider_status": "closed"}, "not_open"),
        ({"lifecycle": ec.PAUSED, "provider_status": "inactive"}, "not_open"),
        ({"close_ts_ms": NOW}, "past_close_time"),
        ({"open_ts_ms": NOW + 1}, "before_open_time"),
        ({"payoff": kalshi_payoff("scalar", D("1"))}, "unsupported_payoff"),
        ({"is_combination": True}, "combination_market"),
        ({"settlement_bounds": "floor"}, "settlement_bounds_unsupported"),
    ],
)
def test_ineligible_markets_say_why(overrides, reason):
    eligibility = trading_eligibility(_market(**overrides), now_ms=NOW)
    assert not eligibility.eligible
    assert reason in eligibility.reasons


def test_an_active_status_past_its_close_time_is_not_trusted():
    # Status updates lag; time-based transitions have no stream event.
    eligibility = trading_eligibility(_market(close_ts_ms=NOW - 1), now_ms=NOW)
    assert eligibility.reasons == ("past_close_time",)


# ---- versioned market record ------------------------------------------------------------------


def test_market_record_round_trips_exactly():
    market = _market(
        settlement_value=D("0.50"),
        result="scalar",
        provider_status="finalized",
        lifecycle=ec.FINALIZED,
        settled_ts_ms=NOW,
    )
    data = market.to_dict()
    assert data["schema_version"] == ec.SCHEMA_VERSION == "1"
    assert data["asset_class"] == EVENT_CONTRACT
    assert data["settlement_value"] == "0.50"
    assert EventContractMarket.from_dict(data) == market


def test_market_record_serializes_no_floats():
    def walk(value):
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        else:
            assert not isinstance(value, float), value

    walk(_market().to_dict())


def test_a_future_record_version_is_refused_not_guessed():
    data = _market().to_dict()
    data["schema_version"] = "2"
    with pytest.raises(UnsupportedSchemaVersion):
        EventContractMarket.from_dict(data)


def test_a_spot_record_cannot_be_read_as_an_event_contract():
    data = _market().to_dict()
    data["asset_class"] = "spot"
    with pytest.raises(ValueError, match="asset_class"):
        EventContractMarket.from_dict(data)


def test_market_record_refuses_unbounded_provider_text():
    with pytest.raises(ValueError, match="rules"):
        _market(rules_primary="x" * (ec.MAX_TEXT_CHARS + 1))


def test_market_record_rejects_an_unknown_lifecycle_value():
    with pytest.raises(ValueError, match="lifecycle"):
        _market(lifecycle="trading")


def test_payoff_dataclass_rejects_floats():
    with pytest.raises(TypeError, match="float"):
        Payoff(model=ec.BINARY_UNIT, notional=1.0)  # type: ignore[arg-type]


# ---- isolation from venue adapters ----------------------------------------------------------


def test_event_contract_domain_never_imports_venue_adapters():
    # A fresh interpreter, so no reload swaps class identities under other tests.
    probe = (
        "import sys\n"
        "class Guard:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'krellbot.venues' or name.startswith('krellbot.venues.'):\n"
        "            raise ImportError('event-contract domain imported ' + name)\n"
        "        return None\n"
        "sys.meta_path.insert(0, Guard())\n"
        "import krellbot.domain.event_contract, krellbot.domain.event_prices\n"
        "print(sorted(m for m in sys.modules if m.startswith('krellbot.venues')))\n"
    )
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


# ---- review hardening ------------------------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: strategy_owner("edge-pack\n"),
        lambda: EventContractId(provider=KALSHI, environment=PRODUCTION, market_ticker="KX-T\n"),
        lambda: EventContractId(provider="kalshi\n", environment=PRODUCTION, market_ticker="KX-T"),
        lambda: OrderProvenance(
            owner=strategy_owner("p"), pack_id="p", pack_revision=REV_A + "\n", decision_id="d", intent_id="i"
        ),
        lambda: AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1\n"),
    ],
)
def test_a_trailing_newline_never_makes_a_second_identity(build):
    with pytest.raises(ValueError):
        build()


def test_record_reads_back_any_decimal_it_wrote():
    market = _market(
        price_grid=PriceGrid((PriceBand(D("0E-8"), D("1.00000000"), D("0.01000000")),)),
        quantity_rule=QuantityRule(step=D("1E-2"), minimum=D("1E-2")),
        provider_status="finalized",
        lifecycle=ec.FINALIZED,
        result="no",
        settlement_value=D("0E-7"),
    )
    data = market.to_dict()
    assert data["price_grid"]["bands"][0]["start"] == "0.00000000"
    assert data["settlement_value"] == "0.0000000"
    assert EventContractMarket.from_dict(data) == market


@pytest.mark.parametrize(
    ("provider_status", "lifecycle"),
    [("determined", ec.FINALIZED), ("closed", ec.OPEN), ("", ec.OPEN), ("active", ec.UNKNOWN)],
)
def test_lifecycle_must_be_what_the_provider_status_says(provider_status, lifecycle):
    with pytest.raises(ValueError, match="status"):
        _market(provider_status=provider_status, lifecycle=lifecycle)


def test_a_unit_binary_payoff_is_exactly_one_unit():
    with pytest.raises(ValueError, match="notional"):
        Payoff(model=ec.BINARY_UNIT, notional=D("10"))


def test_a_supported_market_grid_pays_what_its_payoff_pays():
    with pytest.raises(ValueError, match="payout"):
        _market(price_grid=PriceGrid((PriceBand(D("0"), D("100"), D("1")),), payout=D("100")))


def test_local_positions_are_never_split_by_a_shard():
    paper = AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="paper-1")
    with pytest.raises(ValueError, match="exchange_index"):
        PositionKey(account=paper, market=_market_id(), owner=strategy_owner("edge-pack"), exchange_index=0)


def test_a_production_position_is_the_same_whether_read_or_traded():
    read_only = AccountRef(mode=PRODUCTION_READ_ONLY, provider=KALSHI, account="acct", environment=PRODUCTION)
    execution = AccountRef(mode=PRODUCTION_EXECUTION, provider=KALSHI, account="acct", environment=PRODUCTION)
    owner = strategy_owner("edge-pack")
    a = PositionKey(account=read_only, market=_market_id(), owner=owner, exchange_index=0)
    b = PositionKey(account=execution, market=_market_id(), owner=owner, exchange_index=0)
    assert a.storage_key == b.storage_key
    # Local paper and replay ledgers stay apart from each other and from the provider.
    paper = AccountRef(mode=LOCAL_PAPER, provider=KALSHI, account="acct")
    replay = AccountRef(mode=OFFLINE_REPLAY, provider=KALSHI, account="acct")
    keys = {
        PositionKey(account=paper, market=_market_id(), owner=owner).storage_key,
        PositionKey(account=replay, market=_market_id(), owner=owner).storage_key,
        a.storage_key,
    }
    assert len(keys) == 3


def test_an_orders_owner_is_its_strategy():
    with pytest.raises(ValueError, match="owner"):
        OrderProvenance(
            owner=strategy_owner("alpha"), pack_id="beta", pack_revision=REV_A, decision_id="d", intent_id="i"
        )


def test_eligibility_lists_every_reason_at_once():
    paused_early = _market(provider_status="inactive", lifecycle=ec.PAUSED, open_ts_ms=NOW + 1)
    assert trading_eligibility(paused_early, now_ms=NOW).reasons == ("not_open", "before_open_time")


def test_a_market_that_closes_before_it_opens_is_refused():
    with pytest.raises(ValueError, match="close"):
        _market(open_ts_ms=NOW, close_ts_ms=NOW - 1)


def test_the_event_contract_prefix_is_not_a_spot_venue():
    from krellbot import secrets as kb_secrets

    assert EVENT_CONTRACT not in kb_secrets.VENUES
