"""One venue capability matrix, read from the engine's own venue registries (M32.2).

Each venue the engine knows gets one plain record saying what the engine
already declares about it: whether a paper run may use it, whether it is
qualified for live, which public candle path, research paths, key
onboarding and preflight it has, how a protective stop works there, and
which taker fee it assumes there (M32.5).
``GET /api/v1/venues/capabilities`` serves it to the workstation, which reads
its venue lists from it instead of keeping copies.

This module only reads. Every field is membership in, or a value from, one
existing registry, looked up when the matrix is built, so the matrix follows
a registry that gains, loses or changes a venue. Nothing here promotes,
qualifies or enables a venue, and nothing reads a key, the keyring, the
network or the home.

The body::

    {"schema_version": "1", "venues": [<record>, ...]}   # sorted by venue id

One record::

    {
      "venue": "mexc",
      "region": "global endpoint only",
      "paper": true,                    # secrets.VENUES
      "live": {
        "qualified": false,             # distribution_venues.QUALIFIED_LIVE_VENUES
        "paper_only": true              # distribution_venues.PAPER_ONLY_VENUES
      },
      "public_data": {
        "scheduled": true,              # data.scheduled_venues.SCHEDULED_FETCH_VENUES
        "host": "api.mexc.com"          # data.scheduled_venues.PUBLIC_CANDLE_HOSTS, else null
      },
      "research": {
        "batch": false,                 # application.research_batch.BATCH_VENUES
        "load_candles": true            # agent.tools_research.LOAD_VENUES (Krell's load_candles)
      },
      "keys": {
        "web_onboarding": false         # the API's key-onboarding venues (api.app.KEYS_VENUES)
      },
      "preflight": {
        "supported": false,             # live_preflight.SUPPORTED_PREFLIGHT_VENUES
        "web_live_arm": false           # live_preflight.WEB_LIVE_ARM_PREFLIGHT_VENUES
      },
      "stop": {                         # domain.capabilities, for the venue's own adapter
        "capability": "unsupported",    # stop_capability(venue)
        "mechanism": "orders_disabled", # protective_stop_mechanism(venue)
        "qualification": "unqualified",
        "limit_buffer_bps": null,
        "expiry_seconds": null
      },
      "fee_assumption": {               # application.paper._PAPER_TAKER_BPS
        "taker_bps": 5,                 # whole basis points, a JSON integer; else null
        "note": "fee-token discount not applied"   # null when taker_bps is null
      }
    }

The rows are every venue any of these registries names. The paper simulator
(``domain.capabilities.PAPER``) is not a venue and has no row; a paper run on
any venue uses its emulated stop. ``region`` is the same for every venue:
the engine reaches each venue at one fixed endpoint and offers no choice of
regional endpoint or account. A venue that is itself regional, such as
Binance.US, is one such venue with its own endpoint. ``keys`` says only
whether the workstation offers key onboarding for the venue, never
whether a key is stored.

``fee_assumption`` is the taker rate the paper engine applies to every
simulated buy and sell on the venue (``PaperVenue`` rounds each fee down to
the pair's price step, so a small fill can pay less), and the rate research
assumes when a backtest sets none of its own: the venue's entry in
``application.paper._PAPER_TAKER_BPS``. Its copies in ``venues.paper`` and
``run``, and research's default fee, agree with it on every venue it lists
(tests/test_venue_fee_assumption_disclosure.py). It is Krellbot's
assumption, not what an exchange charges an account, and no venue's
fee-token discount is applied to it, as ``note`` says. ``taker_bps`` is the
table's own whole number of basis points, served as a JSON integer, so it
never passes through a float. A venue the table does not list reads
``{"taker_bps": null, "note": null}``: the engine's fallbacks for an unlisted
venue differ, so no figure is offered for it.

The key-onboarding venues belong to the API layer, which this layer does not
import, so the caller passes them in.

Later tasks add fields to the record (display names) and readers of it
(accounts). Add a field as one more key read from one registry, and document
it above.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from krellbot import secrets as kb_secrets
from krellbot.application import distribution_venues, live_preflight, research_batch
from krellbot.application import paper as paper_app
from krellbot.data import scheduled_venues
from krellbot.domain import capabilities as domain_capabilities

SCHEMA_VERSION = "1"

# Every venue is reached through its one global endpoint.
REGION_GLOBAL_ENDPOINT_ONLY = "global endpoint only"

# What every listed taker fee leaves out (M32.5).
FEE_ASSUMPTION_NOTE = "fee-token discount not applied"


def _load_candles_venues() -> tuple[str, ...]:
    # Imported when read: the agent package imports the application layer.
    from krellbot.agent import tools_research

    return tuple(tools_research.LOAD_VENUES)


def _venues(keys_venues: frozenset[str], load_candles: tuple[str, ...]) -> list[str]:
    named = (
        set(kb_secrets.VENUES)
        | set(distribution_venues.QUALIFIED_LIVE_VENUES)
        | set(distribution_venues.PAPER_ONLY_VENUES)
        | set(scheduled_venues.SCHEDULED_FETCH_VENUES)
        | set(research_batch.BATCH_VENUES)
        | set(load_candles)
        | set(keys_venues)
        | set(live_preflight.SUPPORTED_PREFLIGHT_VENUES)
        | set(live_preflight.WEB_LIVE_ARM_PREFLIGHT_VENUES)
        | {entry.venue for entry in domain_capabilities.protective_stop_mechanisms()}
    )
    named.discard(domain_capabilities.PAPER)
    return sorted(named)


def _fee_assumption(venue: str) -> dict[str, Any]:
    # Read now, as the paper engine reads it for a fill: never a copy taken at import.
    taker_bps = paper_app._PAPER_TAKER_BPS.get(venue)
    if taker_bps is None:
        return {"taker_bps": None, "note": None}
    return {"taker_bps": taker_bps, "note": FEE_ASSUMPTION_NOTE}


def _record(venue: str, keys_venues: frozenset[str], load_candles: tuple[str, ...]) -> dict[str, Any]:
    mechanism = domain_capabilities.protective_stop_mechanism(venue)
    return {
        "venue": venue,
        "region": REGION_GLOBAL_ENDPOINT_ONLY,
        "paper": venue in kb_secrets.VENUES,
        "live": {
            "qualified": venue in distribution_venues.QUALIFIED_LIVE_VENUES,
            "paper_only": venue in distribution_venues.PAPER_ONLY_VENUES,
        },
        "public_data": {
            "scheduled": venue in scheduled_venues.SCHEDULED_FETCH_VENUES,
            "host": scheduled_venues.PUBLIC_CANDLE_HOSTS.get(venue),
        },
        "research": {
            "batch": venue in research_batch.BATCH_VENUES,
            "load_candles": venue in load_candles,
        },
        "keys": {
            "web_onboarding": venue in keys_venues,
        },
        "preflight": {
            "supported": venue in live_preflight.SUPPORTED_PREFLIGHT_VENUES,
            "web_live_arm": venue in live_preflight.WEB_LIVE_ARM_PREFLIGHT_VENUES,
        },
        "stop": {
            "capability": domain_capabilities.stop_capability(venue),
            "mechanism": mechanism.mechanism,
            "qualification": mechanism.qualification,
            "limit_buffer_bps": mechanism.limit_buffer_bps,
            "expiry_seconds": mechanism.expiry_seconds,
        },
        "fee_assumption": _fee_assumption(venue),
    }


def build_venue_capability_matrix(*, keys_venues: Iterable[str]) -> dict[str, Any]:
    """Return the matrix body: one record per venue, sorted by venue id.

    ``keys_venues`` is the API's key-onboarding venue set. Every other field
    is read from its registry now, so two builds agree unless a registry
    changed between them.
    """
    keys = frozenset(keys_venues)
    load_candles = _load_candles_venues()
    return {
        "schema_version": SCHEMA_VERSION,
        "venues": [_record(venue, keys, load_candles) for venue in _venues(keys, load_candles)],
    }


__all__ = [
    "FEE_ASSUMPTION_NOTE",
    "REGION_GLOBAL_ENDPOINT_ONLY",
    "SCHEMA_VERSION",
    "build_venue_capability_matrix",
]
