# 1187 Read the current editor document once

## Context

Opening a saved pack parsed the same JSON four times. A file import and
Save repeated the duplicate-field check and the conversion to a readable
form. A request can also finish after a newer file replaces the draft.

## Options and decision

A cache keyed by text would retain old strategy documents. Keep a single
snapshot of the current editor input instead. Derive the checked pack and
form from the exact text together. Keep invalid text paired with a missing
pack so Save cannot reuse an earlier valid document. A failed file read
still leaves the existing editor input alone.

Give each Save request its own deep copy. Preserve the original text for
the revision callback, the existing single-flight and draft lifetime
checks, and the separate working form for incomplete edits. File selection
and stale-read detection still use the same FileReader and token.

## Consequences and reversal

The editor keeps no history of parsed documents. Draft identity, duplicate
rejection, validation and export checks are unchanged. The change reduces
repeat work. It does not establish a timing guarantee. If a future parser
needs more context, extend the inputs to this derivation or return to
independent checks while retaining request isolation.
