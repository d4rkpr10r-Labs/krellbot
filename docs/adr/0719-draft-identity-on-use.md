# 0719. Keep a saved revision bound to its original strategy

## Context

A duplicate bundle entry used to bypass lint when a revision file was
already present. The saved draft's filename alone could also label
different content after a file replacement. Rechecking the digest before
opening the file a second time would leave the same problem between reads.

## Decision

Read the revision bytes and their metadata together. Check the exact SHA-256,
canonical encoding, strategy ID, revision ID, schema and state. Derive the
strategy format from its bytes. Editing, validation, duplicate handling,
research and paper deployment require this binding. A true eligibility
flag still requires a validated or deployed state and a supported strategy.
Bundle review applies lint to duplicates. A changed sibling blocks export
of the full strategy.

Use the same checked document for market selection, run identity, portfolio
preparation, sweeps and execution. Agent research checks its own bounded
read. For a paper arm by revision the workstation passes the approved bytes
through the existing content-addressed snapshot writer after the paper
policy and freeze checks. The source path still determines licensing.
A snapshot alone grants no agent permission and starts no account.

## Limits and reversal

This detects accidental replacement and inconsistencies. Local files do
not attest to their author's identity. Restoring a complete, matching pair
restores access. Existing revision IDs, receipts and direct file requests
keep their formats. No migration, live execution change or implicit
validation on import is needed. Reverting these checks would restore the
old behavior for subsequent commands. Existing paper snapshots remain
ordinary content-addressed strategy files.

A changed file at a previously validated revision can still appear in
Krell's confirmation card. The risk is unknown. Only the fingerprint
reaches the ticket, with no executable snapshot. Confirmation consumes
the ticket and refuses the changed revision, even for a well-formed
replacement. A change after the card was opened invalidates that ticket.
External MCP calls cannot use this display path.
