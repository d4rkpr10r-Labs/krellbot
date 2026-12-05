# Contributing to Krellbot

Krellbot is a Python engine plus a local React/TypeScript workstation. The
workstation in the browser is the only user surface. The `krellbot` command
is plumbing: it installs and launches the workstation, runs scheduled ticks
and prints diagnostics. New user features go in the workstation, not the
command line.

- What the product is for, and what it must never do:
  [docs/product-direction.md](docs/product-direction.md).
- Planned work, in order: the files under [docs/milestones/](docs/milestones/).
- How people are expected to treat each other here:
  [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Before you start

- **A security problem** (a key that could leak, a way past the live gate,
  a way into the local API from another site or machine): do not open a
  public issue. Report it privately from this repository's **Security** tab
  (**Report a vulnerability**). This is the one route for a security
  problem. GitHub's **Report content** is for scams and harassment, as the
  [code of conduct](CODE_OF_CONDUCT.md#how-to-report) says.
- **A bug:** open an issue. Say what you did, what you expected and what
  happened, with the version and your operating system. Never paste an
  exchange key, a secret, a licence key or an account id, in an issue, a
  log or a screenshot.
- **A strategy pack:** community packs live in their own repository. See
  [docs/community.md](docs/community.md) and
  [docs/pack-format.md](docs/pack-format.md).
- **A change to the code:** keep one change to one pull request. A small
  pull request that does one thing is reviewed sooner than a large one.

## Set up

You need Git, [uv](https://docs.astral.sh/uv/getting-started/installation/),
Python 3.13 (uv can download it) and Node.js 24 with npm.
[Build from source](docs/cli.md#build-from-source) has the full steps.

```sh
uv sync --frozen --group dev --python 3.13
cd frontend && npm ci --include=dev
```

## Run the checks

Run these before you open a pull request. CI runs the same ones.

Python tests. Each run gets its own empty `KRELLBOT_HOME`, so the tests
never read or write your real workstation data:

```sh
KRELLBOT_HOME=$(mktemp -d) uv run --no-sync pytest -q
```

Lint and formatting:

```sh
uvx ruff check src tests && uvx ruff format --check src tests
```

Frontend type check, unit tests and build:

```sh
cd frontend && npm ci --include=dev && npm run typecheck && npm run test:unit -- --run && npm run build
```

Browser tests, from `frontend/` after the build:

```sh
npm run test:e2e
npm run test:journeys
```

CI runs the Python suite on Linux, macOS and Windows, with Python 3.10 and
3.13. A change that passes on one platform can still fail on another, most
often through paths, line endings or file permissions.

## Tests

- **No real money, no real accounts.** Tests use fake transports, fake
  keyrings and an isolated `KRELLBOT_HOME`. A test never uses exchange
  credentials, places a real order, makes a purchase, signs anything or
  publishes anything.
- **Name a test after the behaviour it pins:** `test_paper_buy_funding.py`,
  `test_a_failing_funnel_post_never_breaks_checkout`. Never name it after a
  task, an issue, a pull request or a CI run.
- **Do not edit, skip or delete an existing test to get green.** The only
  exception is a test that the task you are working on names. If your change
  has to alter what any other existing test pins, ask first, in the issue or
  a draft pull request, saying which test and why. Change it only once a
  maintainer agrees, and list every such test edit in the pull request with
  a link to that agreement.
- **A bug fix comes with a test** that fails without the fix.

## The release flag

`PAPER_ONLY_RELEASE` in `src/krellbot/release_policy.py` is `True`. While it
is, no entry point (the workstation, the command line, a scheduled tick or a
venue adapter) can place, cancel or edit a real order, whatever the
environment, stored keys or authorization files say.

- Do not change it in a pull request. Only the owner changes it, as a
  release decision.
- Do not add an environment variable, a config file or a UI control that
  lets a real order through while the flag is `True`.

## Rules the engine keeps

A change must keep all of these:

- **Deterministic execution.** The same declared inputs give the same
  decisions.
- **Decimal accounting.** Balances, fills, fees and order quantities are
  `Decimal`, never `float`.
- **Separate inventory.** What a strategy bought is kept apart from what
  the person already held at the venue. A strategy never sells more than its
  own fills gave it, even when the account holds more of the same asset.
- **Reconcile, never resubmit.** When an order's outcome is unknown, the
  engine asks the venue what happened. It never sends the order again.
- **The local API stays locked down.** Keep its authentication, session,
  CSRF, origin and host checks.
- **Telemetry stays opt-in.** Nothing is sent until the person turns it on.
  See [docs/telemetry.md](docs/telemetry.md).
- **Honest numbers.** Never present a backtest or a fixture result as market
  performance.
- **UI work** follows [docs/design-system.md](docs/design-system.md)
  (contract `KRELL-SIGNAL-20261010`).

## Risk paths

A change to any of these paths can move real money or expose a secret.
Label the pull request `risk-path`; the owner reviews it.

- `src/krellbot/run/`, `src/krellbot/venues/`, `src/krellbot/execution/`,
  `src/krellbot/storage/outbox.py`
- `src/krellbot/application/live_gate.py`,
  `src/krellbot/application/live_preflight.py`
- `src/krellbot/release_policy.py`, `src/krellbot/license.py`,
  `src/krellbot/secrets.py`, anything under `src/krellbot/keys/`

## How a change is reviewed

1. Open the pull request against `main`. Say what it changes and why, and
   which screens change if it touches the UI.
2. Paste the command you ran to check it and its real output. Do not paste
   output you expect; paste what you got.
3. CI must be green: the Python tests on every platform, lint, the frontend
   checks and the browser journeys.
4. A maintainer reviews it. A `risk-path` change is reviewed by the owner.
   Changes to `AGENTS.md` or to anything under `.github/` are merged by the
   owner.
5. An approved pull request is merged through the merge queue as one squash
   commit.

Automated contributors (coding agents) also follow [AGENTS.md](AGENTS.md),
which sets how they pick tasks from the milestone files.

## Licence

Krellbot is released under the [MIT License](LICENSE). Contributions are
accepted under the same licence.
