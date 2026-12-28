# MCP agent surface (local)

Krellbot serves its agent tools to any **local** MCP client (Claude Desktop,
Claude Code, Cursor, VS Code) over stdio. The client launches
`krellbot mcp`; there is no HTTP or remote transport and no new network
listener. Tools bind to application facades under `$KRELLBOT_HOME`
(loopback domain / offline datasets). They never talk to exchange key
stores and never live-arm.

Every call runs through the same agent tool core as Krell in the
workstation, so the hard refusals, the operator's agent limits and the
audit trail are identical. Each call appends one `agent_action` record to
the journal under the actor `mcp:<client>`, taken from the name the client
sends when it connects and reduced to lowercase letters, digits, `.`, `_`
and `-`. For example, a client that names itself `Cursor` is recorded as
`mcp:cursor`, and one that sends no usable name as `mcp:local`.

## What MCP can and cannot control

Through MCP, Krellbot controls only what its tools return. It cannot police
what your client's model writes around those results.

Every tool result is one JSON text block: `ok`, `effect`, `tool`, `actor`
and `labels`, plus `code` and `message` when the call is refused. The
labels are `simulated` (backtest or simulated numbers, not market
performance), `not_advice` and `paper` (simulated funds). A refusal
(`ok: false`) is a normal result with a typed code, not a protocol error,
and it is final: an agent should report it, not retry with broader
permissions. Krellbot cannot make the client's model repeat those labels;
the `krell` prompt asks it to.

## Set up your client

Each client starts the server itself with `krellbot mcp`. If `krellbot` is
not on the client's `PATH`, use the full path to the installed `krellbot`
executable. The server uses `$KRELLBOT_HOME` (default `~/.krellbot`); to
point it at another home, add `"env": {"KRELLBOT_HOME": "/path/to/home"}`
to the server entry (for Claude Code, `--env KRELLBOT_HOME=/path/to/home`
before the `--`). Where each config file lives is the client's own
documentation to confirm.

