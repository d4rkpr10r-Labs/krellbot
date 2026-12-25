# 0625. Keep an active paper run's exits when its strategy file cannot be read

## Context

A numbered paper arm already keeps a copy of its armed bytes, named by their
digest, for the exit-only manager a Stop leaves ([ADR 0035](0035-managed-paper-exits.md)).
While the arm was active, its tick read only the strategy file. A missing or
unparseable file gave it no rules: the holding time, the pack exit, profit
sales and the trail stopped, and only the stop recorded at entry remained.
A folder, bytes that are not UTF-8, deep nesting or a JSON value that is not
an object failed the whole tick. An online tick or a typed close without the
file read no candles. The arm read the file three times, so a file changed
during arming could become the digest and the kept copy unchecked.

## Options and decision

Following the copy whenever the file's bytes differ from the digest would
undo how a run follows an edited plan: a changed plan cancels a waiting
limit ([ADR 1004](1004-timed-paper-orders.md)), and progress the edit no
longer fits holds sales ([ADR 1002](1002-scaled-paper.md)). Keep that.
Follow the copy only while the file is missing or is not a regular file of
at most 1 MiB holding a UTF-8 JSON object, the bound the revision apply and
the running-revision comparison already read the armed file with. The copy
is read once and must match the digest. The stop, exits, timed sales and the
candle timeframe then come from it, for ticks and for a typed close. New buys
are held with `strategy_file_unreadable` until the file can be read again.
With no matching copy nothing is guessed: buys are held with
`strategy_rules_unavailable` on every bar and the stop recorded at entry
protects the position. An online tick then reads no candles and journals a
fetch error, as it does today for a missing file. A stopped run reads its
copy only while it matches the digest, else the copy of that digest in the
current home. A paper arm reads its file once and keeps those bytes.

## Consequences and reversal

Live arms and paper arms saved before arm numbers read their file as before.
A paper arm of a folder, a pipe or a file over 1 MiB is refused. The status,
comparison, position-age and fleet readers still read the file alone. To
reverse, read the file alone again; kept copies and records stay compatible.
