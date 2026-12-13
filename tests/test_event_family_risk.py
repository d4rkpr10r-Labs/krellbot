"""A second contract, owner or provider must not bypass a related-event cap."""

import json
from decimal import Decimal as D

import pytest

from krellbot.domain import event_prices as ep
from krellbot.storage.outbox import Outbox
from tests import test_prediction_market_workflow as runs
from tests.test_event_paper_ledger import NOW, OTHER, OWNER, execute, ledger, market
from tests.test_markets_read_api import HOST, call

workstation = runs.workstation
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
    assert call(app, PATH, [HOST])[0] == 403
    save(app, headers[:-1], limit(), expected=403)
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
