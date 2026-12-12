"""One venue capability matrix, read from the engine's own venue registries (M32.2).

Each venue the engine knows gets one plain record saying what the engine
already declares about it: its name, whether a paper run may use it, whether
it is qualified for live, which public candle path, research paths, key
onboarding and preflight it has, and how a protective stop works there.
``GET /api/v1/venues/capabilities`` serves it to the workstation, which reads
its venue lists and venue names from it instead of keeping copies.

This module only reads. Every field is membership in one existing registry,
looked up when the matrix is built, so the matrix follows a registry that
gains, loses or changes a venue. Nothing here promotes, qualifies or enables
a venue, and nothing reads a key, the keyring, the network or the home.

The body::

    {"schema_version": "1", "venues": [<record>, ...]}   # sorted by venue id

One record::

    {
      "venue": "mexc",
      "display_name": "MEXC",           # venue_display_names.VENUE_DISPLAY_NAMES, else null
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
      }
    }

The rows are every venue any of these registries names. The paper simulator
(``domain.capabilities.PAPER``) is not a venue and has no row; a paper run on
any venue uses its emulated stop. ``region`` is the same for every venue:
the engine reaches each venue at one fixed endpoint and offers no choice of
regional endpoint or account. A venue that is itself regional, such as
Binance.US, is one such venue with its own endpoint. ``keys`` says only
whether the workstation offers key onboarding for the venue, never
whether a key is stored. ``display_name`` is how the venue writes its own
name, for the workstation's screens; it is null for a venue the names
registry does not hold, never a name guessed from the id, and
tests/test_venue_matrix_names_every_venue.py fails while any row has none.

The key-onboarding venues belong to the API layer, which this layer does not
import, so the caller passes them in.

Later tasks add fields to the record (fees) and readers of it (accounts).
Add a field as one more key read from one registry, and document it above.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from krellbot import secrets as kb_secrets
from krellbot.application import distribution_venues, live_preflight, research_batch, venue_display_names
from krellbot.data import scheduled_venues
from krellbot.domain import capabilities as domain_capabilities

SCHEMA_VERSION = "1"

# Every venue is reached through its one global endpoint.
REGION_GLOBAL_ENDPOINT_ONLY = "global endpoint only"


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


def _record(venue: str, keys_venues: frozenset[str], load_candles: tuple[str, ...]) -> dict[str, Any]:
    mechanism = domain_capabilities.protective_stop_mechanism(venue)
    return {
        "venue": venue,
        "display_name": venue_display_names.VENUE_DISPLAY_NAMES.get(venue),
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


__all__ = ["REGION_GLOBAL_ENDPOINT_ONLY", "SCHEMA_VERSION", "build_venue_capability_matrix"]
