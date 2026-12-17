# Changelog

All notable changes to Krellbot are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

The public release is paper-only. Krellbot places no live orders, and nothing
here shows market performance. Backtests and fixture runs are simulations.

Coming next: an always-on cloud lane (Docker, DigitalOcean).

## Unreleased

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

Prediction markets
- Filter public Kalshi and Polymarket contracts, inspect YES price history and compare two contracts side by side. Check their settlement rules before interpreting any price gap.
- Edit a starter, set sizing and loss limits, and compare two strategies on the same recorded books. **Try an offline replay** works with a synthetic example.
- Track simulated orders and settlement, opt into alerts in Markets and review strategy holdings together under **Run → Paper portfolio**. See the [walkthrough](docs/prediction-markets.md).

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

### If you go back to an older version

- Older builds cannot read prediction packs that use the new entry rules, sizing, shared limits or exit prices. Keep a backup of your workstation data before switching versions.
- Saving Settings → Agents & limits now writes only what you changed, so it never writes "live allowed" into your policy file on its own. A policy file saved that way uses a new format (`schema_version` "3") that older versions of Krellbot cannot read.
- An older version treats that file as invalid. Until you press Reset under Settings → Agents & limits, it refuses to start paper runs or export keys, and locks Krell and MCP clients out.
- Reset in an older version puts your agent limits back to their defaults and sets live trading to off. Write your limits down before you go back, and set them again after the reset.

### Fixed

- Portfolio profit and loss now matches the paper wallet to the cent.
- Paper status for one strategy no longer draws another strategy's charts.
- Run shows fresh numbers and says what they mean in plain words.
- Krell now writes a summary when a long turn hits its tool-call limit, and offers "Keep going".
- Krell's cards no longer show tool names such as `paper_arm` or raw field names.
- Krell's profile changes now appear in Agent activity.

### Engineering notes

- M38 added the agent tool core, MCP server, provider adapters, AI connections, the Krell loop and OpenRouter and ChatGPT sign-in.
- M39 added the connect wizard, Guided Run, flat surfaces, the scripted journeys (J9 to J11) and the fixes from deeper paper testing.
- Paper-engine invariants now run under random price paths in the test suite.
- The frozen build's release smoke now starts `krellbot mcp` from the build and checks the MCP handshake over stdio: the server answers `initialize` as `krellbot` with its version, lists every tool in `docs/mcp.md`, and exits when the client closes stdin. It does not call a tool. The build now collects the MCP SDK's submodules, except its optional command line.
