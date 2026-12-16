# 1189 · Detect drift in the two study protocols

**Context** The comparison and first-decision studies require frozen
tasks and reviewed cases. A complete key sheet can still describe a
different start, answer or fixture after some sessions have run.

**Options** Rely on manual file comparisons at every session, store the
entire private packet with each response, or keep a local digest
separate from responses.

**Decision** The packet tool binds the ordered key cells, participant
task text, assignments and evidence mode at the first successful check
or collection. Check the digest and visible
receipt before every later session or report. Copies that omit hidden
files lose the marker but keep the receipt and fail the check.
Where native files can be kept together privately, verify every result
against its recorded hash each time. Retain manual verification where
files cannot be copied. Never freeze a cohort retroactively.
Withhold both report formats when both markers are gone. A stripped
copy looks like a legacy cohort. Require an independent declaration
via `--legacy-v1` in addition to consent verification for genuine
pre-freeze records. Reject that declaration on any surviving marker
or local evidence directory.

**Consequences** No personal information or additional responses are
stored with the digest. It detects accidental drift. It cannot prove
identity, consent or authenticity against replacement of the packet.
A human must still verify permission and equivalence before collection.
Report the checking method, including manual review of legacy v1 files.
The timing thresholds, consent, data schema and scoring rules stay intact.

**Reversal** Existing v1 readers can still read all retained sessions.
Keep each study on its original frozen protocol. Version any changed
protocol before starting a new cohort.
