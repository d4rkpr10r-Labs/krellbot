# Changelog

All notable changes to Krellbot are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

The public release is paper-only. Krellbot places no live orders, and nothing
here shows market performance. Backtests and fixture runs are simulations.

Coming next: a calmer, clearer app that looks and feels like krellbot.dev.

## Unreleased

## 0.9.9 — 2026-12-03

An unsigned, paper-only preview for Windows x86-64, macOS arm64 and Linux x86-64.

### What you can do now

Meet Krell
- Connect your own AI model and talk to Krell, the guide inside the workstation. Your AI is optional. Krellbot works without it.
- Connect with an API key, with a sign-in through OpenRouter, or with your ChatGPT plan. Keys and sign-ins stay in your operating system's keychain.
- Use a four-screen connect wizard: "Give Krell a brain", "Choose your AI", "Choose a model", "Test the connection". Pick from the models your provider lists, with the pros and cons of the recommended ones. You can skip it and come back from Settings.
- Ask Krell to draft a strategy, load public price data, backtest, compare results and start a paper run. Krell asks you to confirm changes before they run, and shows each action in plain words.
- See a context ring and your usage on the Krell tab. Set token budgets in Settings, under Agents & limits.
- Read every action Krell or an MCP client took under Operations, in Agent activity.
- Use Krellbot's tools from Claude Desktop, Claude Code, Cursor or VS Code with `krellbot mcp`. Set your limits in Settings, under Agents & limits.
- Krell and MCP clients work on paper only. They cannot go live, cannot read your exchange keys and cannot place real orders.

Your first session
- Finish a first run without exchange keys: pick a free starter, start it with pretend money, and see its status.
- Choose "Meet Krell (connect your AI)" on the first screen if you want Krell from the start.

Run
- Switch between Guided and Advanced on Run. Guided walks you through four steps: pick a strategy, pick a market and timeframe, set your paper balance and limits, and review. Then it shows how the run is doing in plain words. Advanced is the full panel.
- Start several paper runs and keep them all in view. Stopping one leaves the others on screen.
- Read each run's own charts and position on Paper status.
- See every paper fill with its side, quantity, price and fee. A stop fill also shows its trigger price.
- See what a stopped run leaves behind.
- Run research backtests for a strategy on any paper venue. Pick the market when a strategy has several.
- Let agents arm a paper strategy with up to 100% risk. The confirm card shows the risk the strategy will use.

Look and feel
- Flatter screens on Workspace and Settings, aligned settings fields, and short motion that matches krellbot.dev.
- Times show in your local time, with the exact value on hover. Money reads like money. Alerts and the ledger use plain words, with the raw data under Details.
- The first run has no dead ends, and the header fits at 1280 px.

Paper commands
- Stop, pause, resume, raise stop and loss-limit changes each leave one receipt in the journal: who, what, the market and the outcome.
- Raising a stop moves the paper wallet's resting stop.

Paper money and positions
- Read a paper P&L ledger that reconciles to the paper balance: average cost, fees (recorded or derived) and a plain reason whenever a figure can't be checked.
- See committed and available paper capital across runs, and the order in which runs take cash.
- Preview the size of a run's next entry before it happens.
- Download every paper fill as a CSV. The columns are documented in `docs/export-schema.md`.
- See why a paper entry was skipped: not enough paper cash, or below the market's minimum order.
- See exposure by asset across all paper runs. A holding Krellbot can't be sure of reads "Not known", never 0.
- See the differences before you start a different revision of a running strategy, and stop and start it in one confirmed step when nothing would be lost.
- See how long a paper position has been held, counted in closed bars.

Exchanges and prediction markets (paper)
- Paper runs on 24 venues. Public candle research now covers 19 of the 20 exchanges on OctoBot's official list, and scheduled paper runs with native instrument rules cover 17.
- Explore Kalshi and Polymarket under More → Markets: inspect a binary contract and its order book, and paper trade it with local settlement. It uses public data only and needs no venue account.

