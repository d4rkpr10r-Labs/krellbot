"""A workstation approval is bound to what both captures are, not only to the declared terms."""

import copy
import json

import pytest

from krellbot.application import cross_venue
from krellbot.application.cross_venue import native_review, scan
from krellbot.application.paired_simulation import simulate
from krellbot.application.rule_mapping import RuleReview
from krellbot.predictions.replay import _digest
from krellbot.run.lock import TickLock
from tests import test_prediction_market_workflow as events
from tests.test_cross_venue_candidates import contract, sample
from tests.test_markets_read_api import call
from tests.test_paired_simulation import approve
from tests.test_prediction_replay_refusals import tree

workstation = events.workstation
NATIVE = "native-pair/v2"
HEADER = "X-Krellbot-Pair-Review"
ROUTES = ("candidates", "rule-review", "paired-simulation")
LIMITS = {"candidates": 2 * 1024 * 1024, "rule-review": 256 * 1024, "paired-simulation": 256 * 1024}
CONDITION = "0x" + "ea" * 32


class Station:
    """One home, its loopback session and the synthetic pair, sent to either set of research routes."""

    def __init__(self, home, app, headers, venues):
        self.home, self.app, self.headers = home, app, headers
        self.batch, self.study = sample(home, venues)
        # The shortlist rows share these contracts and captures, so one change reaches every route.
        self.contracts, self.observations = self.study["contracts"], self.study["observations"]
        # Each route's fixed refusal, as the declaration route gives it for an unknown field.
        self.refusal = {route: self.send(route, {"unknown": 1}, native=False) for route in ROUTES}
        assert {status for status, _ in self.refusal.values()} == {400}

    def send(self, route, body, *, native=True, header=None, headers=None):
        extra = [(HEADER, NATIVE)] if native and header is None else list(header or [])
        path = "/api/v1/research/" + ("native-v2/" if native else "") + route
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        status, _, answer = call(self.app, path, (self.headers if headers is None else headers) + extra, "POST", raw)
        return status, answer

    def post(self, route, body, **options):
        status, answer = self.send(route, body, **options)
        assert status == 200, answer
        return answer

    def refused(self, route, body, **options):
        answer = self.send(route, body, **options)
        assert answer == self.refusal[route], answer

    def review(self, **extra):
        return {"contracts": self.contracts, "observations": self.observations, "at_ms": self.study["at_ms"], **extra}

    def row(self):
        [row] = self.post("candidates", self.batch)["candidates"]
        return row

    def approve(self):
        digest = self.post("rule-review", self.review())["sha256"]
        decided = self.post("rule-review", self.review(sha256=digest, decision="approve"))
        assert decided["equivalent"] and decided["decision"] == "approve"
        return digest


@pytest.fixture
def station(tmp_path, workstation):
    app, headers, venues = workstation
    return Station(tmp_path, app, headers, venues)


def polymarket_instruments(station):
    raw = station.observations["polymarket"]
    return raw["instrument"], raw["book"]["instrument"]


def test_a_native_review_shows_both_captured_identities_in_its_own_digest_domain(station):
    row = station.row()
    assert row["review"] == "unreviewed" and not row["equivalent"] and row["blocked"] == []
    kalshi, polymarket = (station.observations[p]["market"] for p in ("kalshi", "polymarket"))
    assert row["native"] == {
        "kalshi": {
            "event_ticker": kalshi["event_ticker"],
            "series_ticker": kalshi["series_ticker"],
            "yes_label": kalshi["yes_label"],
            "currency": "USD",
            "instrument": None,
        },
        "polymarket": {
            "event_ticker": polymarket["event_ticker"],
            "series_ticker": polymarket["series_ticker"],
            "yes_label": polymarket["yes_label"],
            "currency": "pUSD",
            "instrument": station.observations["polymarket"]["instrument"],
        },
    }
    review = station.post("rule-review", station.review())
    assert review["format"] == NATIVE and review["native"] == row["native"]
    assert (
        review["sha256"] == row["review_sha256"]
        and review["terms"] == RuleReview(station.home).inspect(station.contracts)["terms"]
    )
    declared = station.post("rule-review", {"contracts": station.contracts}, native=False)
    assert declared["format"] == "pair-review/v1" and declared["sha256"] != review["sha256"]
    # The declaration routes answer as before, with no native field.
    [plain] = station.post("candidates", station.batch, native=False)["candidates"]
    assert plain == {k: v for k, v in row.items() if k not in ("native", "review_sha256")} | {
        "review_sha256": declared["sha256"]
    }


