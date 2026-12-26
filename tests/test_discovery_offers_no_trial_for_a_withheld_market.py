"""While the forecast split is sealed, Discovery shows a withheld market's quote but offers and runs no trial of it."""

from krellbot.application.forecast_split import FrozenSplit
from tests.test_forecast_split import damage
from tests.test_markets_read_api import call
from tests.test_prediction_discovery import BASE, post, read_pair
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_replay_refuses_a_withheld_market import ledgers, seal

fixture = recovery_fixture
# What only a row that offers a trial shows. The quote, its times and the other matches stay.
WINDOW = {"change_points": None, "from_ms": None, "from_bid": None, "from_ask": None, "trial": None}


def test_a_withheld_market_keeps_its_quote_but_offers_no_trial_and_its_trial_is_refused(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    plain, plain_headers = read_pair(tmp_path / "plain")
    (offered,) = call(plain, BASE, plain_headers)[2]["items"]
    expected = post(plain, plain_headers, offered["trial"])[::2]
    assert expected[0] == 200 and offered["matches"] == ["mover", "new", "closing_soon"]
    app, headers = read_pair(tmp_path)
    # The watched market's readings name KXTEST-26DEC, the event of the test forecast's market.
    digest = seal(tmp_path, client, clock)
    status, response, feed = call(app, BASE, headers)
    assert status == 200 and "no-store" in str(response)
    assert feed["items"] == [{**offered, **WINDOW, "matches": ["new", "closing_soon"], "reason": "forecast_withheld"}]
    made = ledgers(monkeypatch)
    assert post(app, headers, offered["trial"])[::2] == (409, {"code": "evidence_changed"})
    assert made == []
    FrozenSplit(tmp_path).reveal(digest)
    assert call(app, BASE, headers)[2]["items"] == [offered]
    assert post(app, headers, offered["trial"])[::2] == expected


def test_no_market_offers_a_trial_while_a_sealed_split_cannot_be_read(tmp_path, fixture):
    _, clock, client, _ = fixture
    app, headers = read_pair(tmp_path)
    (offered,) = call(app, BASE, headers)[2]["items"]
    # A sealed split that withholds nothing the market's readings name changes nothing.
    seal(tmp_path, client, clock, market="TEST", event="TEST")
    assert call(app, BASE, headers)[2]["items"] == [offered]
    assert post(app, headers, offered["trial"])[0] == 200
    damage(tmp_path, "UPDATE forecast_holdout_v1 SET digest='0'")
    (row,) = call(app, BASE, headers)[2]["items"]
    assert row == {**offered, **WINDOW, "matches": ["new", "closing_soon"], "reason": "forecasts_unavailable"}
    assert post(app, headers, offered["trial"])[::2] == (409, {"code": "evidence_changed"})


def test_a_withheld_market_with_one_comparable_book_is_not_told_that_another_scan_would_help(tmp_path, fixture):
    _, clock, client, _ = fixture
    # The market's terms changed between its two readings, so its window holds one book.
    app, headers = read_pair(tmp_path, rules="rules v2")
    (short,) = call(app, BASE, headers)[2]["items"]
    assert short["reason"] == "need_comparable_book"
    seal(tmp_path, client, clock)
    assert call(app, BASE, headers)[2]["items"] == [{**short, "reason": "forecast_withheld"}]