Research
- Every research result keeps a run record: what was run, on which data, with which settings.
- Each result shows its data coverage, and a window can be pinned so a rerun refuses changed data.
- A trade list and risk measures sit beside each backtest result, with the uncertainty of the average trade. A 95% interval appears only once there are at least 30 round trips.
- Cancel a research job, and watch its progress.
- Run one strategy over up to eight fixed date windows as one batch. Every window is listed, whether it ran or was refused.
- Lock a holdout window per strategy. Every look at it is recorded, and each run is labelled development or confirmation.
- A pack can declare sweepable parameters (`parameters`, up to 64 variants). Lint checks every variant. No sweep runs from it yet.
- Each pack has an evidence record bound to its exact bytes: in-sample and out-of-sample results, a forward-paper summary and its validation status. Read it at `GET /api/v1/packs/{pack_id}/evidence`.
- Sweep a strategy's parameters and trading costs. Every trial is recorded, the best one is picked on in-sample data, and the locked holdout is scored once for it.
- Run a walk-forward evaluation over the same grid. Each fold picks on its own in-sample window and is scored once on the window after it.
- Open the evidence for any strategy in the Packs library, under Advanced.
- Backtest several strategies together on one shared cash balance, in the order you choose. A strategy that can't be funded is refused and says why.
- Fetch public candle history for Kraken and Coinbase from Research. The request goes only to the public hosts the scheduled tick already uses, and only when you start it.
- See whether each rule is an event ("true only on the bar where it crosses") or a state ("true while it holds"), in the strategy explanation and the Research trace. `docs/pack-format.md` has a new "Trigger semantics" section.
- All research numbers are simulations, never market performance.

Licenses and packs
- One local entitlement service now reads the license and pack entitlements for the tick, installs, Packs and Settings. Nothing about when entries stop has changed.
- Settings says plainly that a refunded pack that is already running keeps opening new positions until the license lapses.

Always-on cloud lane
- Run Krellbot in a container: non-root, with a `/data` volume, listening on loopback only, with no exposed port.
- A container scheduler ticks hourly and checks the heartbeat every 15 minutes. Operations shows whether it is running.
- Reach it through Tailscale Serve or an SSH tunnel, with Docker Compose files for both.
- Bring it up on DigitalOcean with a cloud-init recipe: the firewall allows SSH only, security updates install themselves, and the release tag is pinned.
- See `docs/cloud.md`. The cloud lane runs paper only, with no exchange keys.

### Fixed

- Portfolio profit and loss now matches the paper wallet to the cent.
- Paper status for one strategy no longer draws another strategy's charts.
- Run shows fresh numbers and says what they mean in plain words.
- Krell now writes a summary when a long turn hits its tool-call limit, and offers "Keep going".
- Krell's cards no longer show tool names such as `paper_arm` or raw field names.
- Krell's profile changes now appear in Agent activity.
- Close position on a Coinbase paper run, and `krellbot backtest --venue coinbase` without `--data`, now send Coinbase's candle request parameters correctly.
- The paper P&L ledger shows when it was read only when a refresh fails.
- When two paper stops fill on the same bar, each fill now gets its own id and both sales reach the journal, so the journal, the P&L ledger and Paper status agree with the paper wallet.

### Engineering notes

- M38 added the agent tool core, MCP server, provider adapters, AI connections, the Krell loop and OpenRouter and ChatGPT sign-in.
- M39 added the connect wizard, Guided Run, flat surfaces, the scripted journeys (J9 to J11) and the fixes from deeper paper testing.
- M40 added the container image, the container scheduler, the Compose and DigitalOcean recipes, and the cloud docs.
- M29.1 to M29.7 added the research run record, coverage and pinned windows, the trade list and risk measures, cooperative cancel and progress, batch research, the holdout lock and the development or confirmation label.
- M29.8 added declared pack parameters, M29.11 the evidence record bound to pack bytes, and M29.13 the single entitlement read facade.
- M29.9, M29.10 and M29.12 added the parameter and cost sweep, walk-forward evaluation and the pack evidence view.
- M30 added the paper P&L ledger, committed capital, the next-entry size preview, the fills CSV, skipped-entry journaling, the recorded fee asset, exposure by asset and shared-capital backtests.
- M31.1, M31.7, M31.8, M31.10 and M31.12 added the diff before re-arming, the web history fetch, the backtest-to-paper comparison (read-only API), trigger semantics and position age.
- M43 began prediction markets (Kalshi first), and exchange coverage grew to 24 paper venues.
- Paper-engine invariants now run under random price paths in the test suite.
