"""A discovery score cannot overrule the local rule reviewer."""

import copy
import json
import random
import re
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot.application import cross_venue
from krellbot.application.cross_venue import scan
from krellbot.application.rule_mapping import RuleReview
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import call
from tests.test_paired_simulation import approve, scenario
from tests.test_prediction_replay_refusals import tree

workstation = events.workstation
PATH = "/api/v1/research/candidates"


def sample(home, venues):
    s = scenario(home, venues)
    rows = {
        p: [{"title": "Will BTC exceed $90,000 by Friday?", "terms": terms, "frame": s["observations"][p]}]
        for p, terms in s["contracts"].items()
    }
    return {**rows, "at_ms": s["at_ms"], "exclude": []}, s


def test_match_binds_review_and_quotes_cannot_imply_execution(tmp_path, workstation):
    app, headers, venues = workstation
    query, s = sample(tmp_path, venues)
    before = scan(tmp_path, **query)
    [item] = before["candidates"]
    assert not item["equivalent"] and item["review"] == "unreviewed"
    # Two matching declarations are not a verdict until the exact pair is approved.
    assert item["orientation"] == "unknown" and item["basis"] == "quote_only"
    assert item["declared_orientation"] == {"kalshi": "yes", "polymarket": "yes"}
    assert item["quotes"]["kalshi"]["status"] == item["quotes"]["polymarket"]["status"] == "current"
    assert item["quotes"]["kalshi"]["yes"]["currency"] == "USD"
    assert item["quotes"]["polymarket"]["no"]["currency"] == "pUSD"
    for venue, side in (("kalshi", "yes"), ("polymarket", "no")):
        terms = item["quotes"][venue][side]
        # The venue's minimum order, never a size read from the book.
        assert set(terms) == {"status", "ask", "minimum", "fee", "cost", "fee_schedule", "currency"}
        assert terms["status"] == "estimated" and Decimal(terms["fee"]) > 0
        assert Decimal(terms["cost"]) == Decimal(terms["ask"]) * Decimal(terms["minimum"]) + Decimal(terms["fee"])
    assert item["quotes"]["polymarket"]["no"]["fee_schedule"] == {"rate": "0.05"}
    # Kalshi rounds one order's cash to $0.0001, so a 0.01-contract order pays
    # 0.0002, not a hundredth of the 0.0175 fee on one contract.
    assert item["quotes"]["kalshi"]["yes"] == {
        "status": "estimated",
        "ask": "0.5",
        "minimum": "0.01",
        "fee": "0.0002",
        "cost": "0.0052",
        "fee_schedule": {"fee_type": "quadratic", "multiplier": "1"},
        "currency": "USD",
    }
    assert "profit" not in json.dumps(item)
    approve(tmp_path, s)
    [next_item] = scan(tmp_path, **query)["candidates"]
    assert next_item["equivalent"] and next_item["review"] == "approve"
    assert next_item["orientation"] == "same"
    expiry = query["at_ms"] + 61000
    query["at_ms"] = expiry
    stale = scan(tmp_path, **query)["candidates"][0]
    assert stale["quotes"] == {"kalshi": {"status": "stale"}, "polymarket": {"status": "stale"}}
    assert not stale["equivalent"] and "unverified_frame" in stale["blocked"]
    assert stale["orientation"] == "unknown"
    body = json.dumps(query).encode()
    assert call(app, PATH, headers[:-1], "POST", body)[0] == 403
    assert call(app, PATH, headers, "POST", body)[2]["candidates"] == [stale]


