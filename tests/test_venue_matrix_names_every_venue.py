"""The venue capability matrix names every venue it lists, from one registry.

``application.venue_display_names.VENUE_DISPLAY_NAMES`` is the engine's one
registry of how each venue writes its own name ("OKX", "Crypto.com",
"Binance.US"). The matrix serves it as each record's ``display_name``, and
the workstation's screens read venue names from the matrix.

- Every row of the matrix has a plain, non-empty name, and the registry names
  exactly the venues the matrix lists, no more.
- A venue that any registry the matrix reads gains without a name is served
  with ``display_name`` null, never a made-up name, and fails the checks here.
- The matrix follows the registry when a name changes.
- ``GET /api/v1/venues/capabilities`` serves the names to a session.
- The workstation's build copy of the names
  (``frontend/src/components/format/marketName.ts``), which its screens use
  until they have read the matrix, holds exactly the engine's names.

Fake keyring and an isolated home. Nothing here reaches the network, stores a
key or arms anything.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path

import pytest

from krellbot import secrets as kb_secrets
from krellbot.agent import tools_research
from krellbot.api.app import KEYS_VENUES
from krellbot.application import (
    distribution_venues,
    live_preflight,
    research_batch,
    venue_capabilities,
    venue_display_names,
)
from krellbot.data import scheduled_venues
from tests.test_ns06_api import TEST_PORT, _build_app, _do_bootstrap, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/venues/capabilities"
REPO = Path(__file__).resolve().parents[1]
MARKET_NAME_TS = REPO / "frontend" / "src" / "components" / "format" / "marketName.ts"
EXAMPLE = "examplex"


def _build(keys_venues=KEYS_VENUES) -> dict:
    return venue_capabilities.build_venue_capability_matrix(keys_venues=keys_venues)


def _names(matrix: dict) -> dict[str, object]:
    return {row["venue"]: row["display_name"] for row in matrix["venues"]}


def _unnamed(matrix: dict) -> set[str]:
    """The venues the matrix lists without a plain, non-empty name."""

    return {venue for venue, name in _names(matrix).items() if not isinstance(name, str) or not name.strip()}


# ---- every venue the matrix lists has one name --------------------------------


def test_every_row_has_a_plain_non_empty_display_name() -> None:
    matrix = _build()

    assert matrix["venues"], "the matrix lists no venue"
    assert _unnamed(matrix) == set()
    for venue, name in _names(matrix).items():
        assert isinstance(name, str), venue
        assert name == name.strip(), venue
        assert not any(unicodedata.category(char).startswith("C") for char in name), venue


def test_registry_names_exactly_the_venues_the_matrix_lists() -> None:
    matrix = _build()
    listed = {row["venue"] for row in matrix["venues"]}

    assert set(venue_display_names.VENUE_DISPLAY_NAMES) == listed
    assert _names(matrix) == dict(venue_display_names.VENUE_DISPLAY_NAMES)


def test_names_are_the_venues_own_spellings() -> None:
    names = _names(_build())

    # The workstation's maps disagreed only on Gate ("Gate.io" in Krell's
    # phrases); the venue writes its own name "Gate".
    assert names["gate"] == "Gate"
    assert names["kraken"] == "Kraken"
    assert names["coinbase"] == "Coinbase"
    assert names["cryptocom"] == "Crypto.com"
    assert names["binanceus"] == "Binance.US"
    assert names["okx"] == "OKX"
    assert names["kucoin"] == "KuCoin"
    assert names["lbank"] == "LBank"
    assert names["weex"] == "WEEX"


# ---- a venue without a name fails here, and is never given one ------------------

Patch = Callable[[pytest.MonkeyPatch], None]


def _gains(module, name: str, value) -> Patch:
    return lambda mp: mp.setattr(module, name, value)


GAINS: list = [
    pytest.param(_gains(kb_secrets, "VENUES", kb_secrets.VENUES | {EXAMPLE}), id="paper"),
    pytest.param(
        _gains(distribution_venues, "PAPER_ONLY_VENUES", distribution_venues.PAPER_ONLY_VENUES | {EXAMPLE}),
        id="paper-only",
    ),
    pytest.param(
        _gains(scheduled_venues, "SCHEDULED_FETCH_VENUES", (*scheduled_venues.SCHEDULED_FETCH_VENUES, EXAMPLE)),
        id="scheduled",
    ),
    pytest.param(_gains(research_batch, "BATCH_VENUES", (*research_batch.BATCH_VENUES, EXAMPLE)), id="research-batch"),
    pytest.param(_gains(tools_research, "LOAD_VENUES", (*tools_research.LOAD_VENUES, EXAMPLE)), id="load-candles"),
    pytest.param(
        _gains(live_preflight, "SUPPORTED_PREFLIGHT_VENUES", live_preflight.SUPPORTED_PREFLIGHT_VENUES | {EXAMPLE}),
        id="preflight",
    ),
]


@pytest.mark.parametrize("patch", GAINS)
def test_a_venue_a_registry_gains_without_a_name_is_served_without_one(
    monkeypatch: pytest.MonkeyPatch, patch: Patch
) -> None:
    patch(monkeypatch)
    matrix = _build()
    rows = {row["venue"]: row for row in matrix["venues"]}

    # Served with no name rather than a guessed one, and caught by the checks above.
    assert rows[EXAMPLE]["display_name"] is None
    assert _unnamed(matrix) == {EXAMPLE}
    assert set(venue_display_names.VENUE_DISPLAY_NAMES) != {row["venue"] for row in matrix["venues"]}


def test_a_venue_the_key_onboarding_set_gains_without_a_name_is_served_without_one() -> None:
    matrix = _build(keys_venues={*KEYS_VENUES, EXAMPLE})

    assert _unnamed(matrix) == {EXAMPLE}


def test_matrix_follows_the_registry_when_a_name_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    renamed = {**venue_display_names.VENUE_DISPLAY_NAMES, "gate": "Gate.io"}
    monkeypatch.setattr(venue_display_names, "VENUE_DISPLAY_NAMES", renamed)

    names = _names(_build())

    assert names["gate"] == "Gate.io"
    assert names["kraken"] == "Kraken"


def test_a_name_alone_adds_no_venue_and_fails_the_coverage_check(monkeypatch: pytest.MonkeyPatch) -> None:
    # The rows come from the venue registries; a name for a venue none of them lists is caught here.
    monkeypatch.setattr(
        venue_display_names, "VENUE_DISPLAY_NAMES", {**venue_display_names.VENUE_DISPLAY_NAMES, EXAMPLE: "Example"}
    )
    matrix = _build()

    assert EXAMPLE not in {row["venue"] for row in matrix["venues"]}
    assert set(venue_display_names.VENUE_DISPLAY_NAMES) != {row["venue"] for row in matrix["venues"]}


# ---- the route ------------------------------------------------------------------


def test_route_serves_each_venue_with_its_name(home: Path) -> None:
    app = _build_app(home)
    _do_bootstrap(app, token="boot-test-token")
    session = next(iter(app.state.krellbot.sessions))

    status, _headers, raw, _cookies = asgi_call(
        app,
        method="GET",
        path=ROUTE,
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), ("Cookie", f"krellbot_session={session}")],
    )

    assert status == 200, raw
    served = json.loads(raw)
    assert _names(served) == dict(venue_display_names.VENUE_DISPLAY_NAMES)
    assert _unnamed(served) == set()


def test_route_names_no_venue_without_a_session(home: Path) -> None:
    app = _build_app(home)

    status, _headers, raw, _cookies = asgi_call(
        app,
        method="GET",
        path=ROUTE,
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")],
    )

    assert status != 200
    assert b"display_name" not in raw
    assert b"Crypto.com" not in raw


# ---- the workstation's build copy holds the engine's names ----------------------


def test_workstation_build_names_are_the_engines_names() -> None:
    text = MARKET_NAME_TS.read_text(encoding="utf-8")
    start = text.index("const VENUE_NAMES")
    block = text[text.index("new Map([", start) : text.index("]);", start)]
    entries = re.findall(r'\["([a-z0-9]+)",\s*"([^"]+)"\]', block)
    build_copy = dict(entries)

    assert len(entries) == len(build_copy), "a venue is named twice"
    assert build_copy == dict(venue_display_names.VENUE_DISPLAY_NAMES)
    assert build_copy == _names(_build())
