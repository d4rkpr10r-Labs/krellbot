"""Public Polymarket exponent-one taker fee estimate for local paper matching.

Source: https://docs.polymarket.com/trading/fees (2026-12-03). The adapter
must resolve the market's own schedule. A missing schedule is never zero.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, Inexact, localcontext

from krellbot.domain.event_prices import exact, require_decimal


@dataclass(frozen=True)
class PaperFeeRate:
    rate: Decimal

    def __post_init__(self) -> None:
        if not 0 <= require_decimal("taker fee rate", self.rate) <= 1:
            raise ValueError("invalid_taker_fee_rate")

    @exact
    def charge(self, price: Decimal, quantity: Decimal) -> Decimal:
        if not 0 < require_decimal("price", price) < 1 or require_decimal("quantity", quantity) <= 0:
            raise ValueError("invalid_fee_inputs")
        fee = quantity * self.rate * price * (1 - price)
        # The public schedule specifies five decimal places. At an exact
        # half-unit the paper model conservatively charges the higher amount.
        with localcontext() as ctx:
            ctx.traps[Inexact] = False
            return fee.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)