def test_inversion_unknown_fees_mismatches_and_exclusions_are_independent(tmp_path, workstation):
    _, _, venues = workstation
    query, s = sample(tmp_path, venues)
    second = query["polymarket"][0]
    second["title"] = "Will BTC stay below $90000 by Friday?"
    second["terms"]["orientation"] = "no"
    second["frame"]["fees"] = None
    [item] = scan(tmp_path, **query)["candidates"]
    # Differing declarations do not prove an inversion. The pair stays for review, unapprovable as it is.
    assert item["orientation"] == "unknown" and "orientation" in item["blocked"]
    assert item["declared_orientation"] == {"kalshi": "yes", "polymarket": "no"}
    assert not item["equivalent"]
    with pytest.raises(ValueError):
        RuleReview(tmp_path).decide(s["contracts"], item["review_sha256"], "approve")
    assert item["quotes"]["polymarket"]["yes"]["status"] == "fees_unknown"
    assert item["quotes"]["polymarket"]["yes"]["fee"] is None
    assert item["quotes"]["polymarket"]["yes"]["cost"] is None
    assert item["quotes"]["polymarket"]["yes"]["fee_schedule"] is None
    assert item["quotes"]["kalshi"]["yes"]["fee"] is not None
    key = [s["contracts"][p]["market_id"] for p in ("kalshi", "polymarket")]
    assert not scan(tmp_path, **{**query, "exclude": [key]})["candidates"]
    RuleReview(tmp_path).decide(s["contracts"], item["review_sha256"], "reject")
    assert not scan(tmp_path, **query)["candidates"]


def test_unrelated_market_and_different_threshold_not_matched_even_on_similar_questions(tmp_path, workstation):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    for title in ("What will the unemployment rate be?", "Will BTC exceed $95,000 by Friday?"):
        query["polymarket"][0]["title"] = title
        assert scan(tmp_path, **query)["candidates"] == []
    for count in (2, 17):
        with pytest.raises(ValueError):
            scan(tmp_path, **{**query, "kalshi": query["kalshi"] * count})


def test_revised_terms_cannot_borrow_an_old_approval(tmp_path, workstation):
    _, _, venues = workstation
    query, s = sample(tmp_path, venues)
    approve(tmp_path, s)
    query["polymarket"][0]["frame"]["market"]["rules_primary"] = "updated after review"
    [item] = scan(tmp_path, **query)["candidates"]
    assert not item["equivalent"]
    assert item["quotes"]["polymarket"] == {"status": "terms_change"}


@pytest.mark.parametrize(
    ("kalshi", "polymarket", "nominated"),
    [
        ("Will BTC exceed $100k by Friday?", "Will BTC exceed $100,000 by Friday?", True),
        ("Will BTC exceed $100k by Friday?", "Will BTC exceed $100 by Friday?", False),
        ("Will BTC exceed $1.5M by Friday?", "Will BTC exceed $1,500,000 by Friday?", True),
        ("Will BTC exceed 100 thousand by Friday?", "Will BTC exceed 100 by Friday?", False),
        ("Will CPI rise 5% in 2026?", "Will CPI rise 5 percent in 2026?", True),
        ("Will CPI rise 5% in 2026?", "Will CPI rise 5 in 2026?", False),
        ("Will CPI rise .5% in 2026?", "Will CPI rise 5% in 2026?", False),
        ("Will CPI rise 0.5% in 2026?", "Will CPI rise .50% in 2026?", True),
        ("Will GDP growth be below -1% in 2026?", "Will GDP growth be below 1% in 2026?", False),
        ("Will Chicago fall below \u22125\u00b0F on Friday?", "Will Chicago fall below 5\u00b0F on Friday?", False),
        ("Will CPI rise 5% in 2026?", "Will CPI rise 5% in 2025?", False),
        ("Will BTC exceed $90k on 2026-12-31?", "Will BTC exceed $90,000 on 2026-12-31?", True),
    ],
)
def test_title_numbers_keep_their_sign_scale_and_percent(tmp_path, workstation, kalshi, polymarket, nominated):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    query["kalshi"][0]["title"], query["polymarket"][0]["title"] = kalshi, polymarket
    assert bool(scan(tmp_path, **query)["candidates"]) is nominated


