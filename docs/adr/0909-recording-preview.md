# 0909 · Check a recording as its replay will, before running it

## Context and options

The price window's immediate summary reads a small recording as a string
in the browser. A large recording stays a browser file under ADR 0907, so
the panel learned nothing about it until a replay had checked every
observation and started to run. Reading it as a string, or normalizing its
JSON in the browser, would undo that bound and hide repeated fields from
the server. A second summary format could disagree with the replay.

## Decision

Add a session and CSRF protected preview of the recording file alone,
without a replay options line, for both sizes. It uses the import's route
handling and reader. It holds the import's single place from its first byte
until its checks end and obeys the import's limits, including 50 levels. It
stops at its next observation when its client leaves or the workstation
stops. It makes the replay's own checks of the recording, in the same order,
with a one-observation minimum. It answers once, after every check, with a
fixed set of coverage fields and the canonical digest. It sends no
heartbeat, because nothing runs after the checks. It calls no provider,
starts no ledger and saves nothing.

After a preview the panel sends that digest with the replay, so a file
whose contents changed in between is refused before any simulation. It
refuses an operator's expected digest that differs from the preview. A small
file is decoded as strict UTF-8, so the text checked and sent is the file's
own. Choosing another file drops the last one and its check, even when the
new file is refused. A replay still needs two observations.

## Consequences and reversal

A preview followed by a replay uploads and reads the file twice, and each
holds the import's place. Each request owns its temporary files, as an
import does. The digest identifies content, not origin. Only a digest
recorded independently before the file was chosen can detect earlier
changes. Removing the preview button and route leaves direct replay and the
optional expected digest as they were.
