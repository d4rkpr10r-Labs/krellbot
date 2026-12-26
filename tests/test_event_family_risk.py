"""A second contract, owner or provider must not bypass a related-event cap."""

import asyncio
import json
import sqlite3
from decimal import Decimal as D

import pytest

from krellbot.api import risk as risk_api
from krellbot.application.observation_scheduler import ObservationScheduler
from krellbot.domain import event_prices as ep
from krellbot.execution import family_risk
from krellbot.predictions.fees import FeeSchedule
from krellbot.storage.database import OperationalStore, StoreBusy
from krellbot.storage.outbox import Outbox
from tests import test_prediction_market_workflow as runs
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW, OTHER, OWNER, execute, ledger, market
from tests.test_markets_read_api import HOST, call

workstation = runs.workstation
fixture = recovery.fixture  # Its public data puts every market in one event.
PATH = "/api/v1/paper/family-risk"


def limit(*events, usd="1.1", count=8):
    return {"events": list(events or ("kalshi:EVENT",)), "max_loss": {"USD": usd}, "max_markets": count}


def save(app, headers, *limits, revision=0, expected=200):
    payload = {"revision": revision, "limits": list(limits)}
    code, _, body = call(app, PATH, headers, method="PUT", body=json.dumps(payload).encode())
    assert code == expected, body
    return body


def account(tmp_path):
    wallet = ledger(tmp_path, account="workstation")
    for owner in (OWNER, OTHER):
        wallet.fund(owner, D(10))
    return wallet


