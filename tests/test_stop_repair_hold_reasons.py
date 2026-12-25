"""The tick distinguishes a protected position from an unresolved stop lookup."""

import pytest
import test_live_missing_stop_is_replaced_not_sold as repair
from fakes.fake_kraken import order_info
from test_live_stop_repair_ignores_a_stop_the_person_placed import _manual_stop

live = repair.live


def _result(live):
    assert repair._tick(live, repair._bars("13")) == 0
    assert not live.stop_coids()
    assert not live.sells()
    return repair._bar_record(live.home, 3 * repair.H)


def _child(live, client):
    row = _manual_stop(live)
    if live.venue == "coinbase":
        row["client_order_id"] = client + "_stop"
    else:
        row["refid"] = "parent"
        row["cl_ord_id"] = " "
        live.exchange.closed_rows["parent"] = order_info(
            vol=str(live.qty), vol_exec=str(live.qty), status="closed", pair=live.pair, cl_ord_id=client
        )


def test_a_linked_child_protects_without_a_hold(live):
    _child(live, repair._coid(live.venue, live.pair, intent="entry", bar_ts=repair.ENTRY_BAR))
    record = _result(live)
    assert record["intent_refused"] is None
    assert "stop_repair_hold" not in record


def test_an_unmatched_child_explains_the_ownership_hold(live, capsys):
    _child(live, "abcdef012345678901")
    record = _result(live)
    assert record["stop_repair_hold"] == "stop_owner_unknown"
    message = capsys.readouterr().out
    assert "compare" in message
    assert "open order it could not read" not in message


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_legacy_reference_has_its_own_reason(live, capsys):
    _manual_stop(live)["userref"] = 42
    assert _result(live)["stop_repair_hold"] == "legacy_stop_reference"
    assert "older" in capsys.readouterr().out


def test_missing_side_is_distinct_from_an_unmatched_owner(live):
    row = _manual_stop(live)
    if live.venue == "kraken":
        del row["descr"]["type"]
    else:
        del row["side"]
    assert _result(live)["stop_repair_hold"] == "stop_side_unknown"


@pytest.mark.parametrize("live", ["coinbase"], indirect=True)
def test_missing_client_id_names_the_field(live):
    _manual_stop(live)["client_order_id"] = None
    assert _result(live)["stop_repair_hold"] == "stop_client_id_unknown"


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_failed_parent_check_never_prints_venue_payload(live, capsys, monkeypatch):
    _manual_stop(live)
    venue = live.make_venue()

    def unavailable(*args, **kwargs):
        raise OSError("private exchange response")

    monkeypatch.setattr(venue, "_own_stops", unavailable)
    assert repair._tick(live, repair._bars("13"), venue) == 0
    assert repair._bar_record(live.home, 3 * repair.H)["stop_repair_hold"] == "stop_lookup_failed"
    assert "private exchange response" not in capsys.readouterr().out
    assert not live.sells()
    assert not live.stop_coids()


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_reserved_coins_direct_the_operator_to_the_available_balance(live, capsys):
    _manual_stop(live)["vol"] = str(repair.EXTERNAL + live.qty)
    assert _result(live)["stop_repair_hold"] == "stop_coins_reserved"
    assert "available balance at Kraken" in capsys.readouterr().out
