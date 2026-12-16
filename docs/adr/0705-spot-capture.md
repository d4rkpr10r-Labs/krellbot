# ADR 0705 · Record watched spot snapshots in the observation archive

## Context and options

REST snapshots miss price changes between reads. Using an exchange sequence
as the archive key would lose repeated observations and exclude Kraken.
Using the operational ledger would mix market evidence with orders.

## Decision

Use the separate local observation archive with a sequence per venue and
pair. Preserve the exchange sequence independently. On each explicit pass,
prioritize the earliest due pairs and count failures toward the venue's
budget. Store failed reads and regressed Coinbase sequences as gaps without
depth. Mark a missed interval when a snapshot arrives at least one full
interval after its due time. Retain both that gap and the new snapshot.

## Consequences and reversal

A jump in exchange sequence alone cannot establish how many snapshots
were missed. Local gaps establish only missed reads. Stopping a watch
retains past observations. Removing the capture controls and callback
stops collection without changing paper accounts or replay defaults.
