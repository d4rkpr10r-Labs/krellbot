"""Exercise both public wire protocols and the paper ledger through authenticated HTTP.

The fixtures supply public GET responses and time. The ASGI routes, provider
adapters, strategy, database, and settlement reducer all run as in the workstation.
"""

import copy
import json
import time
from decimal import Decimal
from email.utils import formatdate
from urllib.parse import urlsplit

import pytest

from krellbot.data.kalshi_public import BASE_URL
from tests.fakes.fake_kalshi import binary_market
from tests.test_kalshi_public_markets import EVENT, SERIES
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_markets_read_api import BASE, PAPER, call, session
from tests.test_ns06_api import _build_app
from tests.test_polymarket_public_binary_markets import NOW
from tests.test_polymarket_public_binary_markets import Transport as PolymarketTransport


class VenueFixtures:
    def __init__(self):
        self.ms = NOW
        self.kalshi = binary_market()
        self.series = copy.deepcopy(SERIES)
        self.poly = PolymarketTransport()
        self.poly.yes["asks"] = [{"price": "0.62", "size": "20"}]
        self.poly.no["asks"] = [{"price": "0.40", "size": "20"}]
        self.calls = []
        self.pinned_token_times = {}

    def get_json(self, url):
        self.calls.append(url)
        self.ms += 1000
        if url.startswith(BASE_URL + "/"):
            path = urlsplit(url).path.removeprefix("/trade-api/v2")
            return {
                "/markets": {"markets": [self.kalshi], "cursor": ""},
                "/markets/" + KALSHI_ID: {"market": self.kalshi},
                "/markets/" + KALSHI_ID + "/orderbook": {
                    "orderbook_fp": {"yes_dollars": [["0.4000", "20.00"]], "no_dollars": [["0.5000", "20.00"]]},
                },
                "/events/KXTEST-26DEC": EVENT,
                "/series/KXHIGHNY": self.series,
                "/series/fee_changes": {"series_fee_change_arr": []},
                "/events/fee_changes": {"event_fee_changes": [], "cursor": ""},
            }[path]
        response = self.poly.get_json(url)
        if "/book?" in url:
            stamp = self.pinned_token_times.get(response["asset_id"], self.ms)
            response = {**response, "timestamp": str(stamp)}
        return response

    def get_json_with_metadata(self, url):
        body = self.get_json(url)
        return body, formatdate(self.ms / 1000, usegmt=True)


@pytest.fixture
def workstation(tmp_path, monkeypatch):
    venues = VenueFixtures()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(time, "time", lambda: venues.ms / 1000)
    monkeypatch.setattr(time, "time_ns", lambda: venues.ms * 1_000_000)
    app = _build_app(tmp_path)
    app.state.krellbot.prediction_transport = venues
    return app, session(app), venues


def config(provider, **changes):
    return {
        "provider": provider,
        "run_id": "weather-" + provider,
        "market_id": KALSHI_ID if provider == "kalshi" else "123",
        "probability_yes": "0.9" if provider == "kalshi" else "0.1",
        "capital": "10",
        "quantity": "5",
        "minimum_edge": "0.01",
        "source": "deterministic fixture forecast",
        "as_of_ms": NOW - 1000,
        "expires_at_ms": NOW + 600_000,
        **changes,
    }


def command(app, headers, action, **payload):
    status, _, body = call(app, PAPER + action, headers, method="POST", body=json.dumps(payload).encode())
    assert status == 200, body
    return body


