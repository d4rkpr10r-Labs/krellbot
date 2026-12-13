"""Decimal contract for grid, basket and margin replay receipts."""

from decimal import ROUND_HALF_EVEN, Context, DivisionByZero, InvalidOperation, Overflow


def replay_context() -> Context:
    # Omitted fields would inherit the host's mutable decimal.DefaultContext.
    return Context(
        prec=60,
        rounding=ROUND_HALF_EVEN,
        Emin=-999999,
        Emax=999999,
        capitals=1,
        clamp=0,
        flags=[],
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )
