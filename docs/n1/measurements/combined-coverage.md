# Combined checkout coverage for 237 open PRs

Every changed product and test path was present. This comparison of
tracked sources is independent of CI and approval.

The audit compared c063d0cf699ae3c8534e5818418bf24ee0ba4655 (tree
92c29f4dbda256d72a73e5c95f31bb3aa0d9eab1) with the 237 head revisions
in p14-after.json relative to 19cf7cae. At verification all 237 local
origin tracking refs matched the listed heads. The SHA-256 of compact
JSON mapping PR number to head in numeric order was
cf19b1345c61d3c9f032bd23c8efda0575b17f9a2911d04ee78e6b5fab5b219c.

The audit reconstructed 719 commits, including 215 pre-existing merge
commits in the branch histories. It compared each
change against all parents. A terminal edit differs from each parent
and has no descendant edit on that path. Independent terminal edits
with identical Git mode and object ID count as one version.

| Area | Paths | One version, exact match | Multiple, matches one | Composite |
| --- | ---: | ---: | ---: | ---: |
| src | 164 | 140 | 4 | 20 |
| tests | 234 | 234 | 0 | 0 |
| frontend | 331 | 312 | 8 | 11 |
| bench, including README | 42 | 41 | 0 | 1 |
| scripts, attributes, package metadata and lock | 16 | 15 | 0 | 1 |
| Total | 787 | 742 | 12 | 33 |

All 652 additions and 135 modifications are present. Of 133 frontend
unit files, 41 browser specs, one snapshot and three journey files,
only ResearchView.selectedBarDecision.test.tsx had different terminal
versions. The composite adds 30 lines to one and 10 to the other with
no deletions. No conflicting change to AGENTS.md or the two .github
paths was found. Each matches its single terminal version.

On the shared code paths, a second check used unique trimmed lines
with at least ten non-whitespace characters, excluding comment prefixes.
Of 134 terminal additions absent from the combined tree, 133 had a
later removal of that addition in the same file's history. The remaining
CLI usage line has the same 32 command alternatives as #1132 in a
different order. The retained scroll setter belongs to selection
recentring. Scrolling and keyboard movement still use followScroll.
Of 17 choices of one parent over another edited version, the only
substantive line needing inspection was the result route. It passes
fill models into result_response_for, which returns the merged body
with the original cache policy and HTTP status. These checks are
heuristic and cannot establish behavioral equivalence.

From a45c256f to c063d0cf, 32 files changed, with 1,203 added and 59
removed lines. The audit matched 58 of 65 zero-context hunks exactly to one or
more PR commits by path, line sign and order. All seven other hunks
are in files whose complete final blobs match the corresponding head
in #1119, #1112 or #1117. They include the combined runner corrections
and the guarded call inside the conditional save.

## Documentation reconciliation

The local bench/README.md omits #1123's reference verification paragraph
and command (d35af302 lines 184–203) and has a stray sentence at line
233. The PR itself contains the text. Walk-forward code, tests and ADR
1122 are present. All 41 missing paths are reports, 34 in docs/n1/reviews
and seven in docs/n1/measurements. Use #1122 for current reporting.


The local handoff restores the complete #1123 instructions and removes
the stray fragment in 65b21a86. Its only change from c063d0cf is to
bench/README.md. The study recheck passed against the original hashes.
The next handoff revision 9193cbd4 applies the separate #1119 collector
cleanup change, its tests, runbook and ADR. All four files match 609bc744.
This comparison predates the updated #1122 report itself. Neither the local
rehearsal nor the Git merge commits in these branch histories represent a
PR landing on main.
