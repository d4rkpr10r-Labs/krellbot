"""Versioned assumptions for spot simulation. Declarations never price orders."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from krellbot.data.candles import TF_MS


@dataclass(frozen=True)
class FillModel:
    resolution: str
    assumptions: str


REGISTRY = MappingProxyType(
    {
        "bar_close": FillModel(
            "bar",
            "Paper market orders use the latest close, including a forming candle when available. "
            "Stops use the lower of the stop and the triggering closed bar's open. Fees and slippage apply.",
        ),
        "next_open": FillModel(
            "bar",
            "Signals fill at the next open. Resting stops take priority at the lower of the stop and the open. "
            "Protection starts on the entry bar. Costs follow the run settings.",
        ),
        "depth_constrained": FillModel(
            "order_book",
            "Requires a recorded book. Only observed opposing levels can support a simulated fill. "
            "A bar supplies no executable quantity or queue position.",
        ),
    }
)


# Only the grid replay (``krellbot.execution.grid``) declares these. Single-order runs never use grid_cross.
# Grid book mode fills resting limits at their own limits, so it states its own depth assumptions.
GRID_MODELS = MappingProxyType(
    {
        "grid_cross": FillModel(
            "bar",
            "Only a strict crossing fills a resting limit at its price. Stops take precedence at the lower "
            "of the trigger and the open. A new purchase cannot take profit on the same bar. Size is unknown.",
        ),
        "depth_constrained": FillModel(
            "order_book",
            "Requires a recorded book at every bar close. Recorded depth decides whether a resting buy or "
            "profit sale fills and caps its size, but it fills at its own limit. Pack exits and stops sell "
            "into recorded bids at their prices, and a stop never sells above its stop. A later pack exit "
            "leaves a triggered stop in place, and a pending pack exit becomes a stop if the stop triggers. "
            "Size taken stays spent while its price is shown. A bar supplies no executable quantity or "
            "queue position.",
        ),
    }
)


# Only the basket replay (``krellbot.application.basket``) declares this. Its stops differ from next_open's.
BASKET_MODELS = MappingProxyType(
    {
        "basket_next_open": FillModel(
            "bar",
            "Signals from the signal market's closed bar act at the next open of every market. Each bar runs "
            "in time order, its open first. At the open, a holding that opens at or below its stop sells at the "
            "open, and a pack exit sells every other holding. When neither happens and drift at the open "
            "exceeds the band, an entry signal rebalances: it sells excess before it buys shortfalls, and a "
            "frozen bar refuses its purchases. During the bar, a holding whose low reaches its stop sells at the "
            "stop, also on the bar that bought it. Each purchase sets a stop the pack's percentage below its own "
            "fill price, rounded down to 12 decimals. A later purchase can raise the asset's stop but never "
            "lowers it, and selling the whole holding clears it. A stopped asset can be bought again from the "
            "next bar. Each fill pays the recording's fee. Size is unknown.",
        ),
    }
)


# Only the margin replay (``krellbot.application.margin_replay``) declares this. Its liquidations follow recorded marks.
MARGIN_MODELS = MappingProxyType(
    {
        "isolated_mark": FillModel(
            "bar",
            "Signals from the closed bar act at the next trade open. One isolated position takes the most whole "
            "lots whose margin, the notional divided by the leverage, and fee fit the account cap. It posts that "
            "margin rounded up to 12 decimals, or the cap less the fee when rounding up would exceed it. Each bar "
            "runs in time order, its open first. Carry due at the open settles on the opening mark for a position "
            "held before it: positive funding moves from long to short, and borrow interest from the short. Then "
            "an opening mark at or past the liquidation price liquidates there, a trade open at or past the stop "
            "closes there, and an exit signal closes at the trade open. An entry is refused on a frozen bar or when "
            "the opening mark already puts it at or below maintenance. During the bar, a mark extreme at or past "
            "the liquidation price liquidates at that price before a trade extreme at or past the stop closes at "
            "the stop. Every fill pays the recording's fee, and a liquidation also pays the liquidation fee, but a "
            "close never charges more than its collateral holds at the fill price. A liquidation fee of at least "
            "the maintenance rate takes all that is left. Only a loss beyond the collateral is uncovered, and it is "
            "never taken from cash. Size is unknown.",
        ),
    }
)


# Only the maker quote replay (``krellbot.application.market_maker``) declares this.
MAKER_MODELS = MappingProxyType(
    {
        "maker_book": FillModel(
            "order_book",
            "Requires an unbroken run of recorded books. A quote joins the best price of one book and fills "
            "only from later books, at its own price, from opposing size shown at or beyond that price once "
            "no recorded size can be ahead of it. Size shown at its price bounds the queue ahead. Size taken "
            "stays spent while its price is shown. Trades between books are unknown and never fill a quote.",
        ),
    }
)


def declaration(name: str, timeframe: str | None, models: Mapping[str, FillModel] = REGISTRY) -> dict:
    """Describe evidence requirements. No declaration alone proves available size."""
    if name not in models:
        raise ValueError("unknown spot fill model")
    model = models[name]
    return {
        "id": name,
        "version": 1,
        "resolution": model.resolution,
        "timeframe": timeframe if isinstance(timeframe, str) and timeframe in TF_MS else "unknown",
        "size": "unknown",
        "assumptions": model.assumptions,
    }
