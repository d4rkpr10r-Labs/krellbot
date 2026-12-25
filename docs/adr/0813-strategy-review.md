# 0813 · Record strategy review decisions in a private append-only log

**Context** The comparison of a paper run shows the linked research
run's stored backtest beside the bars the run evaluated since its arm.
An operator who reads it decides whether to keep the strategy, pause its
new buys or retire it, and needs to see later what each decision rested
on. Nothing may switch a strategy automatically, and the paper tick must
never wait for, or be skipped by, a note.

**Options** Keep decisions in the browser, which loses them with the
profile. Rewrite one JSON file per strategy on each decision, which
replaces the earlier decisions every time and on Windows fails while a
reader holds the file. Take the venue's tick lock while writing, which
makes a tick that starts meanwhile skip its bar. Or append one line per
decision to a private log under its own lock, as the journal and audit
logs append theirs.

**Decision** A decision is one JSON line in
`strategy-reviews/<venue>-<pair>-<canonical pack sha256>.jsonl`, keyed
by the armed market and the pack digest recomputed from the armed pack
file. The line holds the time, the decision (`keep`, `pause_entries` or
`retire`), the reason and the evidence the comparison showed: the arm,
the replayed dataset, the run and receipt digest of the stored backtest
the **Backtest** lane reads, that backtest's summary and window, and the
counts and window since the arm. Its `review_key` is the digest of that
evidence. Before a line is written the evidence is recomputed, and a
decision whose key no longer matches is refused. Lines are appended,
fsynced and owner-only where the system allows, under
`run/strategy-review.lock`, never the venue's tick lock. A repeat of the
last decision adds nothing. A cut-off last line was never acknowledged:
it is not shown and the next decision drops it. Any other line that does
not read back, or a file over 4 MiB, refuses reads and writes and leaves
the file as it is.

A decision changes nothing else. It does not pause, stop, arm or change
the run; the answer points to `paper.pause_entries` and `paper.disarm`,
which the operator runs apart.

**Consequences** The reason is private plain text. Errors, the journal,
diagnostics and the pack export never carry it, but a home backup copies
the log like the rest of the home, so a reason that looks like a private
key or a license key is refused rather than make every later backup
fail. Times are the clock's own, so after the clock is set back a later
line can show an earlier time; the order of the lines is the order of
record. Without a verified stored backtest the expected side is unknown.
The digests find mismatches in local files, not forgery.

**Reversal** Remove the two routes and the module. The logs stay in the
home as plain text, and nothing else reads them.
