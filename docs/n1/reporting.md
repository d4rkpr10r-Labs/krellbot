# Daily reporting

Start each PR with the repository pull request template. Keep the parent acceptance
test and outstanding work explicit. Use the same fields for drafts and stacked PRs.

At each daily report, capture metadata for all n+1 branches, then run the status
generator from the repository root. Use the reporting date, measured benchmark
deltas and current blockers, including what continued in parallel.

```sh
gh pr list --state all --search 'head:n1/' --limit 1000 --json number,headRefName,isDraft,state > /tmp/n1-prs.json
python scripts/n1_status.py /tmp/n1-prs.json --date 2026-12-13 \
  --update-trace --waiting "Owner review of the instruction change and benchmark workflow." \
  --benchmark 'Matched baseline in progress.' \
  --blocker 'Reviews pending. Independent lanes continue.'
```

Review the generated STATUS.md, commit the snapshot, then mirror it into the pinned
**n+1 status** issue. Check for additional ADRs on unmerged branches. The script
only reads repository data and the supplied snapshot. It never edits the ledger,
pushes code or posts publicly. Pass each benchmark and blocker as a separate flag.
A PR in a lane means work has begun. Only a traceability cell containing
`Met with evidence [description](link)` certifies a Delta outcome. An unmerged
closure never implies completion. At a wave boundary publish the per-item report
under `docs/n1/waves/` as required by the plan.

Use one `--decision` per ADR on an open branch, with a link to the reviewed commit. The `--update-trace` option writes the individual PR states and links without changing Appendix A or roadmap acceptance. Review the diff against the published PRs before committing.

## Wave evidence

Check the [first](waves/0.md), [second](waves/1.md), [third](waves/2.md) and
[fourth](waves/3.md) wave tables while work is in flight. Refresh at each wave
boundary and before closing the program. For each item read the linked probe and
PR results against the exact acceptance line. Update the observation and any
remaining gap in `waves/evidence.json`. An observation describes evidence from
the named check. A newer revision still needs its own verification.

```sh
git fetch origin 'refs/heads/n1/*:refs/remotes/origin/n1/*' refs/heads/main:refs/remotes/origin/main
gh pr list --state all --search 'head:n1/' --limit 1000 \
  --json number,headRefName,headRefOid,state,mergeCommit > /tmp/n1-audit-all.json
jq '[.[] | select(.number as $id | [1177, 1178, 1179, 1181] | index($id) | not)]' \
  /tmp/n1-audit-all.json > /tmp/n1-audit.json
python scripts/n1_waves.py /tmp/n1-audit.json --date 2026-12-28
```

The four exclusions are M42/M46 pull requests that use the same branch prefix.
Compare the candidate list with the checked inventory on [the pinned n+1 issue](https://github.com/d4rkpr10r-Labs/krellbot/issues/918)
before generating reports. Resolve an unfamiliar branch against the backlog
before deciding whether it belongs. Use the reporting date. Resolve missing Git
objects by fetching the corresponding
pull request refs. Check any missing primary, closure or off-main merge against
the actual patch on main. Record the full replacement evidence if an approved
larger PR carried the change. Check working behavior on main before certifying
any Appendix A dimension. The report writer reads Git objects and writes the
four Markdown tables only. It never modifies approvals, test gates or deferrals.

## Publish a single dated snapshot

Run from a trusted reporting checkout. Update `observations.json` with measured
results, corrections, blockers and actions only Joe can take. Keep historical
misses and machine limitations visible. Check each observation in
`waves/evidence.json` against the cited probe. The report date below is UTC.

```sh
set -eu
report=$(mktemp -d)
git fetch --no-tags origin 'refs/heads/n1/*:refs/remotes/origin/n1/*' refs/heads/main:refs/remotes/origin/main
gh pr list --state all --search 'head:n1/' --limit 1000 \
  --json number,headRefName,headRefOid,isDraft,state,mergeCommit > "$report/prs.json"
python -m scripts.n1_snapshot "$report/prs.json" --date "$(date -u +%F)" \
  --notes docs/n1/observations.json --ref "$(git branch --show-current)" > "$report/issue.md"
git diff --check
git diff --stat -- docs/n1
```

Review the generated traceability, all four wave reports, release comparison,
status and issue body together. The issue uses the reporting branch for links.
Publish the reviewed commit before refreshing pinned issue #918. A run from
detached HEAD must name the intended published ref explicitly. Do not reuse a
prior output after an error. The command never edits the plan, ledger, GitHub
state, tests or workflows.

An in-flight parent may include a primary already merged. Off-main means the
merge commit cannot yet be found in main's history. Check squash replacements
and probe changes directly before recording delivery. The funded row only
describes the exact revisions in the linked source comparison. No other
Appendix A row closes automatically. See [ADR 0039](../adr/0039-daily-publication.md).
