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