@pytest.mark.parametrize(
    ("provider", "leg", "price", "fee"), [("kalshi", "yes", "0.50", "0.0875"), ("polymarket", "no", "0.40", "0.06")]
)
def test_discover_arm_fill_and_settle_once_after_restart(workstation, tmp_path, provider, leg, price, fee):
    app, headers, venues = workstation
    run = config(provider)
    market_id = run["market_id"]
    list_status, _, page = call(app, BASE + "?provider=" + provider, headers)
    assert list_status == 200 and [row["market_id"] for row in page["markets"]] == [market_id]
    status, _, detail = call(app, f"{BASE}/{market_id}?provider={provider}", headers)
    assert status == 200 and detail["provider"] == provider and detail["rules"]
    status, _, book = call(app, f"{BASE}/{market_id}/book?provider={provider}", headers)
    assert status == 200 and not book["stale"]
    assert Decimal(book[leg + "_asks"][0]["price"]) == Decimal(price)

    denied = call(app, PAPER + "arm", headers[:-1], method="POST", body=json.dumps(run).encode())
    assert denied[0] == 403
    assert call(app, PAPER + "runs", headers)[2] == {"runs": []}
    armed = command(app, headers, "arm", **run)
    assert armed["state"] == "armed" and armed["account"]["orders"] == []
    assert Decimal(armed["account"]["available"]) == Decimal(run["capital"])
    request = {"run_id": run["run_id"], "request_id": "initial-observation"}
    traded = command(app, headers, "tick", **request)
    decision = traded["last_decision"]
    assert decision["status"] == "filled", decision
    assert decision["intent"] == "buy_" + leg
    account = traded["account"]
    assert len(account["orders"]) == 1
    fill = account["orders"][0]["fills"][0]
    assert (Decimal(fill["price"]), Decimal(fill["quantity"]), Decimal(fill["fee"])) == (
        Decimal(price),
        Decimal(5),
        Decimal(fee),
    )
    balance = Decimal(run["capital"]) - 5 * Decimal(price) - Decimal(fee)
    assert Decimal(account["cash"]) == balance

    restarted = _build_app(tmp_path)
    restarted.state.krellbot.prediction_transport = venues
    headers = session(restarted)
    requests_made = len(venues.calls)
    retry = command(restarted, headers, "tick", **request)
    assert retry["account"] == account and retry["last_decision"] == decision
    assert len(venues.calls) == requests_made

    if provider == "kalshi":
        venues.kalshi.update(status="closed", result="")
    else:
        venues.poly.row.update(closed=True, outcomePrices='["1","0"]')
    pending = command(restarted, headers, "tick", run_id=run["run_id"], request_id="closed-no-result")
    assert pending["last_decision"]["status"] == "pending"
    assert Decimal(pending["account"]["cash"]) == balance
    if provider == "kalshi":
        venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    else:
        venues.poly.row["umaResolutionStatus"] = "resolved"
    settled = command(restarted, headers, "tick", run_id=run["run_id"], request_id="final-result")
    assert settled["last_decision"]["status"] == "settled", settled["last_decision"]
    (position,) = settled["account"]["positions"]
    assert Decimal(position["payout"]) == 5 and Decimal(position["quantity"]) == 0
    final = command(restarted, headers, "tick", run_id=run["run_id"], request_id="repeated-result")
    assert Decimal(final["account"]["cash"]) == balance + 5
    assert len(final["account"]["orders"]) == 1
    assert call(restarted, PAPER + "runs", headers)[2] == {"runs": [final]}


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_after_fee_edge_and_unavailable_fees_leave_funding_untouched(workstation, provider):
    app, headers, venues = workstation
    run = config(provider, probability_yes="0.50", minimum_edge="0.20")
    command(app, headers, "arm", **run)
    quiet = command(app, headers, "tick", run_id=run["run_id"], request_id="thin-edge")
    assert quiet["last_decision"]["status"] == "no_trade"
    assert quiet["last_decision"]["reason"] == "no_affordable_positive_edge"
    if provider == "kalshi":
        venues.series["series"]["fee_type"] = "unrecognized"
    else:
        venues.poly.row.pop("feeSchedule")
    refused = command(app, headers, "tick", run_id=run["run_id"], request_id="missing-fees")
    assert refused["last_decision"]["reason"] == "fee_schedule_unavailable"
    assert refused["account"] == quiet["account"]
    assert refused["account"]["orders"] == [] and Decimal(refused["account"]["available"]) == 10


def test_unmodeled_payoff_and_mismatched_token_are_refused(workstation):
    app, headers, venues = workstation
    run = config("polymarket")
    command(app, headers, "arm", **run)
    venues.poly.row["negRisk"] = True
    unsupported = command(app, headers, "tick", run_id=run["run_id"], request_id="negative-risk")
    assert unsupported["last_decision"]["reason"] == "unsupported_payoff"
    venues.poly.row["negRisk"] = False
    venues.poly.no["asset_id"] = venues.poly.yes["asset_id"]
    assert call(app, BASE + "/123/book?provider=polymarket", headers)[0] == 502
    invalid = command(app, headers, "tick", run_id=run["run_id"], request_id="wrong-token")
    assert invalid["last_decision"]["status"] == "refused"
    assert invalid["account"]["orders"] == [] and invalid["account"] == unsupported["account"]


def test_polymarket_waits_for_both_native_books_to_refresh_after_intent(workstation):
    app, headers, venues = workstation
    run = config("polymarket")
    command(app, headers, "arm", **run)
    # NO updates every read; only YES still serves the earlier exchange timestamp.
    venues.pinned_token_times[venues.poly.yes["asset_id"]] = NOW - 500
    waiting = command(app, headers, "tick", run_id=run["run_id"], request_id="choose-no")
    assert waiting["last_decision"]["reason"] == "awaiting_post_intent_book"
    assert waiting["last_decision"]["intent"] == "buy_no"
    assert waiting["account"]["orders"] == [] and Decimal(waiting["account"]["available"]) == 10

    venues.pinned_token_times.clear()
    filled = command(app, headers, "tick", run_id=run["run_id"], request_id="fresh-book")
    assert filled["last_decision"]["status"] == "filled", filled["last_decision"]
    (order,) = filled["account"]["orders"]
    assert order["provenance"]["decision_id"] == "choose-no"
    assert order["provenance"]["intent_id"] == "fresh-book"
