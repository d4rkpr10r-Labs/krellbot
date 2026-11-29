/**
 * Krell's side of the owner's first session (2026-11-28), as a scripted
 * model script for J9 (M39.19).
 *
 * The person picks Standard, says what they want (short-term gains while
 * the market is down), their budget (about $1,000, all of it at risk,
 * hopping coins), a 50% daily loss limit, and "dealer's choice" on coins.
 * Krell checks the person's limits, picks BTC, ETH and SOL, looks for
 * price data, offers to load more, drafts and backtests all three in one
 * turn, and offers a paper arm of the best one.
 *
 * Every step checks what the engine sent before it answers (the request's
 * last user message, its system prompt, and the tool results so far), and
 * the later steps build their calls from those results: the policy's risk
 * cap from `read`, revision ids from `draft`, the numbers Krell quotes from
 * `backtest`. Nothing here is a fixed engine value, so the journey checks
 * the engine rather than echoing it.
 *
 * `backtest`'s `dataset_csv` is read from the `market_snapshot` result for the
 * market, as a model would (M39.23), never built from the cache layout.
 * Pairs are written the way the draft tool's own example teaches
 * (`BTCUSD`), which the engine accepts, so the script holds no other
 * hidden symbol knowledge. See the J9 report's findings.
 */
import type {
  ChatRequestView,
  ScriptStep,
  ScriptedExpect,
  ScriptedReply,
  ScriptedToolCall,
} from "../../e2e/journey-harness/scripted-model";

// ---- what the person types ---------------------------------------------------

/** "Risk it all": the person's choice, sized as `risk.max_account_pct` on every pack Krell drafts. */
export const RISK_IT_ALL_PCT = 100;

/** The person's answers, in order, close to the owner's own words. */
export const PERSON = {
  goals: "I'm trying to get ahead of the market while it's down. I want to maximize short-term gains.",
  budget: "About a grand. I'm willing to risk it all to multiply it, hopping coins.",
  lossLimit: "Daily loss limit can be 50%. Go big or go home.",
  coins: "You can pick for me.",
  draft: "Draft all three, dealer's choice.",
} as const;

export const PAPER_BALANCE = "1000";
export const DAILY_LOSS_LIMIT_PCT = "50";

// ---- the markets Krell picks -------------------------------------------------

export type Market = {
  coin: "BTC" | "ETH" | "SOL";
  /** The pair as Krell writes it to the market tools. */
  pair: string;
  /** Kraken's own symbol: what `load_candles` files the cache under and what a paper arm is keyed by. */
  symbol: string;
  label: string;
  /** A complete, valid pack, its entry sized at `riskCap` percent. Krell leaves `id` out; `draft` makes one. */
  pack(riskCap: number): Record<string, unknown>;
};

function pack(
  label: string,
  symbol: string,
  indicators: Record<string, unknown>,
  entry: unknown,
  exit: unknown,
  stopPct: number,
): (riskCap: number) => Record<string, unknown> {
  return (riskCap) => ({
    schema_version: 1,
    version: "1.0.0",
    label,
    author: "krell",
    timeframe: "1h",
    indicators,
    entry,
    exit,
    risk: { max_account_pct: riskCap, stop: { type: "pct", pct: stopPct } },
    markets: [{ venue: "kraken", pair: symbol }],
  });
}

export const MARKETS: readonly Market[] = [
  {
    coin: "BTC",
    pair: "BTC/USD",
    symbol: "XXBTZUSD",
    label: "BTC trend rider",
    pack: pack(
      "BTC trend rider",
      "BTCUSD",
      { fast: { fn: "ema", src: "close", len: 9 }, slow: { fn: "sma", src: "close", len: 21 } },
      ["fast", "crosses_above", "slow"],
      ["fast", "crosses_below", "slow"],
      4,
    ),
  },
  {
    coin: "ETH",
    pair: "ETH/USD",
    symbol: "ETHUSD",
    label: "ETH momentum",
    pack: pack(
      "ETH momentum",
      "ETHUSD",
      { mom: { fn: "roc", src: "close", len: 6 }, trend: { fn: "ema", src: "close", len: 30 } },
      { all: [["mom", ">", 0], ["close", ">", "trend"]] },
      { any: [["mom", "<", 0]] },
      3,
    ),
  },
  {
    coin: "SOL",
    pair: "SOL/USD",
    symbol: "SOLUSD",
    label: "SOL fast swing",
    pack: pack(
      "SOL fast swing",
      "SOLUSD",
      { fast: { fn: "ema", src: "close", len: 5 }, slow: { fn: "ema", src: "close", len: 20 } },
      ["fast", "crosses_above", "slow"],
      { any: [["fast", "crosses_below", "slow"], ["close", "<", "slow"]] },
      6,
    ),
  },
];

