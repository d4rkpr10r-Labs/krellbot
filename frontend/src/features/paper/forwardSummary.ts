/**
 * The review of a forward grid or basket plan, read from its saved bytes as
 * the engine runs it: `execution/grid.replay_grid` for a grid,
 * `application/basket.replay_basket` for a basket, and
 * `application/forward` for when an account lets a bar buy. Only these two
 * kinds are read here: any other plan gets no review, a margin plan included,
 * though forward margin accounts run too. The engine still validates the
 * revision.
 * tests/test_forward_plan_review_matches_the_engine.py runs the engine on the
 * plans of forwardPlanExamples.json for every claim made below.
 */
import { formatMarket, humanPair, type MarketName } from "../../components/format/marketName";

type Fields = Record<string, unknown>;
type Summary = { market: string; trigger: string; size: string; loss: string; blocks: string };

export type ForwardInputs = {
  /** Every market the revision names, as `explainPack` reads them. */
  markets: MarketName[];
  /** The market chosen for this start, when there is one. */
  chosen?: MarketName;
  /** "1h (one bar per hour)". */
  timeframe: string;
  entryRule: string;
  exitRule: string;
};

// The schema's amount: up to 12 digits each side.
const AMOUNT = /^(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,12})?$/;
// Exact decimals as integers of 10^-40: every amount and percentage below fits.
const SCALE = 40;
const LOT = "0.00000001";

/** Exactly these keys, and every one of them. */
const shape = (value: unknown, keys: string[]): value is Fields =>
  !!value && typeof value === "object" && !Array.isArray(value) &&
  Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
const count = (n: unknown, min: number, max: number): n is number =>
  typeof n === "number" && Number.isSafeInteger(n) && n >= min && n <= max;

function scaled(whole: string, fraction: string, exponent: number): bigint | null {
  const shift = SCALE - fraction.length + exponent;
  if (shift < 0) return null;
  return BigInt(whole + fraction) * 10n ** BigInt(shift);
}

function plain(value: bigint): string {
  const digits = value.toString().padStart(SCALE + 1, "0");
  const fraction = digits.slice(-SCALE).replace(/0+$/, "");
  return digits.slice(0, -SCALE) + (fraction ? "." + fraction : "");
}

/** A plan amount ("10.5") as an exact integer, or null. */
function amount(raw: unknown): bigint | null {
  if (typeof raw !== "string" || !AMOUNT.test(raw)) return null;
  const [whole, fraction = ""] = raw.split(".");
  return scaled(whole, fraction, 0);
}

/**
 * A positive JSON number in (0, max] as the exact decimal the engine reads
 * (`Decimal(str(x))`, `Fraction(str(x))`): Python and JavaScript both write a
 * float with its shortest round-trip digits.
 */
function number(raw: unknown, max: number): bigint | null {
  if (typeof raw !== "number" || !Number.isFinite(raw) || !(raw > 0) || raw > max) return null;
  const parts = /^(\d+)(?:\.(\d+))?(?:e([+-]\d+))?$/.exec(String(raw));
  return parts ? scaled(parts[1], parts[2] ?? "", Number(parts[3] ?? 0)) : null;
}

const HUNDRED = 100n * 10n ** BigInt(SCALE);

// `application/research_portfolio.read_market`, which the basket engine reads each pair with. Kraken's legacy
// codes and its aliases, from that module and `data/instruments._KRAKEN_BASES`.
const KRAKEN_LEGACY = new Set([
  "XETC", "XETH", "XLTC", "XMLN", "XREP", "XXBT", "XXDG", "XXLM", "XXMR", "XXRP", "XZEC",
  "ZAUD", "ZCAD", "ZEUR", "ZGBP", "ZJPY", "ZUSD",
]);
const KRAKEN_ALIASES: Record<string, string> = { XBT: "BTC", XDG: "DOGE" };
const USD_QUOTES = ["PYUSD", "RLUSD", "FDUSD", "TUSD", "BUSD", "USDT", "USDC", "USD"];
const COMMON_QUOTES = new Set(["USD", "USDT", "USDC"]);

function asset(venue: string, code: string): string {
  const plainCode = venue === "kraken" && KRAKEN_LEGACY.has(code) ? code.slice(1) : code;
  return KRAKEN_ALIASES[plainCode] ?? plainCode;
}

/**
 * The asset and quote the engine reads a basket pair as, or null when it
 * refuses the pair or reads it in a way this mirror leaves to the engine (a
 * Kraken symbol ending in a legacy code, other than two of them).
 */
