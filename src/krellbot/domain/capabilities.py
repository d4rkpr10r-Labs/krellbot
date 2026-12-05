"""NS11b — stop-capability declaration without venue imports.

This leaf declares the per-venue stop capability of the engine and a
single helper that combines the asset-class check with the capability
check before any submit callable runs. It does not import or call
`krellbot.venues`; venue knowledge stays in the adapter layer.

The table is deliberately minimal: `paper` is the only venue with a
declared capability at this leaf, and it is `emulated`, not `native`.
Promoting a live venue to `native` here is forbidden until an adapter
proves the venue actually honors an exchange-side stop.

Beside that table sits a second, descriptive one: the protective-stop
mechanism of each venue, meaning what its adapter actually sends (or
refuses to send) to protect a long position. It changes nothing above.
No order path reads it, and every entry is `unqualified`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .records import (
    SPOT,
    STOP_EMULATED,
    STOP_UNSUPPORTED,
    UnsupportedAssetClass,
    UnsupportedStop,
)

PAPER = "paper"

# Per-venue stop capability declared at this leaf. `paper` is emulated;
# every other venue — `kraken`, `coinbase`, and any unknown venue —
# is unsupported. Do not add a live venue here without an adapter
# that proves the venue actually executes an exchange-side stop.
_CAPABILITY_BY_VENUE: dict[str, str] = {
    PAPER: STOP_EMULATED,
}


def stop_capability(venue: str) -> str:
    """Return the engine's declared stop capability for `venue`.

    `paper` returns `emulated`. Every other venue — including `kraken`
    and `coinbase`, and any unknown venue — returns `unsupported`.
    This leaf does not claim a native exchange stop for any venue.
    """
    return _CAPABILITY_BY_VENUE.get(venue, STOP_UNSUPPORTED)


def submit_if_supported(
    venue: str,
    asset_class: str,
    submit: Callable[[], Any],
) -> Any:
    """Call `submit` only when the venue supports a stop.

    Order of checks:

    1. `asset_class` must be `spot`. Anything else raises
       `UnsupportedAssetClass` and `submit` is never called.
    2. The venue's stop capability must be `native` or `emulated`.
       `unsupported` raises `UnsupportedStop` and `submit` is never
       called.
    3. Otherwise, `submit()` is invoked and its result is returned.

    No venue adapter is imported; this leaf consults only the static
    capability table above.
    """
    if asset_class != SPOT:
        raise UnsupportedAssetClass(asset_class)
    capability = stop_capability(venue)
    if capability == STOP_UNSUPPORTED:
        raise UnsupportedStop(capability)
    return submit()


# ---- Protective-stop mechanism per venue ---------------------------------
#
# What each venue's adapter sends to protect a long position once the entry
# buy is placed. This only describes the adapters. It is not a capability:
# `stop_capability` above stays the only gate, no venue is promoted, and no
# order path reads this table. Every entry is `unqualified`, because none
# has been proven against the real venue. A test drives each adapter's
# entry through its fake transport and pins each entry to the requests the
# fake receives, so a change to what an adapter sends fails until this
# table changes with it.

# The entry order itself carries the stop: when the buy fills, the venue
# places a stop-loss, which sells at market once the price falls to the
# stop. (Kraken: `close[ordertype]=stop-loss` on the AddOrder buy.)
MECHANISM_ATTACHED_STOP_LOSS = "attached_stop_loss"
# After the buy fills, a separate stop-limit sell rests: it triggers at the
# stop and offers to sell `limit_buffer_bps` under it. A fast fall can pass
# the limit and leave it unfilled.
MECHANISM_STOP_LIMIT_WITH_BUFFER = "stop_limit_with_buffer"
# After the buy fills, a separate trigger (conditional) order rests. At the
# stop it sells at market, or with a limit `limit_buffer_bps` under the stop
# when one is set. `expiry_seconds` is set when the venue makes the trigger
# expire.
MECHANISM_TRIGGER_ORDER = "trigger_order"
# The venue has no stop order type, so after the buy the adapter rests a
# plain limit sell `limit_buffer_bps` under the stop. Nothing triggers it,
# and a limit sell under the market price can fill straight away.
MECHANISM_RESTING_LIMIT_SELL = "resting_limit_sell"
# The adapter refuses every order before any request, or there is no
# adapter for the venue, so no stop is placed there.
MECHANISM_ORDERS_DISABLED = "orders_disabled"
# Paper only: nothing is sent. The engine rests the stop in the paper
# wallet and fills it when a bar's low reaches the stop.
MECHANISM_EMULATED_BAR_LOW = "emulated_bar_low"

PROTECTIVE_STOP_MECHANISMS: frozenset[str] = frozenset(
    {
        MECHANISM_ATTACHED_STOP_LOSS,
        MECHANISM_STOP_LIMIT_WITH_BUFFER,
        MECHANISM_TRIGGER_ORDER,
        MECHANISM_RESTING_LIMIT_SELL,
        MECHANISM_ORDERS_DISABLED,
        MECHANISM_EMULATED_BAR_LOW,
    }
)

# No entry is proven against its real venue. Only the owner qualifies one.
QUALIFICATION_UNQUALIFIED = "unqualified"

# The adapters set a stop's limit 0.5% under the stop
# (`STOP_BUFFER = Decimal("0.005")`).
_LIMIT_BUFFER_BPS = 50
# Gate requires an expiry on a price-triggered order; its adapter sends
# 30 days (`TRIGGER_EXPIRATION_SEC`).
_GATE_TRIGGER_EXPIRY_SECONDS = 2_592_000


@dataclass(frozen=True)
class ProtectiveStopMechanism:
    """One venue's declared protective-stop mechanism.

    ``limit_buffer_bps`` is how far under the stop the limit sits, or
    ``None`` when the stop sells at market or no stop is sent.
    ``expiry_seconds`` is the trigger's lifetime, or ``None`` when it does
    not expire.
    """

    venue: str
    mechanism: str
    qualification: str = QUALIFICATION_UNQUALIFIED
    limit_buffer_bps: int | None = None
    expiry_seconds: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "mechanism": self.mechanism,
            "qualification": self.qualification,
            "limit_buffer_bps": self.limit_buffer_bps,
            "expiry_seconds": self.expiry_seconds,
        }


_MECHANISM_BY_VENUE: dict[str, ProtectiveStopMechanism] = {
    entry.venue: entry
    for entry in (
        ProtectiveStopMechanism(PAPER, MECHANISM_EMULATED_BAR_LOW),
        ProtectiveStopMechanism("kraken", MECHANISM_ATTACHED_STOP_LOSS),
        ProtectiveStopMechanism("coinbase", MECHANISM_STOP_LIMIT_WITH_BUFFER, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        ProtectiveStopMechanism("binance", MECHANISM_STOP_LIMIT_WITH_BUFFER, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        ProtectiveStopMechanism("bybit", MECHANISM_STOP_LIMIT_WITH_BUFFER, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        ProtectiveStopMechanism("okx", MECHANISM_STOP_LIMIT_WITH_BUFFER, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        ProtectiveStopMechanism("kucoin", MECHANISM_STOP_LIMIT_WITH_BUFFER, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        ProtectiveStopMechanism(
            "gate",
            MECHANISM_TRIGGER_ORDER,
            limit_buffer_bps=_LIMIT_BUFFER_BPS,
            expiry_seconds=_GATE_TRIGGER_EXPIRY_SECONDS,
        ),
        ProtectiveStopMechanism("htx", MECHANISM_TRIGGER_ORDER),
        ProtectiveStopMechanism("cryptocom", MECHANISM_TRIGGER_ORDER),
        ProtectiveStopMechanism("pionex", MECHANISM_RESTING_LIMIT_SELL, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        ProtectiveStopMechanism("ourbit", MECHANISM_RESTING_LIMIT_SELL, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        ProtectiveStopMechanism("toobit", MECHANISM_RESTING_LIMIT_SELL, limit_buffer_bps=_LIMIT_BUFFER_BPS),
        # These adapters refuse every order before any request.
        ProtectiveStopMechanism("bitget", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("deepcoin", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("lbank", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("mexc", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("xt", MECHANISM_ORDERS_DISABLED),
        # These venues are paper breadth with no adapter at all.
        ProtectiveStopMechanism("binanceus", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("bingx", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("bitmart", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("btcc", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("coinex", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("phemex", MECHANISM_ORDERS_DISABLED),
        ProtectiveStopMechanism("weex", MECHANISM_ORDERS_DISABLED),
    )
}


def protective_stop_mechanism(venue: str) -> ProtectiveStopMechanism:
    """Return the declared protective-stop mechanism for ``venue``.

    A venue missing from the table gets ``orders_disabled``: the engine has
    no adapter that places a stop there. Every result is ``unqualified``.
    """
    found = _MECHANISM_BY_VENUE.get(venue)
    if found is not None:
        return found
    return ProtectiveStopMechanism(venue, MECHANISM_ORDERS_DISABLED)


def protective_stop_mechanisms() -> tuple[ProtectiveStopMechanism, ...]:
    """Every declared entry, sorted by venue."""
    return tuple(_MECHANISM_BY_VENUE[venue] for venue in sorted(_MECHANISM_BY_VENUE))