export const TIMEFRAME = "1h";
/** The timeframe Krell asks about first, which nothing has cached. */
export const MISSING_TIMEFRAME = "4h";

/** The home-relative cache file for a Kraken market (`krellbot.data.cache.cache_path`). */
export function cacheFile(symbol: string, timeframe = TIMEFRAME): string {
  return `cache/kraken__${symbol}__${timeframe}.csv`;
}

/** Krell's own tools: the loop answers them, so the core never journals them. */
export const LOCAL_TOOLS: ReadonlySet<string> = new Set(["set_profile", "highlight", "suggest_replies"]);

// ---- reading what the engine sent ----------------------------------------------

type Json = Record<string, unknown>;

function isRecord(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) return content.map((part) => (isRecord(part) && typeof part.text === "string" ? part.text : "")).join("");
  return "";
}

const WRAPPED = /<tool_result tool="([a-z0-9_]+)">([\s\S]*?)<\/tool_result>/g;

/** Every `<tool_result>` in `content`, parsed. The engine escapes `<`, `>` and `&` inside, so the JSON is exact. */
export function unwrapResults(content: string): Array<{ tool: string; result: Json }> {
  return Array.from(content.matchAll(WRAPPED), (match) => {
    const parsed: unknown = JSON.parse(match[2]);
    if (!isRecord(parsed)) throw new Error(`a ${match[1]} tool result is not an object`);
    return { tool: match[1], result: parsed };
  });
}

/** One tool call Krell made, with the result the engine answered it with (null while unanswered). */
export type SeenCall = {
  /** The index of the user message that opened the turn (each person's message, or engine note, starts one). */
  turn: number;
  id: string;
  name: string;
  args: Json;
  result: Json | null;
};

/** Every tool call in the request's history, in order, with its answer. */
export function seenCalls(view: ChatRequestView): SeenCall[] {
  const calls: SeenCall[] = [];
  const byId = new Map<string, SeenCall>();
  let turn = -1;
  for (const message of view.messages) {
    if (message.role === "user") turn += 1;
    if (message.role === "assistant" && Array.isArray(message.tool_calls)) {
      for (const call of message.tool_calls) {
        if (!isRecord(call) || typeof call.id !== "string" || !isRecord(call.function)) continue;
        const raw = call.function.arguments;
        const args: unknown = typeof raw === "string" ? JSON.parse(raw) : raw;
        const seen: SeenCall = {
          turn,
          id: call.id,
          name: String(call.function.name),
          args: isRecord(args) ? args : {},
          result: null,
        };
        calls.push(seen);
        byId.set(seen.id, seen);
      }
    }
    if (message.role === "tool" && typeof message.tool_call_id === "string") {
      const seen = byId.get(message.tool_call_id);
      const [wrapped] = unwrapResults(text(message.content));
      if (seen && wrapped) seen.result = wrapped.result;
    }
  }
  return calls;
}

/** Results the engine reported in a user note: what a confirmed call returned. */
export function confirmedResults(view: ChatRequestView): Array<{ tool: string; result: Json }> {
  return view.messages.filter((m) => m.role === "user").flatMap((m) => unwrapResults(text(m.content)));
}

function callsOf(view: ChatRequestView, name: string): SeenCall[] {
  return seenCalls(view).filter((call) => call.name === name);
}

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function record(value: unknown): Json {
  return isRecord(value) ? value : {};
}

// ---- steps whose reply depends on the request ----------------------------------

/**
 * A step whose reply is built from the request it answers, once that request
 * has matched `expect`. `build` may also check the request: a thrown error
 * refuses it, and the scripted model records why.
 */
function liveStep(name: string, expect: ScriptedExpect, build: (view: ChatRequestView) => ScriptedReply): ScriptStep {
  let built: ScriptedReply | null = null;
  const check = expect.where;
  const reply: ScriptedReply = {
    get text() {
      return built?.text;
    },
    get toolCalls() {
      return built?.toolCalls;
    },
    get usage() {
      return built?.usage;
    },
    get finishReason() {
      return built?.finishReason;
    },
  };
  return {
    name,
    expect: {
      ...expect,
      where(view) {
        const verdict = check ? check(view) : true;
        if (verdict !== true) return verdict;
        built = build(view);
        return true;
      },
    },
    reply,
  };
}

