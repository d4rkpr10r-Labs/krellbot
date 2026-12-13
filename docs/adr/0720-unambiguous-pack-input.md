# 0720. Require unique fields before a pack becomes a draft

## Context

A browser or request parser can accept two loss limits in one object
and keep only the last value. The strategy validator then receives a
different instruction from the one the author may have reviewed.
Escaped names such as `max_\u006coss` decode to the same field.

## Decision

Use the existing strict bundle parser for authenticated draft creation
and editing. The editor and the Markets event form check their original
JSON text before creating a preview or sending a command. The browser
compares the number of object members in the parsed tree to the number
of member separators outside strings. Valid input with unique fields
has equal counts. A collapsed duplicate always lowers the first count.

## Consequences

Repeated names in separate objects are valid. Duplicate fields, invalid
numbers and ambiguous nested risk or order instructions require a corrected
file. Refusals do not quote file contents. File selection stays local and
never submits a command. Existing identifiers, saved revisions and valid
bundle formats keep their semantics. Reverting these checks would again
permit a browser to discard fields before the server could inspect them.
