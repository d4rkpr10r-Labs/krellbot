"""Live preflight answers only what its order check found.

Through the real ``live.preflight`` handler and Kraken adapter, with a fake
keyring, a fake exchange and fake candles:

* only a canonical draft ID reaches the draft store: a loadable draft planted
  outside ``drafts/`` and named by a traversal ID is not read, and no order
  check is sent;
* a validate reply that carries a ``txid`` is not reported as accepted;
* a ``ZUSD`` balance counts as USD cash for the order size;
* the text of a failure never reaches the answer;
* the exchange minimums and a missing or unvalidated draft are refused in
  fixed, plain words;
* a missing draft never hides an earlier refusal: the wrong account, a mode
  that is not sandbox, or a key that can withdraw.

The network is refused.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
import test_live_preflight_real_transport as api
from fakes.fake_kraken import FakeKrakenTransport

from krellbot.application.strategy import StrategyDraftService
from krellbot.data import scheduled_venues
from krellbot.pack.model import Candle

PAIR = "XXBTZUSD"
HOUR_MS = 3_600_000
CLOSE = Decimal(60000)
ACCEPTED = {
    "error": [],
    "result": {"descr": {"order": "buy 0.00165838 XBTUSD @ market", "close": "close position @ stop loss 57000.0"}},
}
SELECT_A_REVISION = "Select a saved, validated strategy revision to check this order."


def _pack() -> dict:
    return {
        "schema_version": 1,
        "id": "preflight-answers",
        "version": "1.0.0",
        "label": "Preflight answers",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 10, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": "kraken", "pair": PAIR}],
    }


def _candles() -> list[Candle]:
    return [
        Candle(ts_ms=n * HOUR_MS, open=CLOSE, high=CLOSE + 1, low=CLOSE - 1, close=CLOSE, volume=Decimal(100))
        for n in range(3)
    ]


def _validated_revision(home) -> str:
    drafts = StrategyDraftService(home=home)
    revision = drafts.create(_pack())["revision_id"]
    drafts.validate(revision)
    return revision


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network refused in live preflight tests")

    monkeypatch.setattr("krellbot.tls.urlopen", refuse)


@pytest.fixture
def preflight(home, fresh_keyring, monkeypatch):
    """Run one ``live.preflight`` for ``revision`` against a fake Kraken account."""

    monkeypatch.delenv("KRELLBOT_KRAKEN_KEY", raising=False)
    monkeypatch.delenv("KRELLBOT_KRAKEN_SECRET", raising=False)
    api._store_kraken_key(fresh_keyring)
    candle_reads: list[tuple] = []

    def run(
        revision,
        *,
        replies=(ACCEPTED,),
        balances=None,
        asset_pairs=None,
        candle_failure=None,
        permissions=(),
        **fields,
    ):
        def fetch(venue, pair, timeframe, transport, *, include_forming=True):
            candle_reads.append((venue, pair, timeframe, include_forming))
            if candle_failure is not None:
                raise candle_failure
            return _candles()

        monkeypatch.setattr(scheduled_venues, "fetch_public_candles", fetch)
        exchange = FakeKrakenTransport(
            list(replies),
            api_key_info={"permissions": [*api._TRADE_ONLY_PERMS, *permissions]},
            balances={"ZUSD": "1000"} if balances is None else balances,
            asset_pairs=asset_pairs,
        )
        app = api._build_app(home)
        api._enable_keys(app, exchange)
        payload = api._preflight_payload(revision_id=revision, **fields)
        status, _, body, _ = api._post_json(app, "/api/v1/commands", payload, headers=api._bootstrap(app))
        assert status == 200, body
        checks = [call.form for call in exchange.calls if call.url.endswith("/AddOrder")]
        return json.loads(body), body, checks, candle_reads

    return run


def test_a_traversal_id_does_not_read_a_draft_planted_outside_the_store(home, preflight):
    drafts = StrategyDraftService(home=home)
    revision = _validated_revision(home)
    stored = drafts.revision_path(revision)
    (home / "outside.json").write_bytes(stored.read_bytes())
    (home / "outside.meta.json").write_bytes(stored.with_name(f"{revision}.meta.json").read_bytes())
    traversal = "../../outside"
    # The planted draft is real and loadable: only the handler's ID check keeps it out.
    assert drafts.pack_for_arm(traversal)[1] == drafts.pack_for_arm(revision)[1]

    answer, _, checks, candle_reads = preflight(traversal)

    assert answer["ok"] is True
    assert answer["order_checked"] is False
    assert "Order not checked" in answer["message"]
    assert candle_reads == []
    assert checks == []


def test_a_validate_reply_with_a_txid_is_not_reported_as_accepted(home, preflight):
    placed = {
        "error": [],
        "result": {"descr": {"order": "buy 0.00165838 XBTUSD @ market"}, "txid": ["OQCLML-BW3P3-BUCMWZ"]},
    }

    answer, _, checks, _ = preflight(_validated_revision(home), replies=[placed])

    assert answer["ok"] is False
    assert (answer["code"], answer["effect"]) == ("preflight_blocked", "refused")
    assert "accepts" not in answer["message"]
    assert answer.get("order_checked") is not True
    assert [form["validate"] for form in checks] == ["true"]


def test_a_zusd_balance_counts_as_usd_cash_for_the_order_size(home, preflight):
    answer, _, checks, _ = preflight(_validated_revision(home), balances={"ZUSD": "1000", "XXBT": "0"})

    assert answer["ok"] is True
    assert answer["order_checked"] is True
    [check] = checks
    assert check["validate"] == "true"
    # The pack spends at most 10% of the account: 100 of the 1000 ZUSD, fees included.
    assert Decimal(99) < Decimal(check["volume"]) * CLOSE <= Decimal(100)


def test_the_text_of_a_failed_candle_read_never_reaches_the_answer(home, preflight):
    answer, body, checks, candle_reads = preflight(
        _validated_revision(home), candle_failure=OSError("private candle detail")
    )

    assert len(candle_reads) == 1
    assert b"private" not in body
    assert answer["ok"] is False
    assert (answer["code"], answer["effect"]) == ("preflight_blocked", "refused")
    assert checks == []


def test_a_first_buy_below_the_pair_minimum_is_refused_before_the_exchange_is_asked(home, preflight):
    minimum = {PAIR: {"ordermin": "1", "costmin": "0.5", "lot_decimals": 8, "pair_decimals": 1}}

    answer, _, checks, _ = preflight(_validated_revision(home), asset_pairs=minimum)

    assert answer["ok"] is False
    assert answer["message"] == "The first buy is below the exchange minimum."
    assert checks == []


def test_kraken_s_order_minimum_refusal_is_given_in_plain_words(home, preflight):
    refused = {"error": ["EOrder:Order minimum not met"], "result": {}}

    answer, _, checks, _ = preflight(_validated_revision(home), replies=[refused])

    assert answer["ok"] is False
    assert answer["message"] == "The buy is below Kraken\u2019s order minimum."
    assert [form["validate"] for form in checks] == ["true"]


@pytest.mark.parametrize("stored", ["missing", "unvalidated"])
def test_a_missing_or_unvalidated_draft_is_refused_in_plain_words(home, preflight, stored):
    drafts = StrategyDraftService(home=home)
    if stored == "missing":
        revision = "ab" * 32
    else:
        revision = drafts.create(_pack())["revision_id"]
    assert drafts.get(revision) is None or drafts.get(revision)["runnable"] is False

    answer, _, checks, candle_reads = preflight(revision)

    assert answer["ok"] is False
    assert (answer["code"], answer["effect"]) == ("preflight_blocked", "refused")
    assert answer["message"] == SELECT_A_REVISION
    assert candle_reads == []
    assert checks == []


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"account_id": "coinbase"}, "account_mismatch"),
        ({"mode": "live"}, "mode_not_sandbox"),
        ({"permissions": ("withdraw-funds",)}, "key_withdraw_capable"),
    ],
)
def test_a_missing_draft_does_not_hide_an_earlier_refusal(preflight, fields, code):
    answer, _, checks, candle_reads = preflight("ab" * 32, **fields)

    assert answer["ok"] is False
    assert answer["code"] == code
    assert answer["message"] != SELECT_A_REVISION
    assert candle_reads == []
    assert checks == []