function need(condition: unknown, reason: string): asserts condition {
  if (!condition) throw new Error(reason);
}

// ---- the session ------------------------------------------------------------------

/** What Krell learned along the way; the journey reads it back to check the screen. */
export type SessionFacts = {
  riskCap: number | null;
  requiresLossLimit: boolean;
  rowsCached: number | null;
  /** Each coin's `dataset_csv`, as its `market_snapshot` result named it. */
  datasets: Map<string, string>;
  revisions: Map<string, string>;
  backtests: Map<string, { returnPct: number; drawdownPct: number; trades: number }>;
  /** The coin Krell offers to arm, and the exact params of that call. */
  armed: { market: Market; params: Json } | null;
};

const pct = (value: number, signed = false): string => `${signed && value >= 0 ? "+" : ""}${value.toFixed(2)}%`;

/** The line Krell writes for one backtest; the journey looks for these exact strings on screen. */
export function backtestLine(market: Market, facts: SessionFacts): string {
  const run = facts.backtests.get(market.coin);
  if (!run) throw new Error(`no backtest for ${market.coin}`);
  return `${market.label}: ${pct(run.returnPct, true)} return, ${pct(run.drawdownPct)} max drawdown, ${run.trades} trades`;
}

/** Krell's first words in each reply, so the journey can wait for each one. */
export const SAYS = {
  standard: "Standard it is.",
  askBudget: "Short-term gains, noted.",
  askLossLimit: "All in on $1,000.",
  checking: "Let me check your limits first.",
  askCoins: "50% a day it is.",
  pickCoins: "Dealer's choice, then: BTC, ETH and SOL.",
  onIt: "On it. First, the price data.",
  offerLoad: "No 4h candles here yet",
  afterNotNow: "No worries, the cached 1h candles will do.",
  results: "Here's the simulated run",
  armed: "Armed on paper.",
} as const;

const KRELL_TOOLS = ["set_profile", "read", "market_snapshot", "load_candles", "draft", "backtest", "paper_arm"];

/** The scripted model's own estimate of a request's prompt (about four characters a token). */
export function promptTokens(view: ChatRequestView): number {
  return Math.max(1, Math.ceil(JSON.stringify(view.messages).length / 4));
}

/**
 * Refuse any request bigger than `contextWindow` tokens, before its step
 * answers, as a provider with that context window does.
 */
export function withinContext(steps: ScriptStep[], contextWindow: number): ScriptStep[] {
  return steps.map((step) => {
    const check = step.expect?.where;
    return {
      ...step,
      expect: {
        ...step.expect,
        where(view) {
          const tokens = promptTokens(view);
          if (tokens > contextWindow) return `the request is about ${tokens} tokens, over the model's ${contextWindow}-token context window`;
          return check ? check(view) : true;
        },
      },
    };
  });
}

export type SessionOptions = {
  /** Refuse requests over this many tokens, as a real provider would. Unset: no limit. */
  contextWindow?: number;
};