@pytest.mark.parametrize(
    ("kalshi", "polymarket"),
    [
        ("Will BTC be above $90,000 on Friday?", "Will BTC be below $90,000 on Friday?"),
        ("Will BTC close over $90,000 on Friday?", "Will BTC close under $90,000 on Friday?"),
        ("Will BTC be at least $90,000 on Friday?", "Will BTC be at most $90,000 on Friday?"),
        ("Will BTC exceed $90,000 by Friday?", "Will BTC fail to exceed $90,000 by Friday?"),
        ("Will the Chiefs win on Sunday?", "Will the Chiefs lose on Sunday?"),
        ("Will Democrats win the House in 2026?", "Will Republicans win the House in 2026?"),
        ("Will the Chiefs win Super Bowl LX?", "Will the Eagles win Super Bowl LX?"),
        ("Will the Chiefs beat the Eagles on Sunday?", "Will the Eagles beat the Chiefs on Sunday?"),
        ("Will BTC exceed $90,000 by Friday?", "BTC isn\u02bct above $90,000 by Friday?"),
        ("Will BTC exceed $90,000 by Friday?", "BTC dont exceed $90,000 by Friday?"),
        ("Will BTC exceed $90,000 by Friday?", "Will BTC not exceed $90,000 by Friday?"),
        ("Will BTC never exceed $90,000 by Friday?", "BTC won't exceed $90,000 by Friday?"),
    ],
)
def test_titles_and_declarations_alone_never_make_a_pair_the_same_bet(tmp_path, workstation, kalshi, polymarket):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    query["kalshi"][0]["title"], query["polymarket"][0]["title"] = kalshi, polymarket
    # Opposite or exclusive questions stay on the list for review.
    [item] = scan(tmp_path, **query)["candidates"]
    # Both contracts declare yes, but one declaration serves every partner of its contract.
    assert item["orientation"] == "unknown" and not item["equivalent"]
    assert item["declared_orientation"] == {"kalshi": "yes", "polymarket": "yes"}


@pytest.mark.parametrize(
    ("change", "status"),
    [
        (lambda raw, at: raw.update(fees=None), "fees_unknown"),
        (lambda raw, at: raw.update(fees={"fee_type": "quadratic", "multiplier": "1"}), "fees_unverified"),
        (lambda raw, at: raw["fees"].update(waiver_until_ms=at), "fees_expired"),
        (lambda raw, at: raw["fees"].update(valid_until_ms=raw["captured_at_ms"] + 1000), "fees_expired"),
    ],
    ids=["missing", "unversioned", "waiver_ended", "known_change"],
)
def test_kalshi_fee_terms_that_do_not_hold_at_the_reference_time_leave_the_cost_unknown(
    tmp_path, workstation, change, status
):
    _, _, venues = workstation
    query, s = sample(tmp_path, venues)
    approve(tmp_path, s)
    raw = query["kalshi"][0]["frame"]
    change(raw, query["at_ms"])
    [item] = scan(tmp_path, **query)["candidates"]
    quotes = item["quotes"]["kalshi"]
    assert quotes["status"] == "current" and item["equivalent"]
    for side, ask in (("yes", "0.5"), ("no", "0.6")):
        assert quotes[side] == {
            "status": status,
            "ask": ask,
            "minimum": "0.01",
            "fee": None,
            "cost": None,
            "fee_schedule": None,
            "currency": "USD",
        }


def test_a_zero_fee_during_a_kalshi_waiver_shows_when_the_waiver_ends(tmp_path, workstation):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    ends = query["at_ms"] + 1
    query["kalshi"][0]["frame"]["fees"]["waiver_until_ms"] = ends
    [item] = scan(tmp_path, **query)["candidates"]
    for side, ask in (("yes", "0.5"), ("no", "0.6")):
        quote = item["quotes"]["kalshi"][side]
        assert quote["status"] == "estimated" and quote["fee"] == "0"
        assert Decimal(quote["cost"]) == Decimal(ask) * Decimal("0.01")
        assert quote["fee_schedule"] == {"fee_type": "quadratic", "multiplier": "1", "waiver_until_ms": str(ends)}