def test_a_declaration_approval_never_authorizes_a_native_study(station):
    approve(station.home, station.study)
    assert station.post("paired-simulation", station.study, native=False)["format"] == "paired-research/v1"
    declared = RuleReview(station.home).inspect(station.contracts)["sha256"]
    row = station.row()
    assert row["review"] == "unreviewed" and not row["equivalent"] and row["review_sha256"] != declared
    for digest in (declared, row["review_sha256"]):
        station.refused("paired-simulation", {**station.study, "sha256": digest})
    station.refused("rule-review", station.review(sha256=declared, decision="approve"))
    with pytest.raises(ValueError):
        simulate(station.home, **station.study, native=True, sha256=declared)


def test_a_native_approval_never_authorizes_a_declaration_study(station):
    digest = station.approve()
    assert station.post("paired-simulation", {**station.study, "sha256": digest})["review_sha256"] == digest
    station.refused("paired-simulation", station.study, native=False)
    [plain] = station.post("candidates", station.batch, native=False)["candidates"]
    assert plain["review"] == "unreviewed" and not plain["equivalent"]
    # A native study always needs the text digest, and a declaration study never takes one, even once approved.
    for value in (None, 1, [digest], {"sha256": digest}):
        station.refused("paired-simulation", {**station.study, "sha256": value})
    approve(station.home, station.study)
    assert simulate(station.home, **station.study)["format"] == "paired-research/v1"
    declared = RuleReview(station.home).inspect(station.contracts)["sha256"]
    for value in (digest, declared):
        with pytest.raises(ValueError):
            simulate(station.home, **station.study, sha256=value)
        station.refused("paired-simulation", {**station.study, "sha256": value}, native=False)


@pytest.mark.parametrize(
    "header",
    [
        [],
        [(HEADER, "native-pair/v1")],
        [(HEADER, "native-pair/v3")],
        [(HEADER, NATIVE.upper())],
        [(HEADER, NATIVE + " ")],
        [(HEADER, NATIVE + ", " + NATIVE)],
        [(HEADER, NATIVE), (HEADER, NATIVE)],
        [(HEADER, NATIVE), (HEADER, "native-pair/v1")],
    ],
    ids=["missing", "v1", "v3", "upper", "padded", "joined", "repeated", "mixed"],
)
@pytest.mark.parametrize("route", ROUTES)
def test_a_native_route_needs_exactly_one_review_header(station, route, header):
    digest = station.approve()
    before = tree(station.home)
    body = {
        "candidates": station.batch,
        "rule-review": station.review(sha256=digest, decision="reject"),
        "paired-simulation": {**station.study, "sha256": digest},
    }[route]
    station.refused(route, body, header=header)
    assert tree(station.home) == before
    assert station.row()["review"] == "approve"


@pytest.mark.parametrize("value", [NATIVE, "declarations_only", ""])
@pytest.mark.parametrize("route", ROUTES)
def test_a_declaration_route_refuses_the_review_header(station, route, value):
    approve(station.home, station.study)
    before = tree(station.home)
    body = {"candidates": station.batch, "rule-review": {"contracts": station.contracts}}.get(route, station.study)
    station.refused(route, body, native=False, header=[(HEADER, value)])
    assert tree(station.home) == before


@pytest.mark.parametrize(
    ("name", "forged"),
    [
        ("Host", "krellbot.example"),
        ("Origin", "https://krellbot.example"),
        ("Cookie", "krellbot_session=forged"),
        ("X-Krellbot-CSRF", "forged"),
    ],
)
@pytest.mark.parametrize("route", ROUTES)
def test_a_native_route_runs_the_loopback_checks_before_reading_the_body(station, route, name, forged):
    before = tree(station.home)
    changed = [(key, forged if key == name else value) for key, value in station.headers]
    assert changed != station.headers
    # Oversized and malformed bodies alike: the gate answers first.
    for body in (b"{", b" " * (LIMITS[route] + 1)):
        assert station.send(route, body, headers=changed)[0] == 403
    assert station.send(route, {}, headers=station.headers[:-1])[0] == 403
    assert tree(station.home) == before