export function firstSessionScript(options: SessionOptions = {}): { steps: ScriptStep[]; facts: SessionFacts } {
  const facts: SessionFacts = { riskCap: null, requiresLossLimit: false, rowsCached: null, datasets: new Map(), revisions: new Map(), backtests: new Map(), armed: null };

  const steps: ScriptStep[] = [
    // 1. The person pressed Standard.
    {
      name: "standard mode: ask about goals",
      expect: { lastUserIncludes: "Standard", systemIncludes: "Mode: standard", toolsInclude: KRELL_TOOLS },
      reply: { text: `🐢 ${SAYS.standard} Quick chat before we build anything: what do you want Krellbot to do for you?` },
    },
    // 2. Goals.
    {
      name: "save the goals",
      expect: { lastUserIncludes: "get ahead of the market" },
      reply: {
        toolCalls: [{ name: "set_profile", arguments: { goals: "Get ahead of the market while it's down; maximize short-term gains" } }],
      },
    },
    {
      name: "ask about budget and risk",
      expect: { toolResult: { name: "set_profile", includes: '"ok":true' } },
      reply: { text: `${SAYS.askBudget} How much are we playing with, and how much of it are you OK losing?` },
    },
    // 3. Budget and risk.
    {
      name: "save the budget and risk",
      expect: { lastUserIncludes: "About a grand" },
      reply: {
        toolCalls: [
          {
            name: "set_profile",
            arguments: { budget: "About $1,000", risk_tolerance: "Willing to risk it all to multiply it, hopping coins" },
          },
        ],
      },
    },
    {
      name: "ask about a daily loss limit",
      // The engine hands the saved profile back in the system prompt.
      expect: { systemIncludes: "About $1,000", toolResult: { name: "set_profile", includes: "About $1,000" } },
      reply: {
        text: `${SAYS.askLossLimit} On paper, that's your call. Last one: how big a loss in one day should make a strategy sit out the rest of the day?`,
      },
    },
    // 4. The daily loss limit: Krell checks the person's limits before agreeing.
    {
      name: "check the limits",
      expect: { lastUserIncludes: "Daily loss limit can be 50%" },
      reply: { text: SAYS.checking, toolCalls: [{ name: "read", arguments: {} }] },
    },
    liveStep("save the loss limit inside the limits", { toolResult: { name: "read", includes: '"policy"' } }, (view) => {
      const [read] = callsOf(view, "read");
      const agents = record(record(read?.result?.policy).agents);
      need(agents.require_daily_loss_limit === true || agents.require_daily_loss_limit === false, "read: no agent limits in the policy");
      facts.requiresLossLimit = agents.require_daily_loss_limit === true;
      const cap = Number(agents.max_risk_cap_pct);
      need(Number.isInteger(cap) && cap >= 1, `read: max_risk_cap_pct ${JSON.stringify(agents.max_risk_cap_pct)} is not a whole percent`);
      need(Number(agents.max_paper_balance) >= Number(PAPER_BALANCE), "read: the paper balance limit is below $1,000");
      // Decision 10: on paper the default cap is 100%, so "risk it all" fits inside the person's own limits.
      need(cap >= RISK_IT_ALL_PCT, `read: the risk cap ${cap}% is below the person's "risk it all" (${RISK_IT_ALL_PCT}%)`);
      facts.riskCap = cap;
      return {
        toolCalls: [
          { name: "set_profile", arguments: { risk_tolerance: "Willing to risk it all, hopping coins; 50% daily loss limit" } },
        ],
      };
    }),
    liveStep(
      "say the loss limit and name the risk cap",
      { toolResult: { name: "set_profile", includes: "50% daily loss limit" } },
      () => ({
        // Krell says only what a tool result told her: `read` reported whether a daily loss limit is required
        // and the risk cap; it said nothing about a range, so she does not claim one.
        text:
          `${SAYS.askCoins} ${facts.requiresLossLimit ? "Your limits ask for a daily loss limit on every arm, so I'll put 50% on it. " : "I'll put 50% on the arm. "}` +
          `Risk it all it is: each entry puts ${RISK_IT_ALL_PCT}% of the paper balance to work, and Settings → Agents & limits allows that. ` +
          "Which coins are we hopping?",
      }),
    ),
    // 5. Dealer's choice.
    {
      name: "pick the coins",
      expect: { lastUserIncludes: "pick for me" },
      reply: {
        text:
          `${SAYS.pickCoins} They're the most traded coins, so their price data is the cleanest to test on. ` +
          "Not financial advice, just a starting lineup. Want me to draft all three?",
      },
    },
    // 6. Draft all three: look for data first.
    {
      name: "look for 4h prices",
      expect: { lastUserIncludes: "Draft all three" },
      reply: {
        text: SAYS.onIt,
        toolCalls: [{ name: "market_snapshot", arguments: { venue: "kraken", pair: "BTC/USD", timeframe: MISSING_TIMEFRAME, bars: 5 } }],
      },
    },
    {
      name: "no 4h data: offer to load it",
      expect: {
        toolResult: {
          name: "market_snapshot",
          arguments: { timeframe: MISSING_TIMEFRAME },
          // M39.2: the refusal names the next step.
          includes: /"code":"market_snapshot_not_found".*load_candles|load_candles.*"code":"market_snapshot_not_found"/,
        },
      },
      reply: {
        text:
          `${SAYS.offerLoad}. I can load 4h candles for BTC from Kraken first. ` +
          "It's public data and needs no keys, and nothing is fetched until you press Confirm.",
        toolCalls: [{ name: "load_candles", arguments: { venue: "kraken", pair: "BTC/USD", timeframe: MISSING_TIMEFRAME, bars: 500 } }],
      },
    },
    // 7. The person pressed Not now: one long turn. Krell looks at what is cached, checks the workspace,
    // drafts and backtests all three, and offers the paper arm: 11 counted calls, more than the old cap of 8.
    liveStep("not now: look at the cached 1h prices", { lastUserIncludes: "pressed Not now on the load_candles card" }, (view) => {
      const loads = callsOf(view, "load_candles");
      need(loads.length === 1 && loads[0].result?.effect === "needs_confirm", "load_candles did something other than ask once");
      return {
        text: `${SAYS.afterNotNow} Let me see what is already cached.`,
        toolCalls: MARKETS.map((m) => ({
          name: "market_snapshot",
          arguments: { venue: "kraken", pair: m.pair, timeframe: TIMEFRAME, bars: 5 },
        })),
      };
    }),
    liveStep(
      "1h is cached: check the workspace before drafting",
      { toolResult: { name: "market_snapshot", arguments: { pair: "SOL/USD", timeframe: TIMEFRAME } } },
      (view) => {
        const snapshots = callsOf(view, "market_snapshot").filter((c) => c.args.timeframe === TIMEFRAME);
        need(snapshots.length === MARKETS.length, `expected ${MARKETS.length} 1h snapshots, saw ${snapshots.length}`);
        const rows = snapshots.map((c) => {
          need(c.result?.ok === true, `market_snapshot ${str(c.args.pair)} 1h was not ok: ${JSON.stringify(c.result?.code)}`);
          const market = MARKETS.find((m) => m.pair === c.args.pair);
          need(market, `a snapshot came back for an unknown pair ${JSON.stringify(c.args.pair)}`);
          need(typeof c.result.dataset_csv === "string" && c.result.dataset_csv !== "", `market_snapshot ${str(c.args.pair)} 1h named no dataset_csv`);
          facts.datasets.set(market.coin, c.result.dataset_csv);
          return Number(c.result.rows_total);
        });
        need(new Set(rows).size === 1 && rows[0] >= 100, `the cached 1h series differ or are short: ${rows.join(", ")}`);
        facts.rowsCached = rows[0];
        return { toolCalls: [{ name: "read", arguments: {} }] };
      },
    ),
    liveStep("draft all three", { toolResult: { name: "read", includes: '"policy"' } }, (view) => {
      const reads = callsOf(view, "read");
      need(reads.length === 2, `expected 2 reads, saw ${reads.length}`);
      const agents = record(record(reads[1].result?.policy).agents);
      need(Number(agents.max_risk_cap_pct) === facts.riskCap, "the risk cap changed between the two reads");
      need(facts.riskCap !== null, "the risk cap was never read");
      const drafts: ScriptedToolCall[] = MARKETS.map((m) => ({ name: "draft", arguments: { pack: m.pack(RISK_IT_ALL_PCT) } }));
      return { text: "Nothing is armed or drafted yet, and the cached 1h candles cover all three. Drafting all three now.", toolCalls: drafts };
    }),
    liveStep("backtest all three drafts", { toolResult: { name: "draft", includes: "SOL fast swing" } }, (view) => {
      const drafts = callsOf(view, "draft");
      need(drafts.length === MARKETS.length, `expected ${MARKETS.length} drafts, saw ${drafts.length}`);
      for (const call of drafts) {
        const summary = record(call.result?.result);
        const label = str(record(summary.pack).label);
        need(call.result?.ok === true, `draft ${label}: ${str(call.result?.code)} ${str(call.result?.message)}`);
        need(summary.runnable === true && Array.isArray(summary.errors) && summary.errors.length === 0, `draft ${label} is not runnable: ${JSON.stringify(summary.errors)}`);
        const market = MARKETS.find((m) => m.label === label);
        need(market, `a draft came back with an unknown label ${JSON.stringify(label)}`);
        facts.revisions.set(market.coin, str(summary.revision_id));
      }
      return {
        toolCalls: MARKETS.map((m) => ({
          name: "backtest",
          arguments: { revision_id: facts.revisions.get(m.coin), venue: "kraken", dataset_csv: facts.datasets.get(m.coin) },
        })),
      };
    }),
    liveStep("share the simulated results and offer a paper arm", { toolResult: { name: "backtest", includes: '"ok":true' } }, (view) => {
      const runs = callsOf(view, "backtest");
      need(runs.length === MARKETS.length, `expected ${MARKETS.length} backtests, saw ${runs.length}`);
      for (const call of runs) {
        const market = MARKETS.find((m) => facts.revisions.get(m.coin) === call.args.revision_id);
        need(market, "a backtest ran a revision Krell did not draft");
        need(call.result?.ok === true, `backtest ${market.coin}: ${str(call.result?.code)} ${str(call.result?.message)}`);
        const labels = call.result.labels;
        need(Array.isArray(labels) && labels.includes("simulated"), `backtest ${market.coin} has no simulated label`);
        const metrics = record(record(call.result.legacy_receipt).metrics);
        const returnPct = Number(metrics.total_return_pct);
        const drawdownPct = Number(metrics.max_drawdown_pct);
        const trades = Number(metrics.trade_count);
        need([returnPct, drawdownPct, trades].every(Number.isFinite), `backtest ${market.coin} has no metrics`);
        facts.backtests.set(market.coin, { returnPct, drawdownPct, trades });
      }
      const best = [...MARKETS].sort((a, b) => facts.backtests.get(b.coin)!.returnPct - facts.backtests.get(a.coin)!.returnPct)[0];
      const params = {
        revision_id: facts.revisions.get(best.coin),
        venue: "kraken",
        paper_balance: PAPER_BALANCE,
        daily_loss_limit_pct: DAILY_LOSS_LIMIT_PCT,
      };
      facts.armed = { market: best, params };
      return {
        text:
          `${SAYS.results} on ${facts.rowsCached} hours of cached 1h candles. Simulated, not market performance: ` +
          MARKETS.map((m) => backtestLine(m, facts)).join("; ") +
          `. ${best.label} came out on top, so here's a paper arm for it with your $1,000 and your 50% daily loss limit. ` +
          "Nothing runs until you press Confirm.",
        toolCalls: [{ name: "paper_arm", arguments: params }],
      };
    }),
    // 8. The person pressed Confirm.
    liveStep(
      "confirmed: say what is running",
      { lastUserIncludes: "pressed Confirm on the paper_arm card, and Krellbot ran that call once" },
      (view) => {
        const [armed] = confirmedResults(view).filter((r) => r.tool === "paper_arm");
        need(armed?.result.ok === true, `the confirmed paper_arm did not arm: ${JSON.stringify(armed?.result.code)}`);
        need(facts.armed, "Krell never offered a paper arm");
        return {
          text:
            `${SAYS.armed} ${facts.armed.market.label} is running on simulated funds: $1,000 to start, ` +
            "with your 50% daily loss limit. Watch it under Run.",
        };
      },
    ),
  ];
  return { steps: options.contextWindow === undefined ? steps : withinContext(steps, options.contextWindow), facts };
}