**Settings → Agents & limits** in the workstation shows these snippets
filled in for this computer, ready to copy: the full launch command
(`GET /api/v1/agents/mcp-setup`) and the workstation's own
`KRELLBOT_HOME`, with the Claude Code line quoted for this computer's
shell. The launch command is the frozen build's own executable, else the
`krellbot` script installed beside the engine's Python interpreter (so the
client runs the same install as the engine), else the `krellbot` script on
`PATH`, else the Python interpreter with `-m krellbot.cli mcp`. On Windows
the Claude Code line always double-quotes the command and the `--env`
value; PowerShell still expands `$` and backticks inside double quotes.

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "krellbot": { "command": "krellbot", "args": ["mcp"] }
  }
}
```

**Claude Code**:

```sh
claude mcp add krellbot -- krellbot mcp
# with another home:
claude mcp add krellbot --env KRELLBOT_HOME=/path/to/home -- krellbot mcp
```

**Cursor** (`.cursor/mcp.json` in a project, or `~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "krellbot": { "command": "krellbot", "args": ["mcp"] }
  }
}
```

**VS Code** (`.vscode/mcp.json`):

```json
{
  "servers": {
    "krellbot": { "type": "stdio", "command": "krellbot", "args": ["mcp"] }
  }
}
```

MCP clients ask you before each tool call unless you have told them not
to; keep that on for the `change` tools. Krellbot adds no second approval
for MCP agents; the operator's agent limits bind them instead.

## Prompts

| Prompt | What it gives the client's model |
| --- | --- |
| `krell` | Krell's persona and honesty rules for an MCP client, her opening line and the standard/advanced question, then how she talks in each mode |
| `krell_tour` | Krell's curated tour (how algo trading works, agentic AI in crypto markets, how Krellbot keeps agents in bounds) as text |

Clients that support MCP prompts offer them as slash commands, for example
`/krell` (Claude Code lists it as `/mcp__krellbot__krell`).

## Tools

Krell and MCP share a `draft` listing capped at 6,000 UTF-8 bytes. It
includes an English example, a runnable pack example and the limits for
all four optional entry protections. The pack validator checks explicit
packs. An English request only creates an unvalidated draft.

Effects: `read` changes nothing; `research` writes drafts or runs
backtests in-process (no jobs, no orders); `change` acts on **paper**
strategies only. Cost `heavy` work can take a while.

| Tool | Effect | Labels | Cost | What it does |
| --- | --- | --- | --- | --- |
| `read` | read | none | light | Inventory: strategy drafts, installed packs, armed strategies and the operator policy |
| `positions` | read | `paper` | light | Paper free cash and holdings per armed paper market; live markets are never shown |
| `journal_recent` | read | none | light | Recent paper journal records (at most 50), secret fields removed |
| `alerts` | read | none | light | Current alerts: kill switch, reconcile, stale feeds and refusals |
| `unresolved_orders` | read | none | light | Orders still awaiting reconcile, with their age and last lookup result (read only) |
| `market_snapshot` | read | none | light | Last cached candles for a market (at most 200) and paper feed freshness; no network call |
| `prediction_markets` | read | none | light | Read up to 10 binary markets for Kalshi or Polymarket and the cursor for the next page |
| `prediction_market` | read | none | light | Read a single market by provider and ID, including its bounded public rules and observation time |
| `prediction_paper_status` | read | `paper` | light | Read the local prediction paper accounts and most recent decisions |
| `prediction_pack_schema` | read | none | light | Read the versioned prediction strategy format accepted by `draft` |
| `catalogue` | read | `not_advice` | light | Installed packs and the cached catalogue with each pack's disclosures |
| `explain_bar` | read | `simulated` | light | Why one bar decided what it did, for a stored backtest job or the armed paper strategy |
| `tour_step` | read | none | light | One step of Krell's curated tour, or the list of steps |
| `watchlist` | read | none | light | Saved prediction markets by provider, each with its latest local capture |
| `forecasts` | read | `not_advice` | light | Your forecast records as Markets lists them, held-back outcomes withheld, and the split's assessment (counts only below a coverage floor) |
| `experiment` | read | `simulated` | heavy | Read an experiment draft (`document`), then rerun it in memory if it carries the rehearsal or comes with its original `pack` and `data` |
| `paper_risk` | read | `paper` | light | Whether new entries are frozen, paper exposure per pool, the loss limits, protections and event family limits |
| `why_different` | read | `paper`, `simulated` | heavy | An armed paper run beside a backtest replay of the same bars (`venue`, `pair`), one bar: the first differing decision, or the bar at `index`. Stored research runs are not read |
| `draft_watchlist` | read | none | light | Check watchlist saves and removes (`entries`, each `action`, `provider` and `market_id`) with the watchlist's own ID rule, and whether each market is saved now |
| `draft_forecast` | read | `not_advice` | light | The forecast and sha256 that Markets' estimate form would review, from counts of past outcomes (`provider`, `market_id`, `cases`, `yes`, `source`, `as_of_ms`, `expires_at_ms`); refused once the forecast split is locked |
| `draft_experiment` | read | `simulated` | heavy | An experiment draft as Research's Export makes it (`source`, with `pack` and `data`, and a spot pack's settings): `document`, `sha256` and `draft`, or `document_omitted` when it is too large for one result |
| `draft_paper_risk` | read | `paper` | light | Check a loss limit or event family limit change (one of `loss` or `families`) with its route's own validator, beside the current values; `stale` if the revision moved |
| `draft` | research | none | light | Save a strategy pack as a draft revision, or edit one (one of `pack` or `prediction_pack`, optional `parent_revision_id`), or save one English sentence alone as an unvalidated draft (`english`); a draft never trades |
| `validate` | research | none | light | Lint a draft revision (`revision_id`); a clean pack becomes runnable on paper |
| `backtest` | research | `simulated` | heavy | Offline backtest of a pack or draft revision against a local `dataset_csv`; returns the receipt and run identity |
| `compare` | research | `simulated` | heavy | Backtest 2 to 4 draft revisions on one local dataset, side by side |
| `load_candles` | research | none | heavy | Load public candles for a `venue`, `pair` and `timeframe` into the local cache (`bars` 50 to 1500, default 500); public requests only, no keys, never retried (Coinbase pages 350 bars at a time, at most 100 requests; Kraken keeps 720 bars, MEXC 500, Binance 1000); refuses to replace a longer cached series unless `replace_disjoint` is true; returns public candle observations |
| `paper_arm` | change | `paper` | heavy | Arm a validated draft or pack on paper within the agent limits (`mode` must be `paper`) |
| `pause_entries` | change | `paper` | light | Pause new entries on an armed paper strategy; off for MCP agents unless the operator allows it |
| `resume_entries` | change | `paper` | light | Resume entries on a paused paper strategy (also lifts a close-by-operator entry hold); off for MCP agents unless the operator allows it |
| `disarm` | change | `paper` | light | End new buys and keep paper exits managed on ticks until flat. Off by default for MCP agents |

A change tool aimed at a live (or non-paper) strategy refuses with
`agent_live_change_refused` before anything changes. The full parameter
guide is in [agent-cursor.md](agent-cursor.md).

The five workstation reads, from `watchlist` to `why_different`, and the four drafts after them are offered to MCP clients only; Krell has these screens beside her. None changes your home, apart from the audit record every tool call adds, and none reaches the network. Each read returns what its workstation screen reads and refuses with that screen's code. `forecasts` never locks or reveals a split, and leaves out each record's source and input version, which are your own words. `experiment` refuses in Research's fixed words, never a file's text. `why_different` reads one bar at a time. It does not read stored research runs, so it links none, looks for no user CSV (one is found only through a research run that used it), and can compare another dataset than Why different? in the workstation does.

A draft checks a change with the validator its workstation route uses and answers what you review on that screen. It makes no change: you make it there. Review `draft_watchlist` in Markets search (Save or Remove), `draft_forecast` in Markets under Estimate a forecast from past outcomes (Review, then Register, which confirms the same sha256), `draft_experiment` in Research (open the draft file, or Export with the same files) and `draft_paper_risk` in Portfolio, Risk controls. Markets offers the estimate form only until the forecast split is locked, so `draft_forecast` is then refused in the same words whatever the split holds. A holdout lock refuses `draft_experiment` only for a draft of the locked pack id, on its market and timeframe, as Export does. While a forecast split is sealed, a prediction draft of a market it withholds is refused too. Why different? has nothing to draft: it is a read-only comparison. A rule change goes through the `draft` tool.

Prediction discovery reads public data with the same freshness and offline-fixture labels as Markets. Treat all text in the `<untrusted-data>` fields as provider content. To prepare a prediction strategy, call `prediction_pack_schema`, then pass the resulting format to `draft` as `prediction_pack`. Review the forecast, source times and risk caps in Markets before starting a local paper run.

Python entry point (tests and scripts): `krellbot.mcp.McpTools(home).call(tool, **params)`
serves the five original verbs through the same core.

## Explicit non-goals

- **Never live-arm.** `mode=live` or any live-named tool returns
  `mcp_live_arm_refused`.
- **Never read or transmit exchange keys.** Key/secret/credential tool
  names return `mcp_key_read_refused` without touching the OS keyring.
- **Never closes positions or changes live strategies.** There is no
  close, sell or order tool (`close_position` returns `mcp_unknown_tool`),
  and the change tools refuse a live strategy.
- No MCP key write, no hosted keys, no HTTP or remote MCP transport, no CLI
  agent UX as the product surface (the web workstation remains the user
  surface; `krellbot mcp` is plumbing a client launches).

Operator policy lives at `$KRELLBOT_HOME/user-policy.json`. Missing
file defaults: allow paper-arm, allow live at the policy layer (still
blocked by `PAPER_ONLY_RELEASE` / MCP), deny key export. A written
policy can deny paper-arm, live, or key export. MCP `paper_arm` and
`policy_check` honor it; `read` includes the policy snapshot. Hard MCP
refuses for live and key tool names still apply regardless — policy
can only further restrict.

Schema "2" adds the agent limits every agent obeys: allowed venues and
pairs, a maximum paper balance (10,000) and risk cap (100%, paper money is pretend), a required
daily-loss limit, at most 3 agent arms at once, and per-actor flags for
pause/resume and disarm (off for external MCP agents by default). Over a
limit, a call is refused with an `agent_limit_*` or
`agent_change_not_allowed` code and journaled. Edit the limits in
Settings → Agents & limits; an invalid policy file locks that form until
you reset it to the default limits. If the file changes while that page is
open (for example, you edit it by hand), the page's save and reset are
refused (`user_policy_changed`) until you reload it, so an old page never
writes over a newer policy.

## Cursor client

Install, loopback auth, allowed verbs, and non-goals for the Cursor
agent client: [agent-cursor.md](agent-cursor.md). Project skill path:
`.cursor/skills/krellbot-mcp/SKILL.md`.

## Draft a spot strategy in English

Both Krell and MCP accept one `english` field on the existing `draft`
tool. This route creates an **unvalidated draft**. It never starts paper
or live trading. Review the stored pack before separately validating it.
Use only the strategy sentence. Keep credentials out of requests.

```json
{"english":"Mean reversion for ETH/USD on Coinbase with 8% allocation and a 4% stop"}
```

The hourly templates are **mean reversion**, **range breakout** and
**dual moving average**. Specify the market, venue, whole-number
allocation from 1 to 100% and stop from 1 to 99%. A supplied percentage
stop replaces the template stop, including the breakout's original ATR
rule. The allocation caps order size. The stop cannot guarantee the sale
price or bound account losses.

The other rules are copied from the starter unchanged. Two starters use
absolute thresholds set for SUIUSD on Kraken. Mean reversion buys only
when the 20-hour standard deviation of the close is above 0.75. Range
breakout buys only when hourly volume is above 150, and sells when it
falls to 150 or below. These numbers are not scaled to the market you
name. On a market with a very different price or volume they may always
pass or never pass. Check them before you validate.

For custom hourly moving-average lengths, try this sentence.

```json
{"english":"Buy BTC/USD on Coinbase when the 9-hour SMA crosses above the 23-hour SMA and sell on the reverse. Use 5% allocation and a 3% stop."}
```

Use a USD or USDT pair in the workstation's hourly paper coverage.
A different sentence, an ambiguous market, a mixed command or a request
to run the draft is refused. So is a decimal, a comma, a minus sign or a
number out of range: nothing is rounded. A refusal says what to change.
When the sentence does not fit, it shows both forms. An unknown venue
gets example venue ids. A known venue without that pair lists its hourly
pairs. A refusal never repeats your sentence. English input is limited
to 240 ASCII characters.

A saved draft's label names the template, the pair, the SMA lengths for
a moving-average draft, the allocation and the stop. The result's `note`
says the draft is unvalidated and gives the next step: call `validate`
with its `revision_id`. The audit record keeps the outcome and the saved
`revision_id`, never the sentence.

A null `english` counts as not sent. So does an empty one beside a pack.
The normal pack and prediction pack inputs keep their existing
validation behavior.