@pytest.mark.parametrize("route", ROUTES)
def test_a_native_route_checks_the_body_size_and_repeated_fields_as_the_declaration_route_does(station, route):
    before = tree(station.home)
    for native in (True, False):
        big = station.send(route, b" " * (LIMITS[route] + 1), native=native)
        # The size check runs before the review header is read.
        missing = station.send(route, b" " * (LIMITS[route] + 1), native=native, header=[] if native else None)
        assert big == missing and big[0] == 413 and big[1]["error"]["code"] == "payload_too_large"
        repeated = station.send(route, b'{"at_ms": 1, "at_ms": 2}', native=native)
        assert repeated[0] == 400 and repeated[1]["error"]["code"] == "invalid_request"
    # A native review carries both captures, so it accepts the study's size and no more.
    station.refused(route, b" " * (LIMITS[route] - 2) + b"{}")
    assert tree(station.home) == before


def series(raw):
    raw["market"]["series_ticker"] = "KXOTHER"


def move_polymarket_market(station):
    # A consistent move to another market: the declaration, the capture and both token copies change together.
    station.contracts["polymarket"]["market_id"] = "124"
    raw = station.observations["polymarket"]
    raw["market"]["id"]["market_ticker"] = "124"
    for instrument in polymarket_instruments(station):
        instrument["market_id"] = "124"


def swap_outcomes(station):
    for instrument in polymarket_instruments(station):
        instrument["yes_asset_id"], instrument["no_asset_id"] = instrument["no_asset_id"], instrument["yes_asset_id"]


def new_condition(station):
    for instrument in polymarket_instruments(station):
        instrument["condition_id"] = CONDITION


CHANGES = {
    "condition": new_condition,
    "outcome_order": swap_outcomes,
    "kalshi_yes_label": lambda s: s.observations["kalshi"]["market"].update(yes_label="Synthetic BTC above 95,000"),
    "polymarket_yes_label": lambda s: s.observations["polymarket"]["market"].update(yes_label="No"),
    "kalshi_event": lambda s: s.observations["kalshi"]["market"].update(event_ticker="KXOTHER-26DEC"),
    "polymarket_event": lambda s: s.observations["polymarket"]["market"].update(event_ticker="45"),
    "series": lambda s: series(s.observations["kalshi"]),
    "market": move_polymarket_market,
}


@pytest.mark.parametrize("change", sorted(CHANGES))
def test_each_identity_change_needs_fresh_consent_even_when_every_copy_changes_together(station, change):
    digest = station.approve()
    CHANGES[change](station)
    row = station.row()
    assert row["review"] == "unreviewed" and not row["equivalent"] and row["review_sha256"] != digest
    # Every copy agrees, so the changed pair is current and can be reviewed afresh.
    assert row["blocked"] == [] and row["quotes"]["polymarket"]["status"] == "current"
    station.refused("paired-simulation", {**station.study, "sha256": digest})
    station.refused("rule-review", station.review(sha256=digest, decision="approve"))
    fresh = station.approve()
    assert fresh == row["review_sha256"]
    assert station.post("paired-simulation", {**station.study, "sha256": fresh})["review_sha256"] == fresh
    # Both identities are approved now, and a study still has to name the one its captures reproduce.
    station.refused("paired-simulation", {**station.study, "sha256": digest})


# Declarations that no capture checks. The same new text on both venues leaves nothing blocked.
DECLARED_ONLY = {"void": "Never void, whatever happens.", "settlement": "Settles to the opposite outcome."}