@pytest.mark.parametrize(("provider", "currency"), [("kalshi", "pUSD"), ("polymarket", "USD")])
def test_a_capture_settling_in_another_venues_cash_is_not_quoted(tmp_path, workstation, provider, currency):
    _, _, venues = workstation
    query, s = sample(tmp_path, venues)
    approve(tmp_path, s)
    query[provider][0]["frame"]["market"]["payoff"]["currency"] = currency
    [item] = scan(tmp_path, **query)["candidates"]
    assert item["quotes"][provider] == {"status": "currency_mismatch"}
    assert not item["equivalent"] and "unverified_frame" in item["blocked"]


@pytest.mark.parametrize(
    ("change", "status"),
    [
        # A deep level that the best ask never reaches still refuses the side.
        (lambda book: book["no_asks"].append({"price": "0.405", "quantity": "1"}), "invalid_depth"),
        (lambda book: book["no_bids"].append({"price": "0.105", "quantity": "1"}), "invalid_depth"),
        (lambda book: book["no_bids"].append({"price": "0.35", "quantity": "1"}), "invalid_depth"),
        (lambda book: book["no_bids"][0].update(price="0.40"), "crossed"),
        (lambda book: book.update(no_asks=[]), "no_depth"),
    ],
    ids=["off_grid_ask", "off_grid_bid", "unordered_bids", "locked", "empty"],
)
def test_one_malformed_level_refuses_only_that_sides_quote(tmp_path, workstation, change, status):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    change(query["polymarket"][0]["frame"]["book"])
    [item] = scan(tmp_path, **query)["candidates"]
    quotes = item["quotes"]["polymarket"]
    assert quotes["status"] == "current"
    assert quotes["no"] == {"status": status} and quotes["yes"]["status"] == "estimated"


@pytest.mark.parametrize(
    ("provider", "change", "status"),
    [
        ("polymarket", lambda row, at: row.update(frame=None), "missing"),
        ("polymarket", lambda row, at: row.update(frame={"captured_at_ms": 1}), "invalid"),
        ("polymarket", lambda row, at: row["frame"]["book"]["no_asks"][0].update(price="1.2"), "invalid"),
        # Kalshi's NO asks are its YES bids seen from the other side.
        ("kalshi", lambda row, at: row["frame"]["book"]["no_asks"][0].update(price="0.59"), "invalid"),
        (
            "kalshi",
            lambda row, at: row["frame"]["book"].update(observed_at_ms=row["frame"]["captured_at_ms"] + 1),
            "invalid",
        ),
        ("kalshi", lambda row, at: row["frame"].update(captured_at_ms=at + 1), "ineligible"),
        ("polymarket", lambda row, at: row["frame"]["market"].update(rules_secondary="Another index"), "source_change"),
    ],
    ids=[
        "missing",
        "unreadable",
        "price_above_one",
        "kalshi_no_asks",
        "book_after_capture",
        "capture_after_at",
        "source",
    ],
)
def test_a_capture_that_fails_a_check_says_why_it_has_no_quote(tmp_path, workstation, provider, change, status):
    _, _, venues = workstation
    query, s = sample(tmp_path, venues)
    approve(tmp_path, s)
    change(query[provider][0], query["at_ms"])
    [item] = scan(tmp_path, **query)["candidates"]
    assert item["quotes"][provider] == {"status": status}
    assert not item["equivalent"] and "unverified_frame" in item["blocked"]


def test_reference_time_has_the_two_leg_studys_upper_bound(tmp_path, workstation):
    app, headers, venues = workstation
    query, _ = sample(tmp_path, venues)
    latest = scan(tmp_path, **{**query, "at_ms": 253402300799999})["candidates"][0]
    assert latest["quotes"]["kalshi"]["status"] == "ineligible"
    later = {**query, "at_ms": 253402300800000}
    with pytest.raises(ValueError):
        scan(tmp_path, **later)
    status, _, body = call(app, PATH, headers, "POST", json.dumps(later).encode())
    assert status == 400 and body["error"] == {
        "code": "invalid_candidates",
        "message": "Check both sets of contracts and exclusions.",
    }


