/**
 * Plain-words phrases for Krell's tool calls (M39.6, M39.24, M39.26). Contract: KRELL-SIGNAL-20261010.
 *
 * One entry per tool the engine exposes to Krell (`ToolSpec` in
 * `src/krellbot/agent/core.py` and `tools_*.py`, plus Krell's own
 * `set_profile`, `highlight` and `suggest_replies`), one plain label per
 * parameter and agent limit a confirm card can show, and the lines of a
 * paper-arm card's strategy risk (`strategyRiskLines`).
 * `KrellToolPhrasesComplete.test.ts` reads those lists from the engine's
 * files, so a new tool, parameter or limit without a phrase fails there.
 *
 * A phrase is drawn only from fields the engine's result carries, never from
 * model text. The map is keyed on `result.tool`, which the engine sets; the
 * name the model chose is only a fallback while no result exists. A name that
 * is not in the map renders in words and quoted, as `Ran "<name>"`, so it can
 * never read as an outcome and never shows as a snake_case id. Values are
 * never rephrased: the cards show them exactly as the engine sent them.
 */
import type { KrellDecision, KrellToolResult } from "./client";

/** The pair and timeframe a call itself sent; only these are ever read from its arguments. */
export type AskedMarket = { pair?: string; timeframe?: string };

type Params = Record<string, unknown>;