export function basketPair(venue: string, pair: string): [string, string] | null {
  const dashed = /^([A-Z0-9]{2,12})[/-]([A-Z0-9]{2,12})$/.exec(pair);
  if (dashed) return [asset(venue, dashed[1]), asset(venue, dashed[2])];
  if (!/^[A-Z0-9]{4,20}$/.test(pair)) return null;
  if (venue === "kraken" && pair.length === 8 && KRAKEN_LEGACY.has(pair.slice(0, 4)) && KRAKEN_LEGACY.has(pair.slice(4))) {
    return [asset(venue, pair.slice(0, 4)), asset(venue, pair.slice(4))];
  }
  if (venue === "kraken" && [...KRAKEN_LEGACY].some(code => pair.endsWith(code) && pair.length - 4 >= 2)) return null;
  const readings = new Map<string, [string, string]>();
  for (const quote of USD_QUOTES) {
    const base = pair.slice(0, -quote.length);
    if (pair.endsWith(quote) && base.length >= (COMMON_QUOTES.has(quote) ? 2 : 3)) {
      const read: [string, string] = [asset(venue, base), asset(venue, quote)];
      readings.set(read.join("/"), read);
    }
  }
  if (readings.size) return readings.size === 1 ? [...readings.values()][0] : null;
  // `application/paper.base_quote`, for a symbol with no USD-family reading.
  const quote = ["USDT", "USDC", "USD"].find(suffix => pair.endsWith(suffix) && pair.length > suffix.length);
  if (quote) return [asset(venue, pair.slice(0, -quote.length)), asset(venue, quote)];
  return pair.length >= 6 ? [asset(venue, pair.slice(0, -3)), asset(venue, pair.slice(-3))] : null;
}

function list(words: string[]): string {
  return words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}` : words[0];
}

// `application/forward.start` and `advance`: what lets a bar of an account buy.
const ACCOUNT = "The account moves only when you send it the next closed bar. The bars you start it with never buy, " +
  "nor does a bar that opened before you started. A later bar buys only if it is still the latest closed bar when " +
  "you send it, entries were not frozen when you last sent bars before it opened, no freeze has started or ended " +
  "since, no close was requested and every paper loss limit is clear. With a limit in the account's currency, it " +
  "must also have closed within the price age. A bar that cannot buy still sells.";
// `advance`: within 1% of an engine bound this bar buys nothing and the next one sells; past it no bar is taken.
const CLOSES = "Near its engine limits the account closes itself: that bar buys nothing and the next sells everything " +
  "at its open.";
const DEPTH_CLOSES = "Near its engine limits the account closes itself: that bar buys nothing, later bars sell only " +
  "into recorded bids, and what they have not sold when the limits are reached stays held for good.";
// `pack/evaluate._decide`: a bar where an indicator the rules use has no value is warm-up, whatever the exit rule says.
// The next bar acts on it, so that bar itself still trades on the bar before it.
const NO_VALUE = "A bar where an indicator in the rules has no value counts for neither rule: on the next bar";
const COSTS = "Each buy and sale pays only the fee rate set when the account starts.";
const WHOLE_CASH = "Repeated trades can lose all the account's cash.";

/** The stop the grid sets when a level buys, or null for one the engine does not read. */
function gridStop(stop: unknown): { words: string; zero: boolean; atr: boolean } | null {
  if (shape(stop, ["type", "pct"]) && stop.type === "pct") {
    const pct = number(stop.pct, 100);
    if (pct === null) return null;
    return pct === HUNDRED
      ? { words: "Each level's stop is set at zero, so it never sells.", zero: true, atr: false }
      : { words: `Each level's stop is set once, when it buys, ${plain(pct)}% below its buy price.`, zero: false, atr: false };
  }
  if (shape(stop, ["type", "len", "mult"]) && stop.type === "atr" && count(stop.len, 2, 600)) {
    const mult = number(stop.mult, 20);
    return mult === null ? null : {
      words: `Each level's stop is set once, when it buys, at its buy price minus ${plain(mult)} × the ${stop.len}-bar ` +
        "average true range of the last closed bar; one that would be below zero sits at zero and never sells.",
      zero: false,
      atr: true,
    };
  }
  return null;
}

