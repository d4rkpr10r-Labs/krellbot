# Research smoke on #962

The [hosted job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49306101508/job/151710864222)
on `581ff6ae39e271a3e0a6266c7f2ac2a3dfe6c71b` was cancelled in
dependency provisioning. Preparation began at 15:12:16 UTC on December
14, 2026. Ubuntu was still downloading Chromium system dependencies
from its Azure mirror at 15:27:10 UTC. The job cancelled preparation at
15:27:16 UTC, during `playwright install --with-deps chromium`. GitHub
skipped the comparison step. The hosted job produced zero timings.

## Offline diagnostic on the same source revisions

A fresh pair of worktrees used control
`b528458b376cfd99b0a74deddb2e1c80fa9f280e` and candidate
`581ff6ae39e271a3e0a6266c7f2ac2a3dfe6c71b`. The local check copied the
candidate observers and NS20 spec into the disposable control, as CI
does. Both used frozen dependencies from the offline cache and the same
cached Chromium. The benchmark used isolated paper homes and synthetic
input. This diagnostic ran on shared Linux and does not fulfill the
hosted check or the fixed-host requirement.

From the two prepared worktrees, run the existing comparison with a new
private output path for each side.

```sh
(cd control && .venv/bin/python -m bench.runner "$RESULTS/control.json" --smoke)
(cd candidate && .venv/bin/python -m bench.runner "$RESULTS/candidate.json" \
  --smoke --against "$RESULTS/control.json")
```

The exact candidate passed 15 Python benchmark and history cases and
seven Vitest cases for history envelopes and keyboard navigation. Both
Chromium cases passed. All four correctness hashes and both
navigation identities matched. The timing comparison failed on warm
visible-result time. This was the only local comparison attempt.

| Submission | Control | Candidate | Change |
| --- | ---: | ---: | ---: |
| Cold | 32.514 s | 29.956 s | −7.867% |
| Warm | 34.731 s | 43.124 s | +24.166% |

The warm server compute stage increased from 23.901 s to 31.608 s,
accounting for 7.707 s of the 8.393 s added. The engine source tree
`b863ef8926dd6fdd8532760b78f7e91fdb60a116`, both dependency locks,
synthetic input and workload observers were identical. The production diff
only adds the selected bar timestamp to a frontend DOM attribute. The
result therefore leaves the local warm gate failed and does not identify
an actionable application change. A successful hosted comparison still
requires Chromium dependencies to provision within the existing job
limit. Fixed-host qualification still requires its dedicated runner.

- [Control JSON](smoke-962-b528458b.json) · SHA-256
  `fd975fd4d90068ea6220e21f49d7349b0135f5d0dcb83625580094dd6f063dcf`.
- [Candidate JSON](smoke-962-581ff6ae.json) · SHA-256
  `913c5dacd8668833d63aa46a9f262c844159a75da4899f69db211dba3af22ef1`.