type Phrase = {
  /** What the call is doing, lower case: "saving your profile". */
  doing: string;
  /** One line for a call that completed. */
  done(result: KrellToolResult): string;
  /** A headline for a refused call whose code has no plainer line of its own. */
  refused: string;
  /** What a confirm card asks, without its question mark: "Arm on paper". */
  ask(params: Params): string;
};

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function count(value: unknown): number | null {
  return Array.isArray(value) ? value.length : null;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** The strategy's label from a draft or validate summary, quoted, or "". */
function strategyOf(result: KrellToolResult): string {
  const label = str(record(record(result.result).pack).label);
  return label ? `'${label}'` : "";
}

/** "kraken SUIUSD", "SUIUSD" or "" from the venue and pair a change result carries. */
function marketOf(result: KrellToolResult): string {
  return [str(result.venue), str(result.pair)].filter(Boolean).join(" ");
}

function onMarket(result: KrellToolResult): string {
  const market = marketOf(result);
  return market ? ` on ${market}` : "";
}

/** How the venues `load_candles` reaches are named on screen; any other name is left out, never echoed. */
const VENUE_NAMES = new Map<string, string>([
  ["kraken", "Kraken"],
  ["coinbase", "Coinbase"],
  ["binance", "Binance"],
  ["mexc", "MEXC"],
  ["okx", "OKX"], ["bybit", "Bybit"], ["gate", "Gate.io"], ["kucoin", "KuCoin"],
  ["bitget", "Bitget"], ["htx", "HTX"], ["cryptocom", "Crypto.com"], ["lbank", "LBank"],
  ["binanceus", "Binance.US"], ["bingx", "BingX"], ["coinex", "CoinEx"], ["bitmart", "BitMart"],
  ["weex", "WEEX"], ["phemex", "Phemex"], ["hollaex", "HollaEx"], ["hyperliquid", "Hyperliquid"],
]);

const PAIR_SHAPE = /^[A-Za-z0-9]{2,12}([/:_-][A-Za-z0-9]{2,12})?$/;
const TIMEFRAME_SHAPE = /^[0-9]{1,3}[smhdwM]$/;

/** The pair the call sent, exactly as sent, only if it has a plain pair shape; model text never passes. */
function plainPair(pair: unknown): string {
  return typeof pair === "string" && PAIR_SHAPE.test(pair) ? pair : "";
}

function plainTimeframe(timeframe: string | undefined): string {
  return timeframe !== undefined && TIMEFRAME_SHAPE.test(timeframe) ? timeframe : "";
}

/** A confirm question that never changes with the call's parameters. */
function always(text: string): (params: Params) => string {
  return () => text;
}

/** "Load prices for BTC/USD from Kraken": only a plain pair and a venue Krellbot names are ever shown. */
function loadPricesFor(params: Params, none: string): string {
  const pair = plainPair(params.pair);
  if (!pair) return none;
  const venue = VENUE_NAMES.get(str(params.venue));
  return `Load prices for ${pair}${venue ? ` from ${venue}` : ""}`;
}

const PHRASES = new Map<string, Phrase>([
  [
    "set_profile",
    {
      doing: "saving your profile",
      done: () => "Saved your profile",
      refused: "Couldn't save your profile",
      ask: always("Save your profile"),
    },
  ],
  [
    "highlight",
    {
      doing: "pointing at it",
      done: () => "Pointed it out on screen",
      refused: "Couldn't point at that",
      ask: always("Point it out on screen"),
    },
  ],
  [
    "suggest_replies",
    {
      doing: "suggesting replies",
      done: () => "Suggested some replies",
      refused: "Couldn't suggest replies",
      ask: always("Suggest some replies"),
    },
  ],
  [
    "read",
    {
      doing: "checking your workspace",
      ask: always("Check your workspace"),
      done: (r) => {
        const drafts = count(r.drafts);
        const armed = count(r.armed);
        return drafts !== null && armed !== null
          ? `Checked your workspace: ${plural(drafts, "draft", "drafts")}, ${plural(armed, "armed strategy", "armed strategies")}`
          : "Checked your workspace";
      },
      refused: "Couldn't check your workspace",
    },
  ],
  [
    "draft",
    {
      doing: "drafting a strategy",
      ask: always("Draft a strategy"),
      done: (r) => {
        const name = strategyOf(r);
        const existing = str(record(r.result).outcome) === "existing";
        if (!name) return existing ? "Found the draft you already had" : "Drafted a strategy";
        return existing ? `Already had ${name} drafted` : `Drafted ${name}`;
      },
      refused: "Couldn't save that draft",
    },
  ],
  [
    "validate",
    {
      doing: "checking a draft",
      ask: always("Check a draft"),
      done: (r) => {
        const summary = record(r.result);
        const name = strategyOf(r) || "the draft";
        const problems = count(summary.errors) ?? 0;
        if (problems > 0) return `Checked ${name}: ${plural(problems, "problem", "problems")} to fix`;
        return str(summary.state) === "validated" ? `Checked ${name}: ready to run on paper` : `Checked ${name}`;
      },
      refused: "Couldn't check that draft",
    },
  ],
  [
    "backtest",
    {
      doing: "running a backtest",
      done: () => "Ran a backtest on past data",
      refused: "Couldn't run that backtest",
      ask: always("Run a backtest on past data"),
    },
  ],
  [
    "compare",
    {
      doing: "comparing strategies",
      ask: always("Compare strategies on the same data"),
      done: (r) => {
        const rows = count(r.rows);
        return rows === null ? "Compared strategies on the same data" : `Compared ${rows} strategies on the same data`;
      },
      refused: "Couldn't compare those strategies",
    },
  ],
  [
    "paper_arm",
    {
      doing: "arming on paper",
      done: () => "Armed on paper",
      refused: "Couldn't arm on paper",
      ask: always("Arm on paper"),
    },
  ],
  [
    "pause_entries",
    {
      doing: "pausing new entries",
      ask: always("Pause new entries"),
      done: (r) => `Paused new entries${onMarket(r)}`,
      refused: "Couldn't pause new entries",
    },
  ],
  [
    "resume_entries",
    {
      doing: "resuming entries",
      ask: always("Resume entries"),
      done: (r) => `Resumed entries${onMarket(r)}`,
      refused: "Couldn't resume entries",
    },
  ],
  [
    "disarm",
    {
      doing: "disarming a strategy",
      ask: always("Disarm the strategy"),
      done: (r) => `Disarmed${marketOf(r) ? ` ${marketOf(r)}` : " the strategy"}`,
      refused: "Couldn't disarm that strategy",
    },
  ],
  [
    "prediction_markets",
    {
      doing: "reading prediction markets",
      ask: always("Read prediction markets"),
      done: () => "Read prediction markets",
      refused: "Couldn't read prediction markets",
    },
  ],
  [
    "prediction_market",
    {
      doing: "reading the prediction market",
      ask: always("Read the prediction market"),
      done: () => "Read the prediction market",
      refused: "Couldn't read the prediction market",
    },
  ],
  [
    "prediction_paper_status",
    {
      doing: "reading prediction paper runs",
      ask: always("Read prediction paper runs"),
      done: () => "Read prediction paper runs",
      refused: "Couldn't read prediction paper runs",
    },
  ],
  [
    "prediction_pack_schema",
    {
      doing: "reading the prediction strategy format",
      ask: always("Read the prediction strategy format"),
      done: () => "Read the prediction strategy format",
      refused: "Couldn't read the prediction strategy format",
    },
  ],
  [
    "positions",
    {
      doing: "checking paper positions",
      done: () => "Checked your paper positions",
      refused: "Couldn't check positions",
      ask: always("Check your paper positions"),
    },
  ],
  [
    "journal_recent",
    {
      doing: "reading the paper journal",
      ask: always("Read your recent paper journal"),
      done: () => "Read your recent paper journal",
      refused: "Couldn't read the journal",
    },
  ],
  [
    "alerts",
    {
      doing: "checking alerts",
      ask: always("Check your alerts"),
      done: (r) => {
        const alerts = count(r.alerts);
        if (alerts === null) return "Checked your alerts";
        return alerts === 0 ? "Checked your alerts: none right now" : `Checked your alerts: ${plural(alerts, "alert", "alerts")}`;
      },
      refused: "Couldn't check alerts",
    },
  ],
  [
    "unresolved_orders",
    {
      doing: "checking orders still waiting",
      ask: always("Check orders still waiting"),
      done: (r) => {
        const orders = count(r.orders);
        if (orders === null) return "Checked orders still waiting";
        return orders === 0
          ? "No orders waiting on a check"
          : `${plural(orders, "order is", "orders are")} still waiting on a check`;
      },
      refused: "Couldn't check waiting orders",
    },
  ],
  [
    "market_snapshot",
    {
      doing: "loading prices",
      ask: (params) => loadPricesFor(params, "Load prices"),
      done: (r) => {
        const market = [str(r.pair), str(r.timeframe)].filter(Boolean).join(" ");
        return market ? `Loaded ${market} prices` : "Loaded prices";
      },
      refused: "Couldn't load prices",
    },
  ],
  [
    "load_candles",
    {
      doing: "loading price data",
      ask: (params) => loadPricesFor(params, "Load price data"),
      done: (r) => {
        const bars = typeof r.bars_loaded === "number" && Number.isFinite(r.bars_loaded) ? r.bars_loaded : null;
        const market = [str(r.pair), str(r.timeframe)].filter(Boolean).join(" ");
        const venue = VENUE_NAMES.get(str(r.venue));
        const what = [bars === null ? "" : String(bars), market, "candles"].filter(Boolean).join(" ");
        return `Loaded ${what}${venue ? ` from ${venue}` : ""}`;
      },
      refused: "Couldn't load price data",
    },
  ],
  [
    "catalogue",
    {
      doing: "looking through strategy packs",
      ask: always("Look through the strategy packs"),
      done: () => "Looked through the strategy packs",
      refused: "Couldn't read the pack catalogue",
    },
  ],
  [
    "explain_bar",
    {
      doing: "looking into a bar",
      ask: always("Look into a bar"),
      done: () => "Looked into why a bar decided what it did",
      refused: "Couldn't explain that bar",
    },
  ],
  [
    "tour_step",
    {
      doing: "opening the tour",
      ask: always("Open the tour"),
      done: (r) => {
        const title = str(record(r.step).title);
        return title ? `Opened the tour: ${title}` : "Opened the tour";
      },
      refused: "Couldn't open that tour step",
    },
  ],
  [
    "watchlist",
    {
      doing: "reading the watchlist",
      ask: always("Read your watchlist"),
      done: () => "Read your watchlist",
      refused: "Couldn't read the watchlist",
    },
  ],
  [
    "forecasts",
    {
      doing: "reading your forecasts",
      ask: always("Read your forecasts"),
      done: () => "Read your forecasts",
      refused: "Couldn't read your forecasts",
    },
  ],
  [
    "experiment",
    {
      doing: "checking an experiment draft",
      ask: always("Check an experiment draft"),
      done: () => "Checked an experiment draft",
      refused: "Couldn't check that experiment draft",
    },
  ],
  [
    "paper_risk",
    {
      doing: "reading paper risk",
      ask: always("Read your paper risk"),
      done: () => "Read your paper risk",
      refused: "Couldn't read paper risk",
    },
  ],
  [
    "why_different",
    {
      doing: "comparing a paper run with its replay",
      ask: always("Compare a paper run with its replay"),
      done: () => "Compared a paper run with its replay",
      refused: "Couldn't compare that paper run",
    },
  ],
  [
    "draft_watchlist",
    {
      doing: "checking watchlist changes",
      ask: always("Check watchlist changes"),
      done: () => "Checked watchlist changes",
      refused: "Couldn't check those watchlist changes",
    },
  ],
  [
    "draft_forecast",
    {
      doing: "working out a forecast to review",
      ask: always("Work out a forecast to review"),
      done: () => "Worked out a forecast to review",
      refused: "Couldn't work out that forecast",
    },
  ],
  [
    "draft_experiment",
    {
      doing: "drafting an experiment",
      ask: always("Draft an experiment"),
      done: () => "Drafted an experiment",
      refused: "Couldn't draft that experiment",
    },
  ],
  [
    "draft_paper_risk",
    {
      doing: "checking a paper risk change",
      ask: always("Check a paper risk change"),
      done: () => "Checked a paper risk change",
      refused: "Couldn't check that paper risk change",
    },
  ],
]);

/**
 * Plain labels for the parameters a confirm card can show, keyed by the
 * engine's parameter name: every property of the tool input schemas. The
 * value beside a label is always exactly what the engine sent.
 */
const PARAM_LABELS = new Map<string, string>([
  ["revision_id", "Strategy"],
  ["revision_ids", "Strategies"],
  ["pack_path", "Strategy file"],
  ["pack", "Strategy pack"],
  ["english", "Strategy request in English"],
  ["limit", "Page size"],
  ["cursor", "Next page"],
  ["market_id", "Market ID"],
  ["provider", "Market provider"],
  ["prediction_pack", "Prediction strategy"],
  ["parent_revision_id", "Draft to edit"],
  ["dataset_csv", "Price data file"],
  ["venue", "Venue"],
  ["pair", "Pair"],
  ["timeframe", "Timeframe"],
  ["bars", "Candles"],
  ["replace_disjoint", "Replace cached prices"],
  ["mode", "Mode"],
  ["paper_balance", "Paper balance"],
  ["daily_loss_limit_pct", "Daily loss limit (%)"],
  ["correlation_id", "Reference"],
  ["allow_gaps", "Allow gaps in the data"],
  ["fee_bps", "Fee (bps)"],
  ["slippage_bps", "Slippage (bps)"],
  ["slippage_mult", "Slippage multiplier"],
  ["from_ms", "Start time (ms)"],
  ["to_ms", "End time (ms)"],
  ["holdout_from_ms", "Held-out start (ms)"],
  ["holdout_to_ms", "Held-out end (ms)"],
  ["since", "Since"],
  ["tail", "Most records"],
  ["job_id", "Backtest job"],
  ["bar_ts", "Bar time (ms)"],
  ["step_id", "Tour step"],
  ["document", "Experiment draft"],
  ["data", "Data file"],
  ["index", "Bar number"],
  ["entries", "Watchlist changes"],
  ["action", "Save or remove"],
  ["cases", "Comparable cases"],
  ["yes", "Cases that resolved YES"],
  ["source", "Source"],
  ["as_of_ms", "Counts taken at (ms)"],
  ["expires_at_ms", "Expires at (ms)"],
  ["starting_cash", "Starting cash"],
  ["loss", "Loss limit change"],
  ["families", "Event family limit change"],
  ["revision", "Revision"],
  ["limits", "Limits"],
  ["max_age_seconds", "Oldest price (seconds)"],
]);

/** The heading over a paper-arm card's strategy risk (M39.26). */
export const STRATEGY_RISK_HEADING = "The strategy's own risk";

/** What a paper-arm card says when the engine could not read the strategy's risk (`strategy_risk: null`). */
export const STRATEGY_RISK_UNREADABLE = "The strategy's risk couldn't be read.";

/**
 * A non-negative plain decimal as the engine writes one: "2", "2.5". The engine sends only values inside the
 * pack schema's bounds; anything else is never shown as a value.
 */
const PLAIN_DECIMAL = /^[0-9]+(\.[0-9]+)?$/;

function plainDecimal(value: unknown): string | null {
  return typeof value === "string" && PLAIN_DECIMAL.test(value) ? value : null;
}

/** "Stop: 3% below entry" or "Stop: 2× ATR below entry", from the pack's stop in its own terms. */
function stopLine(stop: unknown): string | null {
  const terms = record(stop);
  if (terms.kind === "pct") {
    const value = plainDecimal(terms.value);
    return value === null ? null : `Stop: ${value}% below entry.`;
  }
  if (terms.kind === "atr") {
    const mult = plainDecimal(terms.mult);
    return mult === null ? null : `Stop: ${mult}× ATR below entry.`;
  }
  return null;
}

/**
 * A paper-arm card's lines for the strategy's own risk, from the engine's
 * `strategy_risk` (the revision that will arm): the most risk per trade, the
 * stop, and the daily loss limit the arm applies. Each is a plain sentence
 * with the engine's value exactly as sent. `null` when the engine could not
 * read it, or sent anything but its own exact form: the card then says so,
 * and never guesses.
 */
export function strategyRiskLines(risk: unknown): string[] | null {
  if (typeof risk !== "object" || risk === null || Array.isArray(risk)) return null;
  const fields = risk as Record<string, unknown>;
  const most = plainDecimal(fields.max_account_pct);
  const stop = stopLine(fields.stop);
  const limit = plainDecimal(fields.daily_loss_limit);
  const daily =
    fields.daily_loss_limit === null ? "Daily loss limit: off." : limit === null ? null : `Daily loss limit: ${limit}% of starting cash.`;
  if (most === null || stop === null || daily === null) return null;
  return [`Most risk per trade: ${most}% of the account.`, stop, daily];
}

/** Plain labels for the agent limits a confirm card can show (`confirm_limits`), close to Settings → Agents & limits. */
const LIMIT_LABELS = new Map<string, string>([
  ["max_paper_balance", "Largest paper balance"],
  ["max_risk_cap_pct", "Most risk per trade (%)"],
  ["require_daily_loss_limit", "Daily loss limit required"],
  ["max_agent_arms", "Agent arms running at once"],
  ["krell_allow_pause_resume", "Krell may pause and resume entries"],
  ["krell_allow_disarm", "Krell may disarm a paper strategy"],
]);

/** How a unit at the end of a parameter or limit name reads. */
const UNITS = new Map<string, string>([
  ["pct", "(%)"],
  ["bps", "(bps)"],
  ["ms", "(ms)"],
]);

function capitalised(text: string): string {
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
}

/** A name no map here knows, in words: "pause_strategy" reads "pause strategy", never as a snake_case id. */
function inWords(name: string): string {
  return name.split(/[\s_-]+/).filter(Boolean).join(" ") || name;
}

/** A parameter or limit name no map here knows, as a label: "max_drawdown_pct" reads "Max drawdown (%)". */
function labelInWords(name: string): string {
  return capitalised(
    inWords(name)
      .split(" ")
      .map((word) => UNITS.get(word) ?? word)
      .join(" "),
  );
}

/** Refusal codes with a plainer headline than their tool's. */
const REFUSAL_LINES = new Map<string, (asked?: AskedMarket) => string>([
  [
    "market_snapshot_not_found",
    (asked) => {
      const market = [plainPair(asked?.pair), plainTimeframe(asked?.timeframe)].filter(Boolean).join(" ");
      return market ? `No price data for ${market} yet` : "No price data for that market yet";
    },
  ],
  ["load_candles_unsupported", () => "Krell can't load that venue, pair or timeframe"],
  ["load_candles_unavailable", () => "Couldn't reach the venue to load price data"],
  ["load_candles_no_data", () => "The venue has no price data for that market"],
  ["explain_bar_not_found", () => "No decision stored for that bar"],
  ["tour_step_not_found", () => "No such tour step"],
  ["agent_live_read_refused", () => "Live markets stay out of Krell's sight"],
  ["agent_live_change_refused", () => "Krell only changes paper strategies"],
  ["mcp_live_arm_refused", () => "Krell can't arm anything live"],
  ["user_policy_denied", () => "Your Agents & limits settings don't allow that"],
]);

/** The engine's own tool name from a result, else the name Krell's call showed. */
function keyOf(name: string, result: KrellToolResult | null): string {
  const engine = result === null ? undefined : str(result.tool);
  return engine || name;
}

function phraseOf(name: string, result: KrellToolResult | null): Phrase | undefined {
  return PHRASES.get(keyOf(name, result));
}

/** A name no map here knows (it may be the model's), in words and quoted: it reads as a name, never an outcome. */
function quoted(name: string): string {
  return `"${inWords(name)}"`;
}

/** Whether `name` is a tool with phrases of its own. */
export function hasPhrase(name: string): boolean {
  return PHRASES.has(name);
}

/** Whether `name` is a parameter with a label of its own. */
export function hasParamLabel(name: string): boolean {
  return PARAM_LABELS.has(name);
}

/** Whether `name` is an agent limit with a label of its own. */
export function hasLimitLabel(name: string): boolean {
  return LIMIT_LABELS.has(name);
}

/** A parameter's name in plain words: "revision_id" reads "Strategy". */
export function paramLabel(name: string): string {
  return PARAM_LABELS.get(name) ?? labelInWords(name);
}

/** An agent limit's name in plain words: "max_risk_cap_pct" reads "Most risk per trade (%)". */
export function limitLabel(name: string): string {
  return LIMIT_LABELS.get(name) ?? labelInWords(name);
}

/**
 * The question a confirm card asks: "Arm on paper?". Of the call's own
 * parameters only a plain pair and a venue Krellbot names are ever read.
 */
export function confirmTitle(name: string, params: Params): string {
  if (!name) return "Run this tool?";
  const phrase = PHRASES.get(name);
  return `${phrase ? phrase.ask(params) : `Run ${quoted(name)}`}?`;
}

/** The engine line after the person answered a confirm card: "You chose Not now for loading price data." */
export function decisionLine(decision: KrellDecision, name: string): string {
  const choice = decision === "confirm" ? "Confirm" : "Not now";
  const phrase = PHRASES.get(name);
  if (phrase) return `You chose ${choice} for ${phrase.doing}.`;
  return name ? `You chose ${choice} for running ${quoted(name)}.` : `You chose ${choice}.`;
}

/** One plain line for a call that completed. */
export function doneLine(name: string, result: KrellToolResult): string {
  const phrase = phraseOf(name, result);
  return phrase ? phrase.done(result) : `Ran ${quoted(name)}`;
}

/** The headline of a refused or failed call, naming the market the call asked for when it sent one. The engine's message and code follow it. */
export function refusalLine(name: string, result: KrellToolResult, asked?: AskedMarket): string {
  const phrase = phraseOf(name, result);
  if (!phrase) return `Couldn't run ${quoted(name)}`;
  return REFUSAL_LINES.get(str(result.code))?.(asked) ?? phrase.refused;
}

/** The line for a call that needs the person's confirm before it runs. */
export function confirmLine(name: string, result: KrellToolResult): string {
  const phrase = phraseOf(name, result);
  return phrase ? `Asked before ${phrase.doing}` : `Asked before running ${quoted(name)}`;
}

/** The line for a call still running. */
export function runningLine(name: string): string {
  const phrase = PHRASES.get(name);
  if (!phrase) return `Running ${quoted(name)}…`;
  return `${capitalised(phrase.doing)}…`;
}

/** The subject of a call whose outcome is unclear: what it tried, with no claim that it ran. */
export function attemptLine(name: string): string {
  const phrase = PHRASES.get(name);
  if (!phrase) return `Tried to run ${quoted(name)}`;
  return capitalised(phrase.doing);
}