@pytest.mark.parametrize("space", ["\u00a0", "\u202f"], ids=["no_break", "narrow_no_break"])
def test_a_no_break_space_in_a_title_reads_as_a_space(tmp_path, workstation, space):
    app, headers, venues = workstation
    query, _ = sample(tmp_path, venues)
    query["kalshi"][0]["title"] = f"Will BTC exceed $90,000{space}by Friday?"
    query["polymarket"][0]["title"] = f"Will{space}BTC exceed $90,000 by{space}Friday?"
    [item] = scan(tmp_path, **query)["candidates"]
    assert item["shared_words"] == ["btc", "friday"]
    assert call(app, PATH, headers, "POST", json.dumps(query).encode())[2]["candidates"] == [item]
    # Control and format characters, such as a right-to-left override, still refuse the scan.
    query["polymarket"][0]["title"] += "\u202e"
    with pytest.raises(ValueError):
        scan(tmp_path, **query)


@pytest.mark.parametrize(
    "negation",
    ["won't", "won\u2019t", "can't", "don\u2019t", "doesn't", "isn\u2019t", "didn\u02bct"],
    ids=["wont", "wont_curly", "cant", "dont_curly", "doesnt", "isnt_curly", "didnt_modifier"],
)
def test_a_word_ending_in_nt_counts_as_a_negation_not_as_extra_words(tmp_path, workstation, negation):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    query["kalshi"][0]["title"] = "Will the Fed cut in 2026?"
    query["polymarket"][0]["title"] = f"The Fed {negation} cut interest rates in 2026?"
    # Like "not", the negation does not count, so the question and its opposite still pair up for review.
    [item] = scan(tmp_path, **query)["candidates"]
    assert item["shared_words"] == ["cut", "fed"]
    assert item["orientation"] == "unknown" and not item["equivalent"]
    assert item["declared_orientation"] == {"kalshi": "yes", "polymarket": "yes"}


def test_an_overlong_title_is_refused_before_its_characters_are_read(tmp_path, workstation, monkeypatch):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    query["kalshi"][0]["title"] = "Will BTC exceed $90,000 by Friday?" + "\u00a0" * 100_000
    seen = []
    real = cross_venue.unicodedata
    monkeypatch.setattr(
        cross_venue, "unicodedata", SimpleNamespace(category=lambda c: seen.append(c) or real.category(c))
    )
    with pytest.raises(ValueError):
        scan(tmp_path, **query)
    # The 512-character limit holds before any space is rewritten, so a long title costs nothing.
    assert len(seen) <= 512


# The negation rule as it read when a search could start inside a word.
_UNANCHORED_NEGATION = re.compile(r"[^\W\d_]+n['\u2019\u02bc]t(?![^\W\d_])")


def _titles():
    fixed = [
        "won't", "isn\u2019t", "didn\u02bct", "can't stop", "The Fed won't cut", "don'tn't", "a'bn't", "n't",
        "xn't", "abcn'tdef", "doesn't-stop", "won't2", "won't_", "_won't", "2won't", "\ufb03n't", "\ufb03" * 512,
        "it's", "nt", "n'", "rock'n'roll isn't", "o'neill won't", "\u00f1n't", "\u00c9MN'T", "isn''t", "isn't't",
    ]  # fmt: skip
    rng = random.Random(1307)
    alphabet = ["a", "n", "t", "N", "T", "'", "\u2019", "\u02bc", " ", "_", "1", "-", "\u00e9", "\ufb03"]
    return fixed + ["".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 40))) for _ in range(2000)]


def test_looking_for_negations_only_at_word_starts_finds_the_same_words(monkeypatch):
    titles = _titles()
    tokens = [cross_venue._tokens(t) for t in titles]
    spans = [[m.span() for m in cross_venue._NEGATION.finditer(t.casefold())] for t in titles]
    assert any(spans) and not all(spans)
    monkeypatch.setattr(cross_venue, "_NEGATION", _UNANCHORED_NEGATION)
    assert [cross_venue._tokens(t) for t in titles] == tokens
    assert [[m.span() for m in _UNANCHORED_NEGATION.finditer(t.casefold())] for t in titles] == spans


