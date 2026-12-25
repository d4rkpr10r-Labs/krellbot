# 1133 · Review a scheduled plan's spending before Start

## Context

Run's review before Start read only single-order (1.0) packs. Every
scheduled 1.1 plan showed **Unknown** in each row and "The rules could not
be verified", though the engine had validated it. Strategies called the
plan's percentage a cap "per entry", but the engine caps everything the
plan's buys spend from the balance it starts with.

## Decision

Read the saved revision's `execution` block with the same strict limits
as the schema, and word it as the Editor's plan terms do. State the
cadence, each buy's amount or share, the cap rule, the trail, profit
sales, limit windows and the time exit. With a valid balance typed in the
start form, also state the engine's cap,
`min(cap_quote, balance × max_account_pct / 100)`, and the buys it allows.
Work it in exact decimals and round the product as Python's 28-digit
decimal context does, so the number matches the engine's. Fees and
slippage come out of each buy's amount. A skipped buy is never placed
late: the same amount comes due again, so one that stays under the
market's minimum is never bought. The stop is worded as the tick sets
it, not as v1's "signal bar's close": the rule applied to the close of
the bar that buys, raised at each later close where a buy fills or the
entry rule holds. A position the strategy holds before
Start has no buy price or first buy of this run, so the review says that
no profit target or holding time sells it, that its trail counts from
Start and that its value can be lost beyond the cap. Anything the reader
cannot state exactly shows **Unknown**.

## Consequences

The review never validates or arms a plan, and the engine stays the
authority. The listed buys assume every due buy is placed and, for a
ladder, that the position stays open: a sold position starts again at
the first share. Operations records each installment, skip and remaining
budget after Start. A new
schedule model needs its own reader; until then it shows **Unknown**.
