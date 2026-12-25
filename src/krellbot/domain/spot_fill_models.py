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