def test_a_negation_is_looked_for_only_from_the_start_of_a_word():
    # A search that may start inside a word reads the rest of that word again from each of its letters, so a long
    # title costs the square of its length. Started only where a word starts, each word is read once.
    word = "\ufb03".casefold() * 512 + "n't"
    assert cross_venue._NEGATION.match(word, 0)
    assert all(cross_venue._NEGATION.match(word, start) is None for start in range(1, len(word)))


def test_a_non_finite_term_refuses_the_scan_even_when_no_pair_is_nominated(tmp_path, workstation):
    app, headers, venues = workstation
    query, _ = sample(tmp_path, venues)
    query["polymarket"][0]["title"] = "What will the unemployment rate be?"
    assert scan(tmp_path, **query)["candidates"] == []
    query["polymarket"][0]["terms"]["cutoff_ms"] = float("nan")
    with pytest.raises(ValueError):
        scan(tmp_path, **query)
    assert call(app, PATH, headers, "POST", json.dumps(query).encode())[0] == 400


def contract(row, market_id, title):
    row = copy.deepcopy(row)
    row["terms"]["market_id"], row["title"] = market_id, title
    return row


def test_candidates_do_not_depend_on_input_order(tmp_path, workstation):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    title = "Will BTC exceed $90,000 by Friday?"
    kalshi = [query["kalshi"][0], contract(query["kalshi"][0], "KXBTC-2", "Will BTC exceed $90k by Friday?")]
    polymarket = [query["polymarket"][0], contract(query["polymarket"][0], "124", title)]
    forward = scan(tmp_path, **{**query, "kalshi": kalshi, "polymarket": polymarket})
    backward = scan(tmp_path, **{**query, "kalshi": kalshi[::-1], "polymarket": polymarket[::-1]})
    assert forward == backward and forward["pairs_considered"] == 4
    # Equal shared words fall back to the two market IDs.
    pairs = sorted((k, p) for k in (events.KALSHI_ID, "KXBTC-2") for p in ("123", "124"))
    assert [(c["kalshi"], c["polymarket"]) for c in forward["candidates"]] == pairs


def test_each_capture_is_checked_once_whatever_the_number_of_pairs(tmp_path, workstation, monkeypatch):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    title = query["kalshi"][0]["title"]
    kalshi = [contract(query["kalshi"][0], f"KXBTC-{n}", title) for n in range(16)]
    polymarket = [contract(query["polymarket"][0], str(200 + n), title) for n in range(16)]
    seen = []
    check = cross_venue.recorded_leg
    monkeypatch.setattr(cross_venue, "recorded_leg", lambda *args: seen.append(args[0]) or check(*args))
    result = scan(tmp_path, **{**query, "kalshi": kalshi, "polymarket": polymarket})
    assert result["pairs_considered"] == 256 and len(result["candidates"]) == 256
    assert sorted(seen) == ["kalshi"] * 16 + ["polymarket"] * 16


@pytest.mark.parametrize(
    ("name", "forged"),
    [
        ("Host", "krellbot.example"),
        ("Origin", "https://krellbot.example"),
        ("Cookie", "krellbot_session=forged"),
        ("X-Krellbot-CSRF", "forged"),
    ],
)
def test_candidate_route_refuses_a_foreign_or_forged_request(tmp_path, workstation, name, forged):
    app, headers, venues = workstation
    query, _ = sample(tmp_path, venues)
    before = tree(tmp_path)
    changed = [(key, forged if key == name else value) for key, value in headers]
    assert changed != headers
    assert call(app, PATH, changed, "POST", json.dumps(query).encode())[0] == 403
    assert call(app, PATH, headers, "POST", json.dumps({**query, "account": "paper"}).encode())[0] == 400
    assert tree(tmp_path) == before
