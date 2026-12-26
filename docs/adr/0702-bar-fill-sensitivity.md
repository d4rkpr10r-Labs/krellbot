# ADR 0702 · Paired sensitivity on closed candles

## Context and alternatives

A timing change can move an entry a full bar, while a fee change can alter
quantity without changing the decision. Comparing only returns obscures
that distinction. Using a forming price in historical research would invent
a quote the dataset does not contain.

## Decision

Run the same verified window, pack, stop rule and initial cash six times.
Cross next-open and completed-bar-close fills with normal costs, zero costs
and twice the normal fee and slippage. The next-open run at normal costs
is the reference. Each variant starts on a fresh Decimal ledger and binds
its own assumptions and hashes. The close scenario fills each window bar's
signal at that bar's close, the last bar's included. New protection starts
after that close. The replay keeps one bar after the window, when the data
has it, so the next-open run can fill the window's last signal. Every
scenario checks stops on that bar, and none trades on its signal. A
ratcheted stop may still rise there, in every scenario alike. The close
scenario's hash binds the window's last bar.

A changed bar has different ordered fill actions, stop or funding outcomes,
or a different end-of-bar position direction. A price or size change alone
does not count. Calculate the signed P&L change in the quote currency at
the same final mark. Reject missing intervals instead of treating a later
available open as the next open.

## Consequences and reversal

The six scenarios run only on explicit request. Results stay separate
from paper history. Remove the comparison control and route to disable
them. Existing backtests retain their next-open model.
