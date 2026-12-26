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
