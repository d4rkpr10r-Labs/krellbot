# Selected-bar evidence across the two research branches

**Owner decision before editing existing tests.** Allow the two exact
wording updates in the [proposal](research-wording-proposal.patch) when the
corresponding code lands. The inspector change belongs with #1153. The
trace test changes only when both features are present. Neither updated
assertion is in the active branches. The earlier wording and upgrade
fixture decisions on #1153 remain separate.

## What failed

* [#1152](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152) at `01b87f02110c36da9c4cf09732ef4e1695bfce7d` keeps selection offsets, keyboard focus, virtual rows, precise stops and batch defaults.
* [#1153](https://github.com/d4rkpr10r-Labs/krellbot/pull/1153) at `493730758796c2a755d5463e047e3b013482e245` distinguishes a scheduled trade from an observed fill. It requires unique timestamps for matching. Its expanded inspector still says “No simulated fills on this bar.” The summary correctly warns that the archive might omit fills.

In a disposable checkout `git merge-tree --write-tree 01b87f02 49373075`
reported conflicts in ResearchView.tsx. The [local resolution](research-join.patch)
retains the trace controls, uses the timestamp lookup for a prior buy
and unique timestamps for the next fill. The shared test setup in
`ResearchView.traceWork.test.tsx` expected “No fill on this bar.” Both
trace cases stopped at that stale wording before reaching their work-count
assertions. TypeScript passed. 536 tests passed and two failed.

## Proposed resolution

Use the same complete message in the inspector and the selected-bar summary.
Require that text in `ResearchView.barAndFills.test.tsx` and the trace setup.
Reject the old claims and distinguish a failed read. Keep the exact read
counts, amounts, fees, selection and scroll assertions.

For local reproduction only, use an isolated index and check the input tree
before applying either zero-context patch with `git apply --cached --unidiff-zero`.
The source argument spelling above determines the conflict markers. Stop on
any tree mismatch. No patch is suitable for direct application to a single PR.

| Stage | Verified tree |
| --- | --- |
| Git conflict | `144f8cd0a3f592da37d4487e70c0771a1ae8a925` |
| ResearchView resolution | `37dd3e962d461cf52886ec6656d5fd7880656ea9` |
| Wording proposal | `e87d03d12c12963e79c1c2020f758da1ffef7556` |

From frontend run `npm run typecheck` and
`npm run test:unit -- --run --maxWorkers=2 src/features/research`.
The proposal passed TypeScript and all 538 tests across 55 files. jsdom printed three unsupported document navigation notices on both runs. These are functional checks. The integrated navigation p95 remains
741 ms against the 250 ms target.