def test_native_family_across_owners_includes_fees_and_never_nets_opposite_legs(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    save(app, headers, limit(usd="1.55"))
    from krellbot.predictions.fees import FeeSchedule

    assert execute(wallet, fees=FeeSchedule("quadratic", D(1)))["filled"] == "1.75"
    # 0.8375 + 0.7 = 1.5375, the paid fees put this over the limit.
    with pytest.raises(ValueError, match="family_max_loss"):
        execute(
            ledger(tmp_path, account="workstation"),
            "second",
            OTHER,
            market=market("BINARY-B"),
            intent=ep.BUY_NO,
            limit_price=D("0.70"),
            quantity=D(1),
        )
    assert wallet.snapshot(OTHER)["orders"] == []
    with pytest.raises(ValueError, match="family_identity_changed"):
        execute(wallet, "relabel", market=market(event_ticker="ELSE"))
    assert execute(wallet, "exit", intent=ep.SELL_YES, limit_price=D("0.30"), quantity=D(1))["filled"] == "1"


def test_settled_loss_persists_and_overlapping_caps_cover_related_events(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    final = market(
        lifecycle="finalized", provider_status="finalized", result="no", settlement_value=D(0), observed_at_ms=NOW + 1
    )
    assert wallet.observe(final, owner=OWNER)["status"] == "settled"
    report = save(app, headers, limit("kalshi:RELATED", usd="5"), limit("kalshi:EVENT", "kalshi:RELATED"))
    assert D(report["usage"][1]["loss"]["USD"]) == D("0.8375")
    assert report["usage"][1]["markets"] == 0
    with pytest.raises(ValueError, match="family_max_loss"):
        execute(wallet, "second", OTHER, market=market("BINARY-B", event_ticker="RELATED"))
    assert execute(wallet, "third", OTHER, market=market("BINARY-C", event_ticker="OTHER"))["filled"]


def test_pending_reserve_counts_and_tighter_cap_before_commit_releases_cash(workstation, tmp_path, monkeypatch):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    first = save(app, headers, limit())
    original = Outbox.dispatch

    def tighter(self, *args, **kwargs):
        with pytest.raises(ValueError, match="family_max_loss"):
            execute(wallet, "second", OTHER, market=market("BINARY-B"))
        save(app, headers, limit(usd="1"), revision=first["revision"])
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", tighter)
    order = execute(wallet)
    assert order["status"] == "cancelled" and order["cancel_reason"] == "family_max_loss"
    assert wallet.snapshot(OWNER)["available"] == "10"
    assert wallet.snapshot(OTHER)["orders"] == []


def test_a_concurrent_entry_cannot_slip_between_the_family_check_and_its_reservation(
    workstation, tmp_path, monkeypatch
):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    save(app, headers, limit())
    real = family_risk.check
    raced = []

    def check(conn, states, key):
        real(conn, states, key)
        if not raced:
            # Another run or the observation worker enters the same family right after this check.
            raced.append(key)
            with pytest.raises(StoreBusy):
                execute(ledger(tmp_path, account="workstation"), "second", OTHER, market=market("BINARY-B"))

    monkeypatch.setattr(family_risk, "check", check)
    assert execute(wallet)["status"] == "partial"
    with pytest.raises(ValueError, match="family_max_loss"):
        execute(wallet, "second", OTHER, market=market("BINARY-B"))
    assert raced == ["kalshi:EVENT"] and wallet.snapshot(OTHER)["orders"] == []


def test_observation_worker_admits_one_of_two_runs_entering_a_one_market_family(tmp_path, fixture, monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    svc, clock, _, config = fixture
    with OperationalStore(tmp_path / "ops.sqlite").transaction() as conn:
        family_risk.change(conn, {"revision": 0, "limits": [limit(usd="100", count=1)]})
    for run_id in ("first", "second"):
        svc.command("arm", {**config, "run_id": run_id, "market_id": "BINARY-" + run_id.upper()})
    worker = ObservationScheduler(tmp_path, providers=svc.providers, clock_ms=clock)
    assert worker.step(check_budgets={"kalshi": 2}, capture_budgets={})["runs"] == ["first", "second"]
    first, second = (run["last_decision"] for run in svc.status()["runs"])
    assert first["status"] == "filled"
    assert (second["status"], second["reason"]) == ("refused", "family_max_markets")


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_workstation_distinct_settlement_units_shared_market_count(workstation, provider):
    app, headers, venues = workstation
    poly = "polymarket:" + str(venues.poly.row["events"][0]["id"])
    group = limit("kalshi:KXTEST-26DEC", poly, usd="4", count=1)
    group["max_loss"]["pUSD"] = "3"
    save(app, headers, group)

    def tick(venue):
        pack = runs.config(venue)
        runs.command(app, headers, "arm", **pack)
        return runs.command(app, headers, "tick", run_id=pack["run_id"], request_id="buy")

    assert tick(provider)["last_decision"]["status"] == "filled"
    result = tick("kalshi" if provider == "polymarket" else "polymarket")
    assert result["last_decision"]["reason"] == "family_max_markets"
    assert result["account"]["orders"] == []
    usage = call(app, PATH, headers)[2]["usage"][0]
    assert {unit: D(value) for unit, value in usage["loss"].items()} == (
        {"USD": D("2.5875"), "pUSD": 0} if provider == "kalshi" else {"USD": 0, "pUSD": D("2.06")}
    )


def test_policy_is_authenticated_bounded_and_revision_checked(workstation):
    app, headers, _ = workstation
    host, origin, cookie, csrf = headers
    foreign_origin = ("Origin", "http://attacker.example")
    assert call(app, PATH, [HOST])[0] == 403
    assert call(app, PATH, [host, foreign_origin, cookie])[0] == 403
    assert call(app, PATH, [("Host", "attacker.example"), cookie])[0] == 403
    for denied in (
        [host, origin, cookie],
        [host, origin, csrf],
        [host, foreign_origin, cookie, csrf],
        [("Host", "attacker.example"), origin, cookie, csrf],
    ):
        save(app, denied, limit(), expected=403)
    assert call(app, PATH, headers)[2]["revision"] == 0
    for invalid in (
        limit(usd="NaN"),
        limit(usd=1),
        limit(usd="-1"),
        limit(count=True),
        limit("kalshi:BAD ID"),
        limit("polymarket:12"),
        limit("kalshi:A", "kalshi:A"),
        {"unknown": "x"},
    ):
        save(app, headers, invalid, expected=400)
    result = save(app, headers, limit())
    save(app, headers, expected=409)
    assert call(app, PATH, headers)[2] == result
    assert save(app, headers, revision=result["revision"])["limits"] == []


def test_damaged_ledger_reports_unknown_risk_instead_of_rejecting_a_valid_policy(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    with wallet.store.transaction() as conn:
        conn.execute("UPDATE ledger SET payload='{broken' WHERE kind='prediction_paper_v1'")
    assert save(app, headers, limit(), expected=503) == {"code": "family_risk_unknown"}
    assert call(app, PATH, headers)[0] == 503
    with wallet.store.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM ledger WHERE kind='event_family_policy_v1'").fetchone()[0] == 0


def test_earlier_unknown_positions_block_related_entries_until_observed(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    with wallet.store.transaction() as conn:
        conn.execute("UPDATE ledger SET payload=json_remove(payload, '$.family') WHERE kind='prediction_paper_v1'")
    result = save(app, headers, limit(usd="10"))
    assert result["unknown_units"] == ["USD"] and result["usage"][0]["loss"] is None
    with pytest.raises(ValueError, match="family_risk_unknown"):
        execute(wallet, "second", OTHER, market=market("BINARY-B"))
    wallet.observe(market(), owner=OWNER)
    assert call(app, PATH, headers)[2]["unknown_units"] == []
    assert execute(wallet, "second", OTHER, market=market("BINARY-B"))["status"] == "partial"


def test_unresolved_settlement_leaves_only_limits_on_its_own_family_unknown(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    void = market(lifecycle="finalized", provider_status="finalized", result="void", observed_at_ms=NOW + 1)
    assert wallet.observe(void, owner=OWNER)["status"] == "unresolved"
    report = save(app, headers, limit("kalshi:OTHER", usd="5"), limit("kalshi:EVENT", usd="5"))
    assert report["unknown_units"] == []
    assert report["families"] == [{"event": "kalshi:EVENT", "unit": "USD", "loss": None, "markets": None}]
    assert [row["breach"] for row in report["usage"]] == [None, "family_risk_unknown"]
    with pytest.raises(ValueError, match="family_risk_unknown"):
        execute(wallet, "second", OTHER, market=market("BINARY-B"))
    assert execute(wallet, "third", OTHER, market=market("BINARY-C", event_ticker="OTHER"))["status"] == "partial"
    corrected = market(
        lifecycle="finalized", provider_status="finalized", result="no", settlement_value=D(0), observed_at_ms=NOW + 2
    )
    assert wallet.observe(corrected, owner=OWNER)["status"] == "settled"
    assert call(app, PATH, headers)[2]["usage"][1] == {"loss": {"USD": "0.8375"}, "markets": 0, "breach": None}


def test_invalid_group_identity_cannot_shift_spending_to_another_provider(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    with wallet.store.transaction() as conn:
        conn.execute("""UPDATE ledger SET payload=json_replace(payload, '$.family.key','polymarket:12')
                        WHERE kind='prediction_paper_v1'""")
    result = save(app, headers, limit(usd="10"))
    assert result["unknown_units"] == ["USD"] and result["usage"][0]["loss"] is None
    with pytest.raises(ValueError, match="family_risk_unknown"):
        execute(wallet, "second", OTHER, market=market("BINARY-B"))


def test_unreadable_policy_refuses_new_buys_but_cannot_prevent_manual_close(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    with wallet.store.transaction() as conn:
        conn.execute("INSERT INTO ledger(kind,payload) VALUES ('event_family_policy_v1','{broken')")
    assert call(app, PATH, headers)[0] == 503
    with pytest.raises(ValueError, match="family_risk_unknown"):
        execute(wallet, "second", OTHER, market=market("BINARY-B"))
    assert execute(wallet, "close", intent=ep.SELL_YES, limit_price=D("0.30"), quantity=D("1.75"))["status"] == "filled"


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_position_without_an_event_is_named_until_its_run_checks_the_market(workstation, tmp_path, provider):
    app, headers, venues = workstation
    pack = runs.config(provider)
    runs.command(app, headers, "arm", **pack)
    assert runs.command(app, headers, "tick", run_id=pack["run_id"], request_id="buy")["last_decision"]["status"] == (
        "filled"
    )
    runs.command(app, headers, "stop", run_id=pack["run_id"])
    event = "kalshi:KXTEST-26DEC" if provider == "kalshi" else "polymarket:" + str(venues.poly.row["events"][0]["id"])
    before = call(app, PATH, headers)[2]["families"]
    assert [row["event"] for row in before] == [event]
    # Ledgers written before event identities hold the same rows without them.
    with OperationalStore(tmp_path / "ops.sqlite").transaction() as conn:
        conn.execute("UPDATE ledger SET payload=json_remove(payload, '$.family') WHERE kind='prediction_paper_v1'")
    named = {"provider": provider, "market": pack["market_id"], "run": pack["run_id"], "reason": "no_event_identity"}
    after = call(app, PATH, headers)[2]
    assert (after["unknown_units"], after["unknown_markets"], after["families"]) == (
        [family_risk.UNITS[provider]],
        [named],
        [],
    )
    # Check market now records the event its market has now, also for a stopped run.
    runs.command(app, headers, "tick", run_id=pack["run_id"], request_id="check")
    after = call(app, PATH, headers)[2]
    assert (after["unknown_units"], after["unknown_markets"], after["families"]) == ([], [], before)


def test_realized_profit_on_one_contract_is_not_credited_against_other_costs(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    final = market(
        lifecycle="finalized", provider_status="finalized", result="yes", settlement_value=D(1), observed_at_ms=NOW + 1
    )
    assert wallet.observe(final, owner=OWNER)["realized_pnl"] == "0.9125"
    execute(wallet, "second", OTHER, market=market("BINARY-B"))
    # Only the second contract's 0.8375 counts. The first one's profit offsets none of it.
    assert save(app, headers, limit(usd="5"))["usage"][0]["loss"] == {"USD": "0.8375"}


def test_a_runs_realized_loss_still_counts_after_another_run_enters_its_market(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    execute(wallet, "close", intent=ep.SELL_YES, limit_price=D("0.30"), quantity=D("1.75"))
    later = {"limit_price": D("0.55"), "quantity": D(1), "book_observed_ms": NOW + 2, "now_ms": NOW + 2}
    assert execute(wallet, "second", OTHER, **later)["filled"] == "1"
    # The first run's realized loss of 0.3125 and the second run's cost of 0.55 both count.
    assert save(app, headers, limit(usd="5"))["usage"][0]["loss"] == {"USD": "0.8625"}


@pytest.mark.parametrize("stage", ["admission", "fill"])
def test_a_damaged_amount_leaves_family_risk_unknown_at_admission_and_fill(workstation, tmp_path, monkeypatch, stage):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet, "first", OTHER, market=market("BINARY-B"))
    save(app, headers, limit(usd="5"))

    def damage():
        # A NaN passes addition and fails only in the comparison with a limit.
        with wallet.store.transaction() as conn:
            conn.execute("""UPDATE ledger SET payload=json_set(payload, '$.position.cost_basis', 'NaN')
                            WHERE kind='prediction_paper_v1' AND json_extract(payload, '$.position') IS NOT NULL""")

    if stage == "admission":
        damage()
        with pytest.raises(ValueError, match="family_risk_unknown"):
            execute(wallet)
        return
    original = Outbox.dispatch

    def dispatch(self, *args, **kwargs):
        damage()
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", dispatch)
    order = execute(wallet)
    assert (order["status"], order["cancel_reason"]) == ("cancelled", "family_risk_unknown")


def test_without_a_covering_limit_a_moved_market_is_entered_and_counts_once_toward_each_event(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    later = {"limit_price": D("0.55"), "quantity": D(1), "book_observed_ms": NOW + 2, "now_ms": NOW + 2}
    # The provider moved this market to another event. With no limits set, nothing changes.
    assert execute(wallet, "moved", market=market(event_ticker="MOVED"), **later)["filled"] == "1"
    report = save(app, headers, limit(usd="5"), limit("kalshi:MOVED", usd="5"), limit("kalshi:EVENT", "kalshi:MOVED"))
    assert [(row["loss"], row["markets"]) for row in report["usage"]] == [({"USD": "1.3875"}, 1)] * 3
    assert report["usage"][2]["breach"] == "family_max_loss"
    report = save(app, headers, limit("kalshi:THIRD"), revision=report["revision"])
    with pytest.raises(ValueError, match="family_identity_changed"):
        execute(
            wallet,
            "third",
            market=market(event_ticker="THIRD"),
            **{**later, "book_observed_ms": NOW + 3, "now_ms": NOW + 3},
        )
    # A limit on an event recorded earlier also refuses an entry under a new one.
    save(app, headers, limit("kalshi:MOVED", usd="5"), revision=report["revision"])
    with pytest.raises(ValueError, match="family_identity_changed"):
        execute(
            wallet,
            "fourth",
            market=market(event_ticker="FOURTH"),
            **{**later, "book_observed_ms": NOW + 4, "now_ms": NOW + 4},
        )


def test_an_observed_move_counts_a_held_market_toward_both_events(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    wallet.observe(market(event_ticker="MOVED"), owner=OWNER)
    report = save(app, headers, limit(usd="5"), limit("kalshi:MOVED", usd="5"))
    assert [row["loss"] for row in report["usage"]] == [{"USD": "0.8375"}] * 2


def test_external_inventory_never_counts_or_leaves_a_unit_unknown(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    wallet.record_external(market("HELD"), leg=ep.YES, quantity=D(5))
    report = save(app, headers, limit(usd="1.060202", count=1))
    assert (report["unknown_units"], report["unknown_markets"], report["families"]) == ([], [], [])
    assert report["usage"] == [{"loss": {"USD": "0"}, "markets": 0, "breach": None}]
    assert execute(wallet)["status"] == "partial"


def test_an_entry_exactly_at_both_limits_is_admitted_and_a_pending_sale_adds_nothing(
    workstation, tmp_path, monkeypatch
):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    # Its reservation of 1.060202 and its one market equal the limits.
    save(app, headers, limit(usd="1.060202", count=1))
    assert execute(wallet)["status"] == "partial"
    seen = []
    original = Outbox.dispatch

    def pending(self, *args, **kwargs):
        seen.append(call(app, PATH, headers)[2]["usage"])
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", pending)
    # Fees above the proceeds make this sale reserve cash. It still adds no exposure.
    sale = execute(
        wallet, "exit", intent=ep.SELL_YES, limit_price=D("0.30"), quantity=D(1), fees=FeeSchedule("quadratic", D(25))
    )
    assert D(sale["cash_change"]) < 0
    assert seen == [[{"loss": {"USD": "0.8375"}, "markets": 1, "breach": None}]]


def test_a_pending_buy_adds_its_reservation_to_the_same_runs_position(workstation, tmp_path, monkeypatch):
    app, headers, _ = workstation
    wallet = account(tmp_path)
    execute(wallet)
    save(app, headers, limit(usd="5"))
    seen = []
    original = Outbox.dispatch

    def pending(self, *args, **kwargs):
        seen.append(call(app, PATH, headers)[2]["usage"])
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", pending)
    more = {"limit_price": D("0.55"), "quantity": D(1), "book_observed_ms": NOW + 2, "now_ms": NOW + 2}
    assert execute(wallet, "more", **more)["filled"] == "1"
    # The position's 0.8375 and the purchase's reservation of 0.550303 both count.
    assert seen == [[{"loss": {"USD": "1.387803"}, "markets": 1, "breach": None}]]


def test_a_negative_zero_loss_limit_is_refused(workstation):
    app, headers, _ = workstation
    for spelling in ("-0", "-0.00"):
        save(app, headers, limit(usd=spelling), expected=400)
    assert save(app, headers, limit(usd="0"))["limits"][0]["max_loss"] == {"USD": "0"}


def test_a_deeply_nested_ledger_row_reports_unknown_risk(workstation, tmp_path):
    app, headers, _ = workstation
    store = OperationalStore(tmp_path / "ops.sqlite")
    with store.transaction() as conn:
        conn.execute(
            "INSERT INTO ledger(kind,payload) VALUES ('prediction_paper_v1',?)", ("[" * 100000 + "]" * 100000,)
        )
    assert call(app, PATH, headers)[:3:2] == (503, {"code": "family_risk_unknown"})
    assert save(app, headers, limit(), expected=503) == {"code": "family_risk_unknown"}
    assert family_risk.policy(store.connect()) == (0, [])


def test_a_busy_store_refuses_a_policy_change_with_its_own_code(workstation, tmp_path):
    app, headers, _ = workstation
    store = OperationalStore(tmp_path / "ops.sqlite")
    with store.transaction():
        assert save(app, headers, limit(), expected=503) == {"code": "store_busy"}
    assert family_risk.policy(store.connect()) == (0, [])


@pytest.mark.parametrize("fault", [StoreBusy, sqlite3.OperationalError])
def test_a_saved_policy_whose_usage_cannot_be_read_names_its_revision(workstation, monkeypatch, fault):
    app, headers, _ = workstation
    real = risk_api._report
    reads = []

    def read(store):
        reads.append(store)
        if len(reads) == 2:
            # The read before the change and later reads succeed. Only the one after its commit fails.
            raise fault("unreadable")
        return real(store)

    monkeypatch.setattr(risk_api, "_report", read)
    body = json.dumps({"revision": 0, "limits": [limit()]}).encode()
    code, sent, result = call(app, PATH, headers, method="PUT", body=body)
    saved = call(app, PATH, headers)[2]
    assert saved["revision"] > 0 and saved["limits"] == [limit()]
    expected = {"code": "family_policy_saved_usage_unknown", "revision": saved["revision"]}
    assert (code, result, sent["cache-control"]) == (503, expected, "no-store")


def test_a_policy_change_reports_after_its_commit_and_off_the_event_loop(workstation, tmp_path, monkeypatch):
    app, headers, _ = workstation
    real = family_risk.report
    seen = []

    def report(conn, states):
        try:
            asyncio.get_running_loop()
            on_loop = True
        except RuntimeError:
            on_loop = False
        # Another writer can take the store while the report is read.
        with OperationalStore(tmp_path / "ops.sqlite").transaction():
            seen.append(on_loop)
        return real(conn, states)

    monkeypatch.setattr(family_risk, "report", report)
    assert save(app, headers, limit())["revision"] > 0
    assert seen and not any(seen)
