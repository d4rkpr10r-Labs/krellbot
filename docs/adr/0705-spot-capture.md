# ADR 0705 · Record watched spot books in the observation archive

## Context and options

REST snapshots miss price changes between reads. Using an exchange sequence
as the archive key would lose repeated observations and exclude Kraken.
Using the operational ledger would mix market evidence with orders. A second
archive would copy the one watched events already use (ADR 0403).

## Decision

Store spot books in the observation archive as their own series. The
providers are `spot-kraken` and `spot-coinbase`, with one series per pair.
Every reader of watched events asks for a Kalshi or Polymarket market by
name, so none of them sees these rows. Keep the exchange sequence beside
the local one.

A pass reads public data only and refuses in offline mode. It takes the
earliest due pairs first and counts failures toward the exchange's budget.
It follows the rules for watched events. A reply that fails, names another
pair, or carries a time that is in the future or not after the last
observation is a `read_failed` gap at the workstation's time. A failed or
invalid read and a backwards Coinbase sequence leave a gap with no depth.
A snapshot that lands one full interval or more after its due time is
marked `missed_interval`. Nothing is filled in.

One book read, here and in the preview (ADR 0704), ends after 10 seconds.
A read still running then is a gap, and that exchange starts no new read
until it ends. Each exchange has its own pass lock and watch list edits
have another, so a slow exchange holds up only its own pairs.

The observation worker records spot books only with `--spot-budget`. Each
exchange then reads on its own thread, outside the prediction passes, and
never uses or pauses a prediction request window (ADR 0404).

## Consequences and reversal

A jump in exchange sequence alone cannot show how many snapshots were
missed. Local gaps show only missed reads. A snapshot keeps at most 50
levels per side. It takes about 5 KB on disk, and at most about 9 KB with
the longest numbers. A gap takes about 120 bytes. At most 64 pairs are
watched, each read at most once per 15 seconds. Nothing is pruned.

Stopping a watch keeps past observations. An older build ignores these
rows. Removing the controls stops collection without changing paper
accounts or replay defaults.