function gridSummary(pack: Fields, inputs: ForwardInputs): Summary | null {
  const execution = pack.execution as Fields;
  const { entries, grid } = execution;
  if (!shape(grid, ["sell_limits", "model"]) || (grid.model !== "grid_cross" && grid.model !== "depth_constrained")) {
    return null;
  }
  const sells = grid.sell_limits;
  if (!Array.isArray(entries) || !Array.isArray(sells) || entries.length < 2 || entries.length > 50 ||
      sells.length !== entries.length) return null;
  if (pack.mode !== undefined &&
      !(shape(pack.mode, ["kind", "levels"]) && pack.mode.kind === "grid" && pack.mode.levels === entries.length)) {
    return null;
  }
  const risk = pack.risk;
  if (!shape(risk, ["max_account_pct", "stop"]) || !count(risk.max_account_pct, 1, 100)) return null;
  const stop = gridStop(risk.stop);
  if (!stop) return null;
  const buys = new Set<bigint>();
  const levels: string[] = [];
  let total = 0;
  for (const [index, row] of entries.entries()) {
    if (!shape(row, ["order_type", "limit_price", "time_in_force", "weight_bps"]) || row.order_type !== "limit" ||
        row.time_in_force !== "gtc" || !count(row.weight_bps, 1, 10000)) return null;
    const buy = amount(row.limit_price);
    const sell = amount(sells[index]);
    if (!buy || sell === null || sell <= buy || buys.has(buy)) return null;
    buys.add(buy);
    total += row.weight_bps;
    levels.push(`${row.limit_price as string} → ${sells[index] as string} (${row.weight_bps / 100}%)`);
  }
  if (total !== 10000) return null;

  const depth = grid.model === "depth_constrained";
  const pct = risk.max_account_pct;
  const chosen = inputs.chosen ? [inputs.chosen] : inputs.markets;
  const names = chosen.map(formatMarket).join(", ");
  const market = chosen.length > 1
    ? `One market you choose when you start: ${names} · ${inputs.timeframe}`
    : `${names} · ${inputs.timeframe}`;

  const trigger = "After a closed bar where the entry rule held, each empty level whose price is under that bar's " +
    `close tries to buy on the next bar: ${inputs.entryRule} ` +
    (depth
      ? "It fills at its price against recorded asks at or under it, and sells at its target on a later bar against " +
        "recorded bids at or over it, each only up to the size shown. "
      : "It fills at its price if that bar's low goes below it, and sells at its target on a later bar whose high " +
        "goes above it. ") +
    "After a closed bar where the exit rule holds, every level holding units sells " +
    `${depth ? "into the next recorded bids" : "at the next open"}: ${inputs.exitRule} The exit rule wins if both hold. ` +
    `${NO_VALUE} nothing buys and the exit rule cannot start a sale, but stops and targets still sell. ` +
    "The grid cannot go short.";

  const size = `The grid's cash is ${pct}% of the starting cash. ` +
    `Buy → target (share): ${levels.join(", ")}. A level's share pays for its buy and fee in whole ${LOT} units ` +
    `and stays the same after gains or losses. ${COSTS}`;

  const loss = `${stop.words} ` +
    (stop.zero
      ? ""
      : depth
        ? "A bar whose low reaches it, or whose closing best bid is at or under it, the buying bar included, sells " +
          "the level into recorded bids at no more than the stop; bids too thin leave units for later bids. " +
          "If a bar reaches both a level's stop and its target, the stop sells. "
        : "A bar whose low reaches it, the buying bar included, sells the level at the stop, or at the open if that " +
          "is lower. If a bar reaches both a level's stop and its target, the stop sells. ") +
    WHOLE_CASH;

  const blocks = `${ACCOUNT} ${depth ? DEPTH_CLOSES : CLOSES} ` +
    (stop.atr ? "No level buys after a bar where the stop's average true range has no value. " : "") +
    "A level buys again only after it has sold; low cash shrinks or skips a buy, and a level whose share cannot pay " +
    `for ${LOT} units never buys.` +
    (depth ? " While any level still has stop or exit units to sell, no level buys." : "");
  return { market, trigger, size, loss, blocks };
}