// ---- the Armed card on its own ------------------------------------------------

export const ARM_ONLY = { ask: "Draft a BTC trend strategy and put it on paper with $1,000 and a 50% daily loss limit." } as const;

/** A short script that drafts one strategy and offers its paper arm, for the Armed card's own check. */
export function armOnlyScript(): ScriptStep[] {
  const btc = MARKETS[0];
  let revision = "";
  return [
    {
      name: "draft one strategy",
      expect: { lastUserIncludes: "Draft a BTC trend strategy" },
      reply: { toolCalls: [{ name: "draft", arguments: { pack: btc.pack(2) } }] },
    },
    liveStep("offer its paper arm", { toolResult: { name: "draft", includes: '"runnable":true' } }, (view) => {
      const [draft] = callsOf(view, "draft");
      revision = str(record(draft?.result?.result).revision_id);
      need(revision, "the draft has no revision id");
      return {
        text: "Drafted. Press Confirm to put it on paper.",
        toolCalls: [
          {
            name: "paper_arm",
            arguments: { revision_id: revision, venue: "kraken", paper_balance: PAPER_BALANCE, daily_loss_limit_pct: DAILY_LOSS_LIMIT_PCT },
          },
        ],
      };
    }),
    {
      name: "confirmed",
      expect: { lastUserIncludes: "pressed Confirm on the paper_arm card, and Krellbot ran that call once" },
      reply: { text: SAYS.armed },
    },
  ];
}
