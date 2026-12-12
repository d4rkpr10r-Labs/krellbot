"""Each venue's capability record discloses the taker fee Krellbot assumes there.

``application.venue_capabilities`` gives every record in the venue capability
matrix (``GET /api/v1/venues/capabilities``) one more group::

    "fee_assumption": {"taker_bps": 40, "note": "fee-token discount not applied"}

``taker_bps`` is read from ``application.paper._PAPER_TAKER_BPS`` when the
matrix is built: the taker rate the paper engine applies to every simulated
buy and sell on that venue (each fee rounded down to the pair's price step),
and the rate research assumes when a backtest sets none of its own. It
crosses the API as a JSON integer of whole basis points, never a float that
could round. ``note`` says what the figure leaves out. A venue the table does
not list reads ``{"taker_bps": null, "note": null}``: no figure and no
fallback, because the engine's fallbacks for an unlisted venue differ
(``docs/milestones/PARKING.md``).

The figure is only as true as the engine's copies of the fee table are
consistent, so the copies are read here, never edited:
``venues.paper._fee_bps_for`` and ``run._fee_bps_for_venue`` (both on risk
paths), ``application.paper._PAPER_TAKER_BPS``, and the default fee of
``ResearchService`` (with the portfolio backtest's, which follows it). They
must agree on every venue the table lists.

The route keeps M32.2's session gate unchanged; the fee reaches a session
and nothing else. Fake keyring and an isolated home. Nothing here reaches the
network, reads a key or arms anything.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from krellbot import run as kb_run
from krellbot import secrets as kb_secrets
from krellbot.api.app import KEYS_VENUES
from krellbot.application import paper as paper_app
from krellbot.application import research_portfolio, venue_capabilities
from krellbot.application.research import ResearchService
from krellbot.venues import paper as paper_venue
from tests.test_ns06_api import TEST_PORT, _build_app, _do_bootstrap, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/venues/capabilities"
NOTE = "fee-token discount not applied"
NOT_LISTED = {"taker_bps": None, "note": None}
EXAMPLE = "examplex"


def _build() -> dict:
    return venue_capabilities.build_venue_capability_matrix(keys_venues=KEYS_VENUES)


def _rows(matrix: dict) -> dict[str, dict]:
    return {row["venue"]: row for row in matrix["venues"]}


def _expected(venue: str) -> dict:
    """What the record must say, read from the paper engine's table as it is now."""
    table = paper_app._PAPER_TAKER_BPS
    return {"taker_bps": table[venue], "note": NOTE} if venue in table else NOT_LISTED


# ---- the record says what the paper engine's table says -------------------------


def test_every_venue_discloses_the_taker_fee_in_the_paper_engines_table() -> None:
    rows = _rows(_build())

    # No fee the table lists is left without a record to show it.
    assert set(paper_app._PAPER_TAKER_BPS) <= set(rows)
    for venue, row in rows.items():
        assert row["fee_assumption"] == _expected(venue), venue


def test_known_venues_read_as_the_figures_the_paper_engine_charges() -> None:
    rows = _rows(_build())

    assert rows["kraken"]["fee_assumption"] == {"taker_bps": 40, "note": NOTE}
    assert rows["coinbase"]["fee_assumption"] == {"taker_bps": 120, "note": NOTE}
    assert rows["mexc"]["fee_assumption"] == {"taker_bps": 5, "note": NOTE}
    # A listed zero is a figure with its note, never read as "no fee listed".
    assert rows["ourbit"]["fee_assumption"] == {"taker_bps": 0, "note": NOTE}


def test_a_venue_the_table_does_not_list_has_no_figure_and_no_note() -> None:
    rows = _rows(_build())
    unlisted = set(rows) - set(paper_app._PAPER_TAKER_BPS)

    for venue in unlisted:
        assert rows[venue]["fee_assumption"] == NOT_LISTED, venue


def test_the_fee_group_carries_the_rate_and_the_note_and_nothing_else() -> None:
    for row in _build()["venues"]:
        fee = row["fee_assumption"]
        assert set(fee) == {"taker_bps", "note"}, row["venue"]
        assert fee["note"] in (NOTE, None), row["venue"]
        assert (fee["taker_bps"] is None) == (fee["note"] is None), row["venue"]


# ---- the record follows the table when it changes --------------------------------

Patch = Callable[[pytest.MonkeyPatch], None]


def _table_with(**changes: int) -> Patch:
    return lambda mp: mp.setattr(paper_app, "_PAPER_TAKER_BPS", {**paper_app._PAPER_TAKER_BPS, **changes})


def _table_without(venue: str) -> Patch:
    return lambda mp: mp.setattr(
        paper_app, "_PAPER_TAKER_BPS", {v: bps for v, bps in paper_app._PAPER_TAKER_BPS.items() if v != venue}
    )


def _new_paper_venue_with_a_fee(mp: pytest.MonkeyPatch) -> None:
    mp.setattr(kb_secrets, "VENUES", kb_secrets.VENUES | {EXAMPLE})
    mp.setattr(paper_app, "_PAPER_TAKER_BPS", {**paper_app._PAPER_TAKER_BPS, EXAMPLE: 25})