function basketSummary(pack: Fields, inputs: ForwardInputs): Summary | null {
  const execution = pack.execution as Fields;
  const { entries, basket } = execution;
  const { mode, markets, risk } = pack;
  if (!Array.isArray(entries) || entries.length !== 1 || !shape(entries[0], ["order_type", "time_in_force", "weight_bps"]) ||
      entries[0].order_type !== "market" || entries[0].time_in_force !== "ioc" || entries[0].weight_bps !== 10000) {
    return null;
  }
  if (!shape(basket, ["signal_pair", "model"]) || basket.model !== "basket_next_open" ||
      !shape(mode, ["kind", "targets", "threshold_pct"]) || mode.kind !== "rebalance" ||
      !Array.isArray(mode.targets) || mode.targets.length < 1 || mode.targets.length > 8 ||
      !shape(risk, ["max_account_pct", "stop"]) || !count(risk.max_account_pct, 1, 100) ||
      !shape(risk.stop, ["type", "pct"]) || risk.stop.type !== "pct" ||
      !Array.isArray(markets) || markets.length < 1 || markets.length > 4) return null;
  const threshold = number(mode.threshold_pct, 100);
  const stop = number(risk.stop.pct, 100);
  if (threshold === null || stop === null) return null;

  // One quote pool, one asset for each market, all on one venue (`application/basket._terms`).
  const assets = new Map<string, MarketName>();
  let quote: string | undefined;
  let signal: MarketName | undefined;
  for (const row of markets as MarketName[]) {
    const read = shape(row, ["venue", "pair"]) && typeof row.venue === "string" && typeof row.pair === "string" &&
      row.venue === (markets[0] as MarketName).venue ? basketPair(row.venue, row.pair) : null;
    if (!read || assets.has(read[0]) || read[0] === read[1] || (quote !== undefined && quote !== read[1])) return null;
    quote = read[1];
    assets.set(read[0], row);
    if (row.pair === basket.signal_pair) signal = row;
  }
  if (!signal || quote === undefined) return null;
  const weights = new Map<string, bigint>();
  const labels: string[] = [];
  let sum = 0n;
  for (const target of mode.targets) {
    if (!shape(target, ["symbol", "weight_pct"]) || typeof target.symbol !== "string" ||
        !/^[A-Z0-9]{1,16}$/.test(target.symbol) || weights.has(target.symbol)) return null;
    const weight = number(target.weight_pct, 100);
    if (weight === null || (target.symbol !== quote && !assets.has(target.symbol))) return null;
    weights.set(target.symbol, weight);
    sum += weight;
    labels.push(`${plain(weight)}% ${target.symbol}`);
  }
  const cash = weights.get(quote) ?? 0n;
  if (!weights.has(quote)) labels.push(`0% ${quote}`);
  const invested = HUNDRED - cash;
  if (sum !== HUNDRED || weights.size - (weights.has(quote) ? 1 : 0) !== assets.size ||
      invested > BigInt(risk.max_account_pct as number) * 10n ** BigInt(SCALE)) return null;

  const name = humanPair(signal) ?? signal.pair;
  const market = `${inputs.markets.map(formatMarket).join(", ")} · ${inputs.timeframe}`;
  const trigger = `Signals come from ${name}'s closed bars. At the open after a bar where the entry rule held, if ` +
    `any weight, cash included, is more than ${plain(threshold)} percentage points from its target, the basket sells ` +
    `what is over target, then buys what is under: ${inputs.entryRule} At the open after a bar where the exit rule ` +
    `holds, every asset sells: ${inputs.exitRule} The exit rule wins if both hold. ${NO_VALUE} nothing rebalances ` +
    "and the exit rule cannot start a sale, but stops still sell. The basket cannot go short.";
  const size = `One cash balance for every market. Targets: ${list(labels)}. A rebalance aims each weight at its ` +
    `target share of the basket's value at that open, after its own fees, in whole ${LOT} units. ${COSTS}`;
  const loss = `A rebalance aims for ${plain(invested)}% of the basket's value in assets; their share can grow ` +
    "between rebalances. " +
    (stop === HUNDRED
      ? "Each asset's stop sits at zero, so it never sells. "
      : `Each asset's stop sits ${plain(stop)}% below the highest price paid for it since it last held none. ` +
        "A bar whose low reaches it, the buying bar included, sells all of that asset at the stop, or at the open " +
        "if that is lower. ") +
    WHOLE_CASH;
  const blocks = `${ACCOUNT} ${CLOSES} Every market needs a bar at the same time. A bar whose open sold an asset at ` +
    "its stop does not rebalance.";
  return { market, trigger, size, loss, blocks };
}

/** Which forward plan a revision holds, valid or not: its execution names a grid or a basket. */
export function forwardKind(pack: unknown): "grid" | "basket" | null {
  if (!pack || typeof pack !== "object" || (pack as Fields).schema_version !== 1.1) return null;
  const execution = (pack as Fields).execution;
  if (!execution || typeof execution !== "object" || Array.isArray(execution)) return null;
  const grid = Object.hasOwn(execution, "grid");
  const basket = Object.hasOwn(execution, "basket");
  return grid === basket ? null : grid ? "grid" : "basket";
}

/** Null for any plan main cannot run as a forward grid or basket, or one these words cannot state exactly. */
export function forwardSummary(pack: unknown, inputs: ForwardInputs): Summary | null {
  const kind = forwardKind(pack);
  if (!kind || !inputs.markets.length || !inputs.entryRule || !inputs.exitRule ||
      /unknown indicator/.test(inputs.entryRule + inputs.exitRule)) return null;
  const execution = (pack as Fields).execution;
  if (!shape(execution, ["entries", kind])) return null;
  return kind === "grid" ? gridSummary(pack as Fields, inputs) : basketSummary(pack as Fields, inputs);
}
