# 0709. Seeded resampling on a local backtest

## Context

The existing normal interval cannot describe path dependence or the
association between entry timing and the following observed bar.

## Options and decision

Pure random shuffling of signals breaks serial clustering. Version
`backtest_resampling_v1` tests the aggregate entry target with circular
shifts, including the actual observation. Independently bootstrap completed
trade returns and shuffle net cash increments. Use separate Python Random
streams with seed offsets 0, 2^33 and 2^32 respectively. Use Decimal
precision 28 and nearest empirical ranks. Store no new job or approval.
Display the receipt digest and hash of the additional analysis inputs.

## Consequences and reversal

Trade studies scale with completed trades and may take time. A small or
selected sample, a changing regime or dependence between trades weakens
inference. Show unknown when an estimate is undefined. Removing the
projection or replacing its model version leaves all existing receipts,
analytics and lock files intact.
