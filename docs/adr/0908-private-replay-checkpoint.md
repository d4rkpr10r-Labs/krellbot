# 0908 · Keep one private replay's paper account between checks

## Context and options

A paper run opens the operational store for each command, and the paper
ledger projects every row of its account again at each read. A replay runs
the same engine against a fresh store in a temporary folder. A position held
through a recording adds a row at each check, so a replay's work grew with
the square of its observations. Keeping a projection for paper runs, or
saving one in the store, would change the workstation store or its schema.
Keeping one only in memory, inside one replay, changes neither.

## Decision

Only `replay` builds the private engine, inside its temporary folder. Its
session refuses a folder that holds anything, creates the store file
itself and opens one connection for every command. It refuses use outside
the session or from another thread. The engine routes every ledger its
commands build through one hook, so every check reads one private account.
Workstation commands keep the base engine. It opens a store for each
command and projects the whole ledger at each read.

The private account keeps the last row ID it applied and a serialized copy
of the account at that row. A read restores a fresh copy, applies this
account's newer rows in row order with the ledger's own reducer, and
returns that copy. A caller that changes what it was given changes nothing
kept. Other accounts' rows are kept as stored text. Each family check gets
them again, in row order, as a full read gives them. The kept copy moves
past a row only once the row is committed: a read on the session's
connection outside a transaction, or on a read-only snapshot connection.
Rows of a transaction that rolls back are never kept. A connection whose
view began before the kept row gets the full read of its own rows. A
command that leaves
a transaction open, which only a failed COMMIT or ROLLBACK can do, ends the
replay. Any error from a command ends the replay, and the store closes
before its folder is removed. A partial index lists this file's unfinished
checks in primary-key order, the order the workstation's lookup gives.

## Consequences and reversal

The paper ledger only appends its rows. One writer gives them increasing
ids, and nothing updates or deletes a paper row, so the private copy equals
a full projection at the same row. The outbox and the run engine write
other rows of their own to the same temporary store, which the projection
never reads. A change that rewrites or removes paper rows would have to
drop the private copy first. Decisions,
cash and every hash stay those of the ordinary engine. A replay that holds
a position applies each ledger row about once. A replay that places many
orders still copies every order at each read, and the outbox still reads
the whole ledger for each order. Memory holds the account and other
accounts' rows, of which a replay has none. Removing the private session
restores the ordinary path. No stored data changes, so nothing migrates.
