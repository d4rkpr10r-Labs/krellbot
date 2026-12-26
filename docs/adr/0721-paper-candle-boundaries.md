# 0721 — Paper reads that span a candle close

## Context

A scheduled paper check reads each market's public candles, the forming one included, for prices. A read can start before a candle closes and end after it, and the close it returns can still change until the exchange settles it. The check took closure from the clock after the read, so a strategy could buy on that provisional close. The wallet's stop cursor could also pass a candle whose final low it never saw, and a stop sale on a forming candle was saved twice.

## Options

Refusing a read that spans a close would also refuse Close position and stop-cancel settling, which use the same reader. It would leave the venue's other strategies unchecked for that tick, and report an exchange error that did not happen. Reading again would hide the uncertainty and send another request. Cutting at the clock reading taken before the read is what the closed-only feeds already do at request start.

## Decision

A strategy decides only on candles closed at the earlier of the clock readings just before and just after its read. The check prints one plain line for a candle that closed during the read. A check decides only the newest closed candle, so the next check decides that candle unless a newer one has closed by then. A public read whose pack interval cannot be read is refused. Whether a fetch can return forming candles is read from its signature before the first call, so an error inside a read is never retried as a closed-only read. A stop can fill on any low from a candle that had not closed when the read began, oldest first, and that sale is saved once. The stop cursor passes only candles closed at that earlier reading and, for a stop just placed or repaired, by the time it became active.

## Consequences

A candle that closes during a read is decided one check later, on its final close, if that check runs before the next close. A later check decides the newer candle and the skipped one is never decided, as if the check that skipped it had run just before the close; before this change that check acted on the provisional close. A check can decide the candle before it up to one read's duration after a newer close. Nothing is refused, so stops, exits and Close position go on. A stop that filled is gone, so only a new stop from a later entry can fill on the same candle, under its own fill id. Wallet files keep their format.

## Reversal

Take closure from the clock after the read again in `cli._closed_signal_reader` and `PaperVenue._stop_observation`.