@pytest.mark.parametrize("term", sorted(DECLARED_ONLY))
def test_the_native_digest_binds_declared_terms_that_no_capture_checks(station, term):
    digest = station.approve()
    identities = station.row()["native"]
    for terms in station.contracts.values():
        terms[term] = DECLARED_ONLY[term]
    row = station.row()
    # Both captures are what they were and still pass, so only the declarations moved the digest.
    assert row["native"] == identities and row["blocked"] == []
    assert row["review"] == "unreviewed" and not row["equivalent"] and row["review_sha256"] != digest
    station.refused("paired-simulation", {**station.study, "sha256": digest})
    station.refused("rule-review", station.review(sha256=digest, decision="approve"))
    fresh = station.approve()
    assert fresh == row["review_sha256"]
    assert station.post("paired-simulation", {**station.study, "sha256": fresh})["review_sha256"] == fresh


@pytest.mark.parametrize("currency", ["USD", "USDC", None, ["pUSD"], "p" * 1025])
def test_a_changed_settlement_cash_needs_fresh_consent_and_cannot_be_approved(station, currency):
    digest = station.approve()
    station.observations["polymarket"]["market"]["payoff"]["currency"] = currency
    row = station.row()
    assert row["review_sha256"] != digest and row["review"] == "unreviewed"
    assert row["blocked"] == ["unverified_frame"]
    # Cash that is not a short text names nothing, so the capture has no identity.
    named = isinstance(currency, str) and len(currency) <= 1024
    assert (row["native"]["polymarket"] or {}).get("currency") == (currency if named else None)
    station.refused("paired-simulation", {**station.study, "sha256": digest})
    station.refused("rule-review", station.review(sha256=row["review_sha256"], decision="approve"))


@pytest.mark.parametrize(
    "copy_changed",
    ["book_condition", "book_outcome_order", "capture_condition", "book_without_tokens"],
)
def test_two_copies_of_the_outcome_tokens_that_disagree_leave_the_capture_without_an_identity(station, copy_changed):
    digest = station.approve()
    capture, book = polymarket_instruments(station)
    if copy_changed == "book_condition":
        book["condition_id"] = CONDITION
    elif copy_changed == "book_outcome_order":
        book["yes_asset_id"], book["no_asset_id"] = book["no_asset_id"], book["yes_asset_id"]
    elif copy_changed == "capture_condition":
        capture["condition_id"] = CONDITION
    else:
        del station.observations["polymarket"]["book"]["instrument"]
    row = station.row()
    assert row["native"]["polymarket"] is None and row["native"]["kalshi"] is not None
    assert row["blocked"] == ["unverified_frame"] and row["review_sha256"] != digest and not row["equivalent"]
    review = station.post("rule-review", station.review())
    assert (review["sha256"], review["blocked"], review["native"]) == (
        row["review_sha256"],
        row["blocked"],
        row["native"],
    )
    station.refused("rule-review", station.review(sha256=row["review_sha256"], decision="approve"))
    station.refused("paired-simulation", {**station.study, "sha256": digest})


@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
@pytest.mark.parametrize("label", ["unknown", "N/A", "?", " ", "Yes\x00", "x" * 1025])
def test_a_yes_label_that_names_no_outcome_blocks_approval(station, label, venue):
    station.observations[venue]["market"]["yes_label"] = label
    row = station.row()
    if len(label) > 1024:
        # Longer than any review term, so the capture is not named at all.
        assert row["native"][venue] is None and row["blocked"] == ["unverified_frame"]
    else:
        assert row["native"][venue]["yes_label"] == label and row["blocked"] == ["yes_label"]
    station.refused("rule-review", station.review(sha256=row["review_sha256"], decision="approve"))
    rejected = station.post("rule-review", station.review(sha256=row["review_sha256"], decision="reject"))
    assert rejected["decision"] == "reject"
    assert station.post("candidates", station.batch)["candidates"] == []


def second_contract(station, venue):
    """A clean copy of one venue's contract under another market ID, so it pairs without the first capture."""
    row = copy.deepcopy(station.batch[venue][0])
    key = "KXTEST-26DEC-T43" if venue == "kalshi" else "124"
    row["terms"]["market_id"] = row["frame"]["market"]["id"]["market_ticker"] = key
    if venue == "polymarket":
        for instrument in (row["frame"]["instrument"], row["frame"]["book"]["instrument"]):
            instrument["market_id"] = key
    station.batch[venue].append(row)
    return key


