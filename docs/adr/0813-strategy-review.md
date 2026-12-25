# 0813 · Record strategy review decisions in a private append-only log

**Context** The comparison of a paper run shows the linked research
run's stored backtest beside the bars the run evaluated since its arm.
An operator who reads it decides whether to keep the strategy, pause its
new buys or retire it, and needs to see later what each decision rested
on, even on a day the comparison cannot run. Nothing may switch a
strategy automatically, and the paper tick must never wait for, or be
skipped by, a note.

**Options** Keep decisions in the browser, which loses them with the
profile. Rewrite one JSON file per strategy on each decision (the home
JSON store M35.4 names), which replaces the earlier decisions every time
and on Windows fails while a reader holds the file. Take the venue's
tick lock while writing, which makes a tick that starts meanwhile skip
its bar. Or append one line per decision to a private log under its own
lock, as the journal and audit logs append theirs.

**Decision** A decision is one JSON line in
`strategy-reviews/<venue>-<pair>-<canonical pack sha256>.jsonl`. The
digest is recomputed from the armed pack file, so the log is found
whether or not the comparison runs. The line holds the time, the
decision (`keep`, `pause_entries` or `retire`), the reason, and
`evidence`, what the comparison showed: the arm, the replayed dataset,
the linked run, its stored backtest's summary and receipt digest, and
the counts and window since the arm. Its `review_key` is the digest of
that evidence.

The expected side comes from the linked run's newest stored job, the
job the **Backtest** lane reads when the run used the replayed dataset.
When that job cannot be read, `expected` is null and `expected_reason`
gives the lane's reason (`no_research_run`, `no_stored_trace`,
`unverified`, `unreadable`); a decision then records that the backtest
was unknown. The run id is kept whenever a stored record of it
recomputes from its inputs, as a run only a batch holds does, and is
null otherwise.

The review shows the history whenever the armed pack file still has the
bytes it was armed with. When the comparison cannot run, the evidence
is null and the comparison's own reason is given, with its
`refusal_code` where it has one. When the comparison fails outright, the
reason is `replay_compare_unavailable` and the failure is logged by its
kind, never its text. Recording needs evidence: while the
comparison cannot run, a decision is refused with that reason, so every
line says what it rested on. Before a line is written the evidence is
recomputed, and a decision whose key no longer matches is refused. Lines
are appended, fsynced and owner-only where the system allows, under
`run/strategy-review.lock`, never the venue's tick lock. A repeat of the
last decision adds nothing, even once the log is full, so a retry after a
lost answer reads as recorded. A damaged log still refuses it: a line
after the last one that reads back may be a later decision.

A write cut off before its line break never parses: such a last line was
never acknowledged, so it is not shown and the next decision drops it.
A last line that reads back whole lost only its line break: it is shown,
and the next decision adds the line break before its own line. When
other lines do not read back, including a last line that parses but is
not a decision this log can show (another pack's, or a later version's
after a downgrade), the lines that do are shown, marked damaged. A log
that is not a plain file, is reached through a link, or is over 4 MiB
is shown as unreadable. One within 16 KiB of 4 MiB is shown as full. In
each case no new decision is added and the file is left as it is. The
answer says which file to move aside to start a new log, by its place in
the home, never a full path.

A decision changes nothing else. It does not pause, stop, arm or change
the run; the answer points to `paper.pause_entries` and `paper.disarm`,
which the operator runs apart.

**Consequences** The reason is private plain text. Errors, the journal,
diagnostics and the pack export never carry it, but a home backup copies
the log like the rest of the home, so a reason that looks like a private
key or a license key is refused rather than make every later backup
fail. Line breaks, tabs, control characters, direction marks and other
hidden formatting characters are refused. Spaces that do not break, soft
hyphens and the joiners inside emoji are kept as typed. Times are the
clock's own, so after the clock is set back a later line can show an
earlier time; the order of the lines is the order of record. A clock
outside the dates the log reads back is refused before anything is
written. A pack file edited after the arm hides its history until its
bytes are put back; arming the edited pack uses the log of its own digest.
Moving a log aside keeps its lines in the moved copy, but the review no
longer shows them. The digests find mismatches in local files, not
forgery.

**Reversal** Remove the two routes and the module. The logs stay in the
home as plain text, and nothing else reads them.
