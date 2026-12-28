# 0717. Study a checked Research fill's depth, delay and queue

## Context

The Research check (ADR 0715) walks one fill on one recorded book. The
depth study (ADR 0714) varies depth, delay and queue, but only for an
order typed against one of the pair's newest snapshots, at the paper
venue's fee. Retyping a checked fill loses its exact quantity and the
run's fee, and the book it used may no longer be among the latest 64.

## Decision

A depth-fill request may carry a `research` reference: job ID, bar time,
run ID, receipt digest and the checked book's digest. The route refuses a
malformed reference, or one sent with a limit, before it reads anything,
as it refuses its other fields. Before each estimate the server runs the
bar's check again from the run's own records, with every ADR 0715 refusal
(a confirmation run, a declared holdout, records that do not check out).
The check must still compare exactly the requested side, quantity text,
book sequence and book digest, for that run, receipt and market. Only then
is the book read by its sequence, whatever its age, and its digest must
still match. A book replaced or removed since is refused, never swapped.

The fee is the run's rate. The zero-delay rows use the checked book, and a
delay counts from the bar's open, so a delayed row's recorded delay is
measured from the open. The reference sits inside the receipt and its
digest. Nothing is written. The workstation shows an answer only when it
echoes the reference, the book digest and the run's fee.

An order typed by hand still uses only the pair's latest 64 recordings.
`GET /api/v1/paper/depth-fill/snapshots?venue=&pair=` lists them oldest
first, with sequence, recorded time and gap kind: one read through the
primary key, at most 64 rows, off the event loop, behind the read gate,
`no-store`. Any other query or a body is refused. An unreadable archive
answers 409, and so does one that is not a regular file, which is never
opened, as in ADR 0715. Times stay as recorded, so a clock that stepped back
shows an earlier time on a later row. A failed read is listed but cannot
be chosen. A listed snapshot that has left the latest 64 is refused.

## Consequences and reversal

Research opens the existing study under a compared check, with the fill,
book and fee fixed. It keeps them, and anything typed, while the panel
checks again. A reload closes it. A quantity with more digits than the
study takes is not carried, so nothing is rounded. Each result walks
recorded books for that order alone or, with depth shared in arrival
order, for identical copies of it after a hypothetical order ahead. It is
never a real fill and changes no backtest, balance, run or order.
Removing the field, the listing route and the opener reverses the change.
Receipts without the field are unchanged.
