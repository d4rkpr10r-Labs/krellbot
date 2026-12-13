"""Optional public list statistics. These are display data, never executable depth."""

from __future__ import annotations

from decimal import Decimal

from krellbot.domain.event_prices import MAX_PLACES, decimal_text, exact, parse_fixed_point


def category_label(value: object) -> str | None:
    """Keep categories bounded and unambiguous, including on recorded observations."""
    if isinstance(value, str) and len(value) <= 128 and value.isprintable():
        return value.strip() or None
    return None


def _amount(value: object) -> Decimal | None:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        return None
    try:
        amount = parse_fixed_point("market statistic", str(value), max_places=MAX_PLACES)
    except ValueError:
        return None
    return amount if amount >= 0 else None


@exact
def activity(
    *,
    volume: object,
    volume_24h: object,
    last: object,
    bid: object,
    ask: object,
    liquidity: object = None,
    sizes: tuple[object, object] | None = None,
) -> dict[str, str]:
    """Omit absent or invalid statistics instead of reporting them as zero.

    Gamma supplies market liquidity. Kalshi's retired liquidity field does
    not. There we show total displayed contracts at the two best YES prices.
    """
    stats = {}
    for name, value in (("volume", volume), ("volume_24h", volume_24h), ("liquidity", liquidity)):
        parsed = _amount(value)
        if parsed is not None:
            stats[name] = decimal_text(parsed)
    last_price = _amount(last)
    if last_price is not None and 0 < last_price < 1:
        stats["last_price"] = decimal_text(last_price)
    prices = [_amount(bid), _amount(ask)]
    depth = [_amount(size) for size in sizes] if sizes else None
    for i, price in enumerate(prices):
        if price is None or not 0 < price < 1 or (depth and not depth[i]):
            prices[i] = None
    bid_price, ask_price = prices
    if bid_price is not None and ask_price is not None:
        if bid_price >= ask_price:
            return stats
        stats["spread"] = decimal_text(ask_price - bid_price)
    if bid_price is not None:
        stats["yes_bid"] = decimal_text(bid_price)
    if ask_price is not None:
        stats["yes_ask"] = decimal_text(ask_price)
    if depth and all(size is not None for size in depth):
        total = sum((size for size, price in zip(depth, prices) if price is not None), Decimal(0))
        if total and total.adjusted() < 18:
            stats["liquidity"] = decimal_text(total)
    return stats
