# 0710. Opt-in 16-fold walk-forward grids

## Context

The default walk-forward allows 8 folds and 64 trials a fold. That is too
small for some sensitivity studies. A larger grid also rewrites the whole
ledger and folds document after every trial. In one measured fold of 256
trials, that wrote 75 MB for a 433 KB result.

## Options and decision

A larger pack grid would change inspection and lint limits for every
consumer. We keep those limits. A request may send `profile: "expanded_v1"`.
It then allows 16 folds and 256 trials a fold. The pack still declares at
most 64 variants, so the extra trials come from up to nine cost scenarios.
Selection, the 15-minute limit, the windows and the holdout rules do not
change. A request without the profile reads, writes and serves the same
bytes as before.

Each expanded trial writes one progress file with the repo's atomic write.
A file holds the block of at most 16 trials that the trial belongs to. Its
name is `progress-<fold>-<first index>.json`, from whole numbers only. A file
is capped at 1 MiB, written and read. One that would be larger is not
written; the job makes a full save instead. So does a write that fails. Each
fold boundary writes the full ledger and folds document, then deletes the
progress files. A read uses only the progress files of the fold the last
good full save left in flight. So after a full save fails, each trial also
tries a full save until one works.

A read takes the last full save, then the progress files of the one fold in
flight. Then it reads the folds and the ledger again, in that order, and uses
them. A full save that deleted a file the read missed is in that second read.
The job writes the ledger first, so the ledger read last is never behind the
folds. So a read never shows fewer trials than one that ended before it. No
clock, retry or lock is involved, so coarse file times do not matter. One
exception: on Windows, reading a progress file while the job replaces it can
fail, so a read of a running job can show fewer trials for a moment.

A file is used whole or not at all. It must pass every check first: a
regular file, size, format, digest, job, fold, position, and each row
against the planned trial, the saved row and the ledger record. A file that
fails is ignored. Rows are used only as a gap-free run from the first trial.
The fold then reads as an uninterrupted run had recorded it at its last good
trial. An interrupted job never resumes.

## Consequences and reversal

An expanded study takes much longer and uses more memory and disk. In one
measured run, 4 folds of 256 trials on 2,000 bars took 54 seconds and peaked
at 104 MB. More trials raise the chance that the best one won by luck. The
option says so.

While full saves work, a crash loses at most the trial in flight, as in
the default profile. While they fail, it loses no more than the default
profile would. A damaged progress file loses the trials it held, not the
walk-forward. The digest catches damage, stale and foreign files. It does
not stop someone who can write the home folder, who could edit the full
save too.

Clearing the checkbox restores the default limits. Readers keep showing
expanded results by their profile even if new expanded requests stop.