def unencodable(raw, field):
    """A lone surrogate: valid JSON, but text that no UTF-8 answer can carry."""
    holder = raw["market"] if field == "yes_label" else raw["market"]["payoff"]
    holder[field] += "\ud800"


@pytest.mark.parametrize("field", ["yes_label", "currency"])
@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
def test_a_capture_text_that_utf8_cannot_carry_names_nothing_and_the_rest_of_the_batch_still_answers(
    station, venue, field
):
    key = second_contract(station, venue)
    unencodable(station.observations[venue], field)
    damaged, clean = sorted(station.post("candidates", station.batch)["candidates"], key=lambda r: r[venue] == key)
    other = "polymarket" if venue == "kalshi" else "kalshi"
    assert damaged["native"][venue] is None and damaged["native"][other] is not None
    assert damaged["blocked"] == ["unverified_frame"] and not damaged["equivalent"]
    # The pair that never reads the damaged capture answers as before.
    assert clean[venue] == key and clean["blocked"] == [] and clean["native"][venue] is not None
    review = station.post("rule-review", station.review())
    assert (review["sha256"], review["blocked"], review["native"]) == (
        damaged["review_sha256"],
        damaged["blocked"],
        damaged["native"],
    )
    station.refused("rule-review", station.review(sha256=review["sha256"], decision="approve"))
    rejected = station.post("rule-review", station.review(sha256=review["sha256"], decision="reject"))
    assert rejected["decision"] == "reject" and rejected["sha256"] == review["sha256"]
    assert station.post("candidates", station.batch)["candidates"] == [clean]


@pytest.mark.parametrize("decision", [None, "approve", "reject"])
def test_a_declared_term_that_utf8_cannot_carry_is_refused_before_a_decision_is_saved(station, decision):
    for terms in station.contracts.values():
        terms["void"] += "\ud800"
    # The shortlist never repeats the declared terms, so it still answers, and the term blocks approval.
    row = station.row()
    assert row["blocked"] == ["void"] and row["review"] == "unreviewed"
    before = tree(station.home)
    extra = {} if decision is None else {"sha256": row["review_sha256"], "decision": decision}
    station.refused("rule-review", station.review(**extra))
    assert tree(station.home) == before and station.row()["review"] == "unreviewed"


def test_new_prices_sizes_and_fees_reuse_the_approval_and_are_checked_at_use(station):
    digest = station.approve()
    first = station.post("paired-simulation", {**station.study, "sha256": digest})
    book = station.observations["polymarket"]["book"]
    book["no_asks"] = [{"price": "0.45", "quantity": "2"}]
    station.observations["polymarket"]["fees"] = {"rate": "0.04"}
    row = station.row()
    assert row["review_sha256"] == digest and row["review"] == "approve" and row["equivalent"]
    assert row["quotes"]["polymarket"]["no"]["ask"] == "0.45"
    report = station.post("paired-simulation", {**station.study, "sha256": digest})
    assert report["review_sha256"] == digest and report["input_sha256"] != first["input_sha256"]
    assert report["matched"] == "2" and report["unmatched"] == {"kalshi": "3", "polymarket": "0"}
    assert report["legs"]["polymarket"]["fee_schedule"] == {"rate": "0.04"}
    # A capture that has gone stale is refused at use. The approval itself stays.
    late = {**station.study, "sha256": digest, "at_ms": station.study["at_ms"] + 61_000}
    stale = station.post("paired-simulation", late)
    assert {leg["status"] for leg in stale["legs"].values()} == {"stale"} and stale["basis"] == "unmatched"
    station.batch["at_ms"] = late["at_ms"]
    row = station.row()
    assert row["review"] == "approve" and row["blocked"] == ["unverified_frame"] and not row["equivalent"]


