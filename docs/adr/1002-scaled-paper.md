# 1002 · Scaling into and out of paper positions

**Context** A scheduled arm can add to a position. A partial sale needs to leave exactly the unsold quantity protected, including after a restart.

**Options** Place every leg immediately, track separate stops for each fill, or use one position with an average fill price and an ordered set of completed levels.

**Decision** Split a cycle's budget over successive eligible slots, advancing after a fill. Use the quantity-weighted average buy price before fees. A pack exit or an already triggered stop precedes a profit sale. Test profit targets against both the closed bar and the modeled sale price after slippage and precision. Group simultaneous targets in one sale. Once a target fills, hold additions until flat. Defer small sales if either side would fall below the venue minimum. The last target takes the remainder.

**Consequences** A partial sale, the resized stop and the completed levels persist together. A trail uses the close at entry and subsequent observed highs, only raising protection. Its peak also follows warmup bars, bars whose stop cannot be verified, and bars whose exit is held, though those last two raise no stop themselves. The existing stop is checked before raising it. A trail does not imply a fill against an earlier low of the same bar. A new arm without a cost basis holds scaled sales and additions, and still trails. Saved progress that a changed plan file no longer fits holds them too. A stop the arm cannot verify holds buys, profit sales and raises. In each case the underlying exit and protective stop remain available. A sale is decided at the wallet's own modeled price. The wallet prices it again as it sells. If that price is below the target, the wallet refuses the sale before anything changes; the refusal is journaled and the sale settled as never executed, so the next bar decides again. The wallet's receipt names each sale, so a sale whose record is lost is journaled once from it. Only paper arms admit schedules. No live or v1 backtest behavior changes.

**Reversal** Remove the expanded capability for new arms. Keep completion records and exit handling while old positions are open.
An older build would journal a lost take-profit sale record as a zero-quantity buy.
