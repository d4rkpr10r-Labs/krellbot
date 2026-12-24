# Immediate Start in the paper tour · 16 December

[Hosted Chromium](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49809435916/job/153462232424)
on `5433de8a7bcebad7a4f186c9f54860bfbe76f01e` failed at
`frontend/e2e/workspace-setup-tour.spec.ts:292`. After skipping the wizard,
opening the tour from Workspace and pressing Start on step four,
`paper-status-entries` did not appear within 20 seconds.
[frontend-test-results](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49809435916/artifacts/17007042408)
had SHA-256 `6038bb8915c3b9e2c0573315aacd3fe58c43ac0491a0c7ce6d58012b14a91dd6`.
The snapshot showed the educational Dual MA crossover, Kraken SUI/USD,
an enabled Start and neither a refusal nor active status. All four unchanged
tour scenarios passed locally on that revision. The hosted failure still stands.

## Review the code separately from the batch index

[The UI commit](https://github.com/d4rkpr10r-Labs/krellbot/commit/a6887e186aaf241fd314e2eaa7cad583080fbafd)
addresses a reproducible way to reach that screen. A click on the first
enabled render could start comparison before the form reset its generation.
The passive reset discarded the matching reply. The first-commit test
returned a hold before the fix. Resetting in a layout effect makes the
generation current before interaction. Changing the strategy while comparison
is pending still holds the start. There is no second submission or timeout
change. The snapshot cannot identify the precise ordering on the hosted runner.

From frontend on the UI commit, 401 tests passed with
`npm run test:unit -- --run --maxWorkers=2 src/features/paper/ArmedRecordsList src/features/onboarding/WorkspaceSetupTour src/features/paper/StatusPanel`.
`npm run typecheck` passed. All four unchanged desktop and mobile tour
scenarios in `e2e/workspace-setup-tour.spec.ts` passed in 25.1 seconds with
local Chromium and a fresh guarded source server. Fresh hosted CI and Hex
review remain required. This does not verify a packaged beta.

## Scope and independent replay

The owner’s instruction to repair CI failures in the affected PR is the
basis for carrying this fix on [#1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122).
Review the [two-file UI commit](https://github.com/d4rkpr10r-Labs/krellbot/commit/a6887e186aaf241fd314e2eaa7cad583080fbafd)
separately. Its only production change moves the existing comparison
reset before interaction. The other file adds the two first-commit cases.
The review-order decision covers neither production behavior nor test changes.

For an independent source check, apply just that commit’s binary diff to
[main at 4d870245](https://github.com/d4rkpr10r-Labs/krellbot/commit/4d870245fbcc574eec16ff3a3da6964f5c866ed4).
The resulting local tree was `2176e379573f3143371e613edf394fad52089360`.
Its diff from main matched the original patch byte for byte. On this
tree the same unit selection passed 401 tests, TypeScript passed and the
four original tour scenarios passed in 26.0 seconds with system Chromium.
This check used no reporting changes or beta package. It does not add the
fix to the pinned beta candidate or establish a native result.

## One implementation across batches 22 and 34

[Batch 22](../reviews/22.md) owns the production change in
[#1075 at bbad62589d](https://github.com/d4rkpr10r-Labs/krellbot/commit/bbad62589da6c63bd48d142045ae8157c236e1a2). The production hunk of
[a6887e186a](https://github.com/d4rkpr10r-Labs/krellbot/commit/a6887e186aaf241fd314e2eaa7cad583080fbafd)
in [batch 34](../reviews/34.md) is superseded. It remains in the independent
branch until the dependency lands so the branch can run its own tour.
Do not replay it on top of the landed reset.

Keep the owner's complete ArmedRecordsList.tsx including the freeze import
when resolving these two conflicts. Keep StatusPanel.arm.test.tsx from
#1075 for the actual one-shot arm request, and ArmedRecordsList.firstCommit.test.tsx
from #1122 for both a valid comparison and a strategy change in flight.
Recheck any intervening edits against the actual squash before resolving.

Local tree `0dc2ac50df19706bbac3bfbc548dfd090a6bc2c4` combines
`bbad62589da6c63bd48d142045ae8157c236e1a2` with `88f67b515d32d705417801242d164900fcb25b66`.
The hook and both test files matched their originating blobs exactly.
419 UI tests passed across ArmedRecordsList, StatusPanel, WorkspaceSetupTour,
PositionAgeHandoff and EntryFreeze. TypeScript passed. All four unchanged
tour scenarios passed in local Chromium. No native package result or
shared-writer approval follows from these checks.
