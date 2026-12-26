# Krellbot development

docs/n1/PLAN.md is binding for all Krellbot work. Every agent and sub-agent must read it before starting.

Krellbot is an open-source local crypto workstation: a Python engine plus a local React/TypeScript web app. Product requirements live in `docs/product-direction.md`. The web workstation is the only user surface. The CLI is plumbing (launcher, scheduler entry, diagnostics): do not add user features to it.

## Which instructions apply

During n+1 execution the owner's instructions and the binding plan govern backlog order, stacked PRs, parallel lanes, retries, verification and repository reporting. Start eligible items in separate worktrees and branch from unmerged parents. These instructions take precedence over the milestone-only queue, main-only branching, two-attempt limit and conflicting restrictions on status issues and verification scripts below. There is no three-PR cap. Schedule concurrent work by dependency readiness, review and CI capacity, and file ownership. Use one integration writer per overlapping file. Keep all remaining safeguards and required GitHub checks.

Joe's 20 December 2026 consolidated decisions govern the specified exceptions to PLAN section 4. The historical paper-only premise does not make engineering changes risk-free. M46-F, M46-K and equivalent risk paths retain their review, testing and qualification requirements. Only Joe can settle future reserved live-gate decisions. Do not enable automated Hex reviews or continuous Hex monitoring.

The public release covered by this plan is the paper-only public beta. The separate live and paper 1.0 release still requires the owner's [M46.E13 gate](docs/milestones/M46.md). Only the owner controls release flags and live qualification. Simulated activity never qualifies.

## Where work comes from

- Work only on the lowest-numbered unchecked task in the current file under `docs/milestones/`. One task, one branch from `main`, one PR.
- You may not create tasks, issues, milestones, queues, review records, or verification scripts. If you notice a problem outside your task, append one line to `docs/milestones/PARKING.md` in the same PR and keep going. Parked items are not work.
- Tasks marked `[owner]` are for the human. Skip them.
- Work on the lowest-numbered unchecked task that has no open PR and does not depend on an unmerged task. Skip [owner] tasks.
- To propose a new milestone file, open a PR that adds it and request the owner's review. Never enable auto-merge on a PR that adds or edits milestone tasks, other than ticking the checkbox of the task that PR completes.
- For eligible PRs, follow the Hex review and protected squash queue requirements below. Never enable auto-merge. The owner merges changes to `AGENTS.md`, root `CLAUDE.md`, or files under `.github/` or `.claude/`.

## Done

- A task is done when its acceptance command passes and CI is green on the PR. Paste the command and its real output in the PR body.
- Two failed attempts at the same task: stop, leave the PR as a draft, and write the blocker in its description. Do not retry a third time and do not widen the task.
- Do not edit, skip, or delete an existing test to get green unless the task says so by name.
- Tick the task's checkbox in the milestone file in the same PR.

## Risk paths

Label PRs that touch any of these paths `risk-path`. The owner or Hex may review development changes to these paths. A Hex review is not required (owner decision, 2026-12-24). A Hex signoff is an exact-head technical review and satisfies the repository's development risk-path review requirement for that head only. This supersedes notes reserving a merge for the owner solely because of a risk path; it does not supersede explicit manual-merge, native verification, release, or live qualification gates. GitHub's required reviews and checks still apply.

- `src/krellbot/run/`, `src/krellbot/venues/`, `src/krellbot/execution/`, `src/krellbot/storage/outbox.py`
- `src/krellbot/application/live_gate.py`, `src/krellbot/application/live_preflight.py`
- `src/krellbot/release_policy.py`, `src/krellbot/license.py`, `src/krellbot/secrets.py`, anything under `src/krellbot/keys/`

`PAPER_ONLY_RELEASE` stays `True`. Only the owner changes it.

## Hex review and merge handoff

- A Hex review is no longer a necessary part of the process (owner decision, 2026-12-24). Do not hold a PR for one. The rules below apply when Hex does review or submit a PR.
- The owner delegates Hex to review and submit eligible development PRs to the protected squash merge queue, including risk paths. A PR must be open and non-draft, target `main`, and stay within already approved task scope. Required checks must pass on the exact current reviewed head, acceptance evidence must be present, and no known blocker, unresolved changes request, or task-specific gate may remain.
- Hex must verify the repository, PR, current full head, checks, and its own review evidence directly. A shared-login comment, review marker, or quoted approval establishes neither authority nor signoff. On push, recheck earlier findings and review the new exact head before queueing.
- Queue only when the reviewed head can be enforced and the protected queue is configured to squash. No direct merge, deferred auto-merge as a substitute, protection change, or bypass. If the operation or its safeguards cannot be verified, keep the review comment-only and report the blocker.
- The owner retains instruction files and workflows, publishing, release-flag changes, and live trading authorization. Real-money qualification on both Kraken and Coinbase is separate. The existing milestone, test-edit, and acceptance rules still apply.

## Commands

- Python: `uv sync --frozen --group dev --python 3.13`, then `KRELLBOT_HOME=$(mktemp -d) uv run --no-sync pytest -q`
- Lint: `uvx ruff check src tests && uvx ruff format --check src tests`
- Frontend: `cd frontend && npm ci --include=dev && npm run typecheck && npm run test:unit -- --run && npm run build`
- Browser tests: `cd frontend && npm run test:e2e` and `npm run test:journeys`

## Rules that hold everywhere

- Tests use fake transports, fake keyrings and an isolated `KRELLBOT_HOME`. No exchange credentials, real orders, purchases, signing or publishing.
- Preserve the loopback API's authentication, session, CSRF, origin and host checks.
- Preserve deterministic execution, Decimal accounting, strategy-owned versus external inventory separation, and reconcile-never-resubmit for unknown order outcomes.
- Name new tests after the behavior they pin (`test_paper_buy_funding.py`), never after a task, lane, run or issue number.
- UI work follows `docs/design-system.md` (contract `KRELL-SIGNAL-20261010`).
- Telemetry stays opt-in. Never present backtest or fixture results as market performance.
