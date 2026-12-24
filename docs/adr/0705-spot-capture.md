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

A Coinbase book numbered below the newest earlier book is a
`source_regression` gap. The check looks back past gaps that hold no book,
such as failed reads, at most 1,000 rows, about four hours of reads. If it
meets a `source_regression` gap before a book, the exchange may have
restarted its numbering, so the new book is kept whatever its number. A
sequence reset therefore leaves one gap, even with failed reads around it.
One stale reply also leaves one gap, and a current book after it is kept.
Two lower numbers in a row count as a reset. A book is also kept when there
is nothing to compare with: the earlier book is one this version cannot
read, or the last 1,000 rows hold no book and no such gap. The rule uses
only what the archive already stores.

A due time more than one interval away, or a last observation stamped
after the current time, comes from a clock that has since stepped back.
Such a pair is due at once and its last time bounds nothing. Its next row
follows the last one in sequence, although its time is earlier. No
interval is judged missed across the step.

One book read, here and in the preview (ADR 0704), ends after 10 seconds.
A read still running then is a gap. Reads on one exchange may overlap, as
when a preview and a pass run at once, but none starts while an earlier
one has outlived its 10 seconds. A pass reads each exchange on its own
thread and holds only that exchange's lock, so a slow exchange holds up
only its own pairs. Watch list edits have their own lock.

A watch list this version cannot read, such as one a newer version wrote,
stops recording and edits, and the page says so. **Start a new watch
list** moves the file aside in the same folder and starts an empty list.
Recordings stay. A path that cannot be opened at all, such as a folder in
the file's place or a file Krellbot may not read, also stops recording and
edits. The same fault can stop Krellbot moving it, so the page offers no
new list. A passing fault, such as too many open files, looks the same. So
the page names the file and says to refresh, and only if that keeps
failing, to make the file readable or move it out of the folder.

The observation worker records spot books only with `--spot-budget`. Each
exchange then reads on its own thread and never uses or pauses a prediction
request window (ADR 0404). The threads start after a pass that held the
worker lock and run beside the prediction passes. With `--once`, they run
after the prediction work, and an interrupt starts no further read.

Reads on one exchange start at least a second apart, whatever the budget.
Failed reads pause that exchange the way failures pause a prediction
provider: 1 second, doubling up to 64, or a longer Retry-After given in
seconds, up to 64. A successful read ends the pause. The worker keeps it
in memory only.

## Consequences and reversal

A jump in exchange sequence alone cannot show how many snapshots were
missed. Local gaps show only missed reads. A snapshot keeps at most 50
levels per side. It takes about 5 KB on disk, and at most about 9 KB with
the longest numbers. A gap takes about 120 bytes. At most 64 pairs are
watched, each read at most once per 15 seconds. Nothing is pruned.

Stopping a watch keeps past observations. An older build ignores these
rows. Removing the controls stops collection without changing paper
accounts or replay defaults.
