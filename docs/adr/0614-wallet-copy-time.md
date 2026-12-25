# 0614 · Price a public observation only against a later book

## Context

The public wallet feed provides whole seconds and incomplete fills. A local operator cannot know a transaction until it becomes visible. Using the source price as our own fill would omit publication delay, capital limits, liquidity and fees.

## Options

Use source prices, replay the first subsequent book or maintain a persistent mirror. A later local observation permits a bounded experiment with no ongoing authority. The existing event ledger supplies inventory, fee and depth checks.

## Decision

Each request must name its timing. Version 1 has no default. Observed timing uses the later of the end of the source second and first local observation. Historical timing assumes immediate visibility after that second. Each result labels that assumption as `assumed_end_of_source_second`. Both add an operator delay, then attempt only the first later capture. Require bracketing, contiguous evidence and a later native quote. Never scan forward for a better fill. Skip same-condition trades with ambiguous order within the same second.

Run each experiment in a temporary paper ledger, with a fixed amount of simulated pUSD. Use native YES or NO identity, floor the proportional size to the contract step and round limits toward the source price. Never short or combine inventories. Retain one receipt per source leg including skips, partial fills and full charges.

## Consequences and reversal

Only the most recent 500 retained captures for one market, at or before the request time, enter the study. A capture stamped later is not evidence for that request. Open positions remain unmarked. The cash balance alone does not measure performance. Changing the timing or matching convention requires a new model identifier. Removing the action leaves tracked history intact.