FOLLOWS = [
    pytest.param(_table_with(kraken=41), "kraken", {"taker_bps": 41, "note": NOTE}, id="a-fee-changes"),
    pytest.param(_table_with(kraken=0), "kraken", {"taker_bps": 0, "note": NOTE}, id="a-fee-drops-to-zero"),
    pytest.param(_table_without("mexc"), "mexc", NOT_LISTED, id="a-venue-loses-its-fee"),
    pytest.param(_new_paper_venue_with_a_fee, EXAMPLE, {"taker_bps": 25, "note": NOTE}, id="a-venue-gains-a-fee"),
]


@pytest.mark.parametrize(("patch", "venue", "fee"), FOLLOWS)
def test_the_record_follows_the_fee_table_when_it_changes(
    monkeypatch: pytest.MonkeyPatch, patch: Patch, venue: str, fee: dict
) -> None:
    before = {row["venue"] for row in _build()["venues"]}
    patch(monkeypatch)
    rows = _rows(_build())

    assert rows[venue]["fee_assumption"] == fee
    for other, row in rows.items():
        assert row["fee_assumption"] == _expected(other), other
    # The fee table changes no row: the venues stay the ones the M32.2 registries name.
    assert set(rows) - {EXAMPLE} == before


# ---- the engine's copies of the fee table agree --------------------------------


def test_the_engines_fee_table_copies_agree_on_every_listed_venue(home: Path) -> None:
    research = ResearchService(home)
    rows = _rows(_build())

    assert paper_app._PAPER_TAKER_BPS, "the paper engine lists no fee at all"
    for venue in sorted(paper_app._PAPER_TAKER_BPS):
        copies = {
            "venues.paper._fee_bps_for": paper_venue._fee_bps_for(venue),
            "run._fee_bps_for_venue": kb_run._fee_bps_for_venue(venue),
            "application.paper._PAPER_TAKER_BPS": paper_app._PAPER_TAKER_BPS[venue],
            "ResearchService default fee": research._default_fee(venue),
            # The portfolio backtest's default, which follows ResearchService's.
            "research_portfolio default fee": research_portfolio._default_fee(venue),
        }
        assert len(set(copies.values())) == 1, (venue, copies)
        assert rows[venue]["fee_assumption"]["taker_bps"] == copies["venues.paper._fee_bps_for"], venue


# ---- the route -----------------------------------------------------------------

LOOPBACK_HOST = ("Host", f"127.0.0.1:{TEST_PORT}")
LOOPBACK_ORIGIN = ("Origin", f"http://127.0.0.1:{TEST_PORT}")


def _session(app) -> str:
    _do_bootstrap(app, token="boot-test-token")
    return next(iter(app.state.krellbot.sessions))


def _get(app, headers: list[tuple[str, str]]) -> tuple[int, bytes]:
    status, _headers, raw, _cookies = asgi_call(app, method="GET", path=ROUTE, headers=headers)
    return status, raw


def _refuse_float(text: str) -> float:
    raise AssertionError(f"the venue capability answer carries a float: {text}")


def test_the_fee_crosses_the_api_as_whole_basis_points_never_a_float(home: Path) -> None:
    app = _build_app(home)
    status, raw = _get(app, [LOOPBACK_HOST, ("Cookie", f"krellbot_session={_session(app)}")])

    assert status == 200, raw
    body = json.loads(raw, parse_float=_refuse_float)
    assert body == _build()
    for row in body["venues"]:
        bps = row["fee_assumption"]["taker_bps"]
        assert bps is None or (type(bps) is int and bps >= 0), (row["venue"], bps)
    assert _rows(body)["kraken"]["fee_assumption"] == {"taker_bps": 40, "note": NOTE}


# Requests M32.2's session gate refuses, given a live session's cookie value.
REFUSED: dict[str, Callable[[str], list[tuple[str, str]]]] = {
    "no session cookie": lambda s: [LOOPBACK_HOST, LOOPBACK_ORIGIN],
    "an invented session": lambda s: [LOOPBACK_HOST, LOOPBACK_ORIGIN, ("Cookie", "krellbot_session=CANARY")],
    "a foreign Origin": lambda s: [
        LOOPBACK_HOST,
        ("Origin", "http://evil.example"),
        ("Cookie", f"krellbot_session={s}"),
    ],
    "a foreign Host": lambda s: [("Host", "evil.example"), ("Cookie", f"krellbot_session={s}")],
}


@pytest.mark.parametrize("case", REFUSED)
def test_the_fee_reaches_a_session_and_nothing_else(home: Path, case: str) -> None:
    app = _build_app(home)
    session = _session(app)

    status, raw = _get(app, REFUSED[case](session))

    assert status == 403, raw
    assert set(json.loads(raw)) == {"detail"}
    assert b"taker_bps" not in raw and NOTE.encode("utf-8") not in raw