def test_a_capture_that_fails_a_check_cannot_be_approved_but_can_be_rejected(station):
    station.batch["at_ms"] = station.study["at_ms"] = station.study["at_ms"] + 61_000
    row = station.row()
    assert row["blocked"] == ["unverified_frame"] and row["native"]["kalshi"] is not None
    station.refused("rule-review", station.review(sha256=row["review_sha256"], decision="approve"))
    assert station.post("rule-review", station.review(sha256=row["review_sha256"], decision="reject"))["decision"] == (
        "reject"
    )
    assert station.post("candidates", station.batch)["candidates"] == []


def test_rejection_revokes_exactly_that_identity(station):
    approve(station.home, station.study)
    digest = station.approve()
    rejected = station.post("rule-review", station.review(sha256=digest, decision="reject"))
    assert rejected["decision"] == "reject" and not rejected["equivalent"]
    assert station.post("candidates", station.batch)["candidates"] == []
    station.refused("paired-simulation", {**station.study, "sha256": digest})
    # The declaration approval of the same terms is a different identity and stays.
    assert station.post("paired-simulation", station.study, native=False)["format"] == "paired-research/v1"
    # So is another capture of the same terms.
    station.observations["kalshi"]["market"]["yes_label"] = "Synthetic BTC above 95,000"
    row = station.row()
    assert row["review"] == "unreviewed" and row["review_sha256"] != digest


def test_the_native_study_binds_its_scope_inside_the_hashed_result(station):
    approve(station.home, station.study)
    digest = station.approve()
    plain = station.post("paired-simulation", station.study, native=False)
    native = station.post("paired-simulation", {**station.study, "sha256": digest})
    assert native["format"] == "paired-research/v2" and native["review_scope"] == NATIVE
    data = {k: v for k, v in native.items() if k != "result_sha256"}
    assert native["result_sha256"] == _digest(data)
    assert _digest({**data, "review_scope": "declarations_only"}) != native["result_sha256"]
    assert "review_scope" not in plain and plain["format"] == "paired-research/v1"
    assert plain["result_sha256"] == _digest({k: v for k, v in plain.items() if k != "result_sha256"})
    same = {"format", "review_sha256", "review_scope", "result_sha256"}
    assert {k: v for k, v in native.items() if k not in same} == {k: v for k, v in plain.items() if k not in same}


def test_a_shortlist_row_and_the_review_route_agree_on_the_digest_and_blocked_fields(station):
    states = [
        lambda s: None,
        lambda s: s.observations["kalshi"]["market"].update(yes_label="unknown"),
        lambda s: s.observations["polymarket"]["book"].update(no_asks=[], yes_asks=[]),
        lambda s: s.observations["kalshi"].update(fees=None),
        lambda s: s.contracts["polymarket"].update(orientation="no"),
        lambda s: s.observations["polymarket"]["instrument"].update(condition_id=CONDITION),
        lambda s: s.observations["kalshi"].update(market=[]),
    ]
    for change in states:
        change(station)
        row = station.row()
        review = station.post("rule-review", station.review())
        assert (review["sha256"], review["blocked"], review["decision"]) == (
            row["review_sha256"],
            row["blocked"],
            row["review"],
        )
        assert review["native"] == row["native"]


def test_a_busy_or_damaged_review_store_answers_as_the_declaration_route_does(station):
    digest = station.approve()
    declared = RuleReview(station.home).inspect(station.contracts)["sha256"]
    with TickLock(station.home, "contract-review") as locked:
        assert locked
        busy = station.send("rule-review", station.review(sha256=digest, decision="reject"))
        plain = station.send(
            "rule-review", {"contracts": station.contracts, "sha256": declared, "decision": "reject"}, native=False
        )
    assert busy == plain == station.refusal["rule-review"]
    assert station.row()["review"] == "approve"
    record = station.home / "markets" / "rule-reviews" / (digest + ".json")
    record.write_bytes(record.read_bytes()[:-2] + b"}")
    row = station.row()
    assert row["review"] == "unverifiable" and not row["equivalent"]
    assert station.post("rule-review", station.review())["decision"] == "unverifiable"
    station.refused("paired-simulation", {**station.study, "sha256": digest})


