# 0611 · Keep MCP proposals separate from execution

Writing a forecast or limit directly would change the denominator or active
risk policy. A transient message loses experiment evidence on restart. Reuse
the supported validators, apply the frozen holdout and keep only versioned
proposals in a separate, private directory. Replace atomically under a digest
derived from the complete proposal. Reject unsupported shapes even when a
local file is resealed.

No loader for strategies, declarations or risk settings reads this directory.
A diagnosis records a review target. An experiment stores its full manifest,
requires original data to verify and never accepts provenance on trust.
Operators must still enter any change through the relevant local control.
Remove the draft registrations to reverse this feature. Existing drafts
remain local and inert.

### Bound the local review backlog

Allow 256 distinct proposals and 256 MiB of stored file content per home,
whichever fills first. This accommodates four maximum-size experiment
manifests while limiting directory scans for small requests. Serialize
admission and replacement with the same local writer lock. Existing
identical proposals remain readable and repeatable. Never evict a proposal
by age or overwrite a modified file to make room. An operator can archive
reviewed records offline. The agent receives no removal or promotion tool.

### Interrupted writes

Stage in a private sibling directory on the same filesystem. A process
exit either side of the atomic rename can leave staging data. It cannot
add a directory to the admission scan. Refuse split filesystems and keep
rejecting unexpected directories in the store. Automatically deleting
unknown entries could erase operator data. With all writers stopped,
operators can inspect private `.proposal-stage-*` directories in the home
and remove confirmed abandoned staging data. Treat it as sensitive.