HOSTILE = {
    "candidates": [
        lambda s: {**s.batch, "at_ms": True},
        lambda s: {**s.batch, "at_ms": 253402300800000},
        lambda s: {**s.batch, "kalshi": {}},
        lambda s: {**s.batch, "native": True},
        lambda s: {k: v for k, v in s.batch.items() if k != "exclude"},
    ],
    "rule-review": [
        lambda s: {"contracts": s.contracts},
        lambda s: s.review(observations=[]),
        lambda s: s.review(observations={"kalshi": s.observations["kalshi"]}),
        lambda s: s.review(observations={**s.observations, "coinbase": None}),
        lambda s: s.review(at_ms=-1),
        lambda s: s.review(at_ms=1.5),
        lambda s: s.review(at_ms="1796256012000"),
        lambda s: s.review(at_ms=253402300800000),
        lambda s: s.review(contracts=[]),
        lambda s: s.review(contracts={"kalshi": s.contracts["kalshi"]}),
        lambda s: s.review(sha256="0" * 64, decision="approve"),
        lambda s: s.review(sha256=None, decision="approve"),
        lambda s: s.review(decision="approve"),
        lambda s: s.review(sha256="0" * 64, decision="approve", extra=1),
        lambda s: s.review(native=True),
    ],
    "paired-simulation": [
        lambda s: {**s.study, "sha256": "0" * 64},
        lambda s: {**s.study, "sha256": "0" * 64, "observations": {"kalshi": None, "polymarket": None}},
        lambda s: {**s.study, "sha256": "0" * 64, "observations": []},
        lambda s: {**s.study, "sha256": "0" * 64, "native": True},
        lambda s: {**s.study, "sha256": "0" * 64, "contracts": None},
    ],
}


@pytest.mark.parametrize(
    ("route", "index"), [(route, i) for route, cases in HOSTILE.items() for i in range(len(cases))]
)
def test_a_malformed_native_request_gets_the_routes_fixed_refusal(station, route, index):
    station.approve()
    before = tree(station.home)
    station.refused(route, HOSTILE[route][index](station))
    assert tree(station.home) == before


@pytest.mark.parametrize(
    "frame",
    [
        None,
        [],
        "frame",
        1,
        {"quote": "0.5", "observed_ms": 1796256012000},
        {"captured_at_ms": 1},
        "nan",
        "deep",
        "huge_label",
    ],
)
def test_a_hostile_capture_gets_an_answer_without_an_identity_and_never_a_study(station, frame):
    digest = station.approve()
    before = tree(station.home)
    if frame == "nan":
        raw = json.dumps(station.observations["polymarket"]).replace('"pUSD"', "NaN")
        frame = json.loads(raw)
    elif frame == "deep":
        frame = copy.deepcopy(station.observations["polymarket"])
        deep = []
        for _ in range(400):
            deep = [deep]
        frame["market"]["payoff"]["currency"] = deep
    elif frame == "huge_label":
        frame = copy.deepcopy(station.observations["polymarket"])
        frame["market"]["yes_label"] = "y" * 40000
    station.observations["polymarket"] = frame
    for route in ("candidates", "rule-review", "paired-simulation"):
        body = {
            "candidates": {**station.batch, "polymarket": [{**station.batch["polymarket"][0], "frame": frame}]},
            "rule-review": station.review(),
            "paired-simulation": {**station.study, "sha256": digest},
        }[route]
        raw = json.dumps(body, allow_nan=True).encode()
        assert len(raw) <= LIMITS[route]
        status, answer = station.send(route, raw)
        if route == "paired-simulation":
            assert (status, answer) == station.refusal[route]
        else:
            assert status == 200, answer
            row = answer["candidates"][0] if route == "candidates" else answer
            assert row["native"]["polymarket"] is None and "unverified_frame" in row["blocked"]
            decision = row["review"] if route == "candidates" else row["decision"]
            assert row["native"]["kalshi"] is not None and decision == "unreviewed"
    assert tree(station.home) == before


def test_each_capture_is_read_once_in_a_native_shortlist(tmp_path, workstation, monkeypatch):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    title = query["kalshi"][0]["title"]
    kalshi = [contract(query["kalshi"][0], f"KXBTC-{n}", title) for n in range(16)]
    polymarket = [contract(query["polymarket"][0], str(200 + n), title) for n in range(16)]
    seen = []
    check = cross_venue.recorded_leg
    monkeypatch.setattr(cross_venue, "recorded_leg", lambda *args: seen.append(args[0]) or check(*args))
    result = scan(tmp_path, **{**query, "kalshi": kalshi, "polymarket": polymarket}, native=True)
    assert result["pairs_considered"] == 256 and len(result["candidates"]) == 256
    assert sorted(seen) == ["kalshi"] * 16 + ["polymarket"] * 16


def test_native_research_writes_only_the_review_record_and_its_lock(station):
    before = tree(station.home)
    station.row()
    station.post("rule-review", station.review())
    assert tree(station.home) == before
    digest = station.approve()
    after = tree(station.home)
    assert sorted(p.as_posix() for p in set(after) - set(before)) == sorted(
        ["markets/rule-reviews/" + digest + ".json", "run/contract-review.lock"]
    )
    assert all(after[p] == before[p] for p in before)
    station.post("paired-simulation", {**station.study, "sha256": digest})
    station.row()
    assert tree(station.home) == after


def test_the_library_review_matches_the_route(station):
    review = native_review(station.home, station.contracts, station.observations, station.study["at_ms"])
    assert review.inspect(station.contracts) == station.post("rule-review", station.review())


def test_identities_given_to_the_wrong_venues_block_approval(station):
    identities = station.row()["native"]
    swapped = {"kalshi": identities["polymarket"], "polymarket": identities["kalshi"]}
    review = RuleReview(station.home, native=swapped, current=True)
    assert review.inspect(station.contracts)["blocked"] == ["unverified_frame"]
    assert RuleReview(station.home, native=identities, current=True).inspect(station.contracts)["blocked"] == []
    for shape in ([], [identities], {"kalshi": identities["kalshi"]}):
        with pytest.raises(ValueError):
            RuleReview(station.home, native=shape, current=True).inspect(station.contracts)


def test_a_kalshi_identity_never_carries_an_instrument(station):
    identities = station.row()["native"]
    # The frame reader refuses an instrument in a Kalshi capture, so that capture has no identity at all.
    station.observations["kalshi"]["instrument"] = copy.deepcopy(station.observations["polymarket"]["instrument"])
    row = station.row()
    assert row["native"]["kalshi"] is None and row["blocked"] == ["unverified_frame"]
    # No capture can produce one, and the review still refuses the shape if it is given one.
    kalshi = {**identities["kalshi"], "instrument": identities["polymarket"]["instrument"]}
    review = RuleReview(station.home, native={**identities, "kalshi": kalshi}, current=True)
    assert review.inspect(station.contracts)["blocked"] == ["unverified_frame"]


def test_a_native_review_must_say_whether_both_captures_passed_their_checks(station):
    identities = station.row()["native"]
    # Left out, it never defaults to a review that can approve.
    for options in ({}, {"current": None}, {"current": 1}, {"current": "yes"}):
        with pytest.raises(TypeError):
            RuleReview(station.home, native=identities, **options)
    # A review of the declarations alone has no captures to check.
    for current in (True, False):
        with pytest.raises(TypeError):
            RuleReview(station.home, current=current)
    passed, failed = (
        RuleReview(station.home, native=identities, current=current).inspect(station.contracts)
        for current in (True, False)
    )
    assert passed["blocked"] == [] and failed["blocked"] == ["unverified_frame"]
    # A failed check blocks approval without moving the digest, so the pair can still be rejected.
    assert passed["sha256"] == failed["sha256"]


@pytest.mark.parametrize(
    "change",
    [
        {"observations": []},
        {"observations": {"kalshi": None}},
        {"contracts": None},
        {"contracts": {"kalshi": None}},
    ],
    ids=["observations_list", "one_capture", "no_contracts", "one_contract"],
)
def test_a_malformed_native_study_is_a_value_error_in_the_library(station, change):
    digest = station.approve()
    with pytest.raises(ValueError):
        simulate(station.home, **{**station.study, **change}, native=True, sha256=digest)
