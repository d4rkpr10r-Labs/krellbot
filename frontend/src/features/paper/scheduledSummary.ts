/**
 * The review of a scheduled 1.1 plan before Start, read from its saved bytes
 * as the paper engine runs it (docs/trading-modes.md): `execution.recurring`
 * for the cadence, each buy's amount and the cap, `execution.ladder` for
 * entry shares, profit sales and the trail, `execution.timing` for limits and
 * the holding time. The engine still validates the revision and its market.
 * The wording follows the Editor's plan terms. Amounts stay the plan's own
 * decimal text; the cap and the buys it allows are worked in exact decimals.
 */
type Fields = Record<string, unknown>;
type Summary = { market: string; trigger: string; size: string; loss: string; blocks: string };

const PLAN_KEYS = ["entries", "budget_schedule", "take_profits", "trailing_stop_bps", "limit_model", "time_exit_bars"];
// The schema's amount: up to 12 digits each side.
const AMOUNT = /^(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,12})?$/;
// A paper balance the arm form previews: up to 18 digits each side.
const BALANCE = /^(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,18})?$/;
// Exact decimals as integers of 10^-24: every amount, share and cap below fits.
const SCALE = 24;
// The engine works in Python's default decimal context: 28 significant digits.
const PRECISION = 28;

// The pack's stop as `explainPack` words it: "a percentage stop 5% below the entry price".
const STOP_RULE = /^(an? (?:percentage|ATR) stop) (.+) below the entry price$/;

const fields = (value: unknown, keys: string[]): value is Fields =>
  !!value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).every(key => keys.includes(key));
const count = (n: unknown, max: number): n is number =>
  typeof n === "number" && Number.isSafeInteger(n) && n >= 1 && n <= max;
const percent = (bps: number) => `${bps / 100}%`;
const bars = (n: number) => (n === 1 ? "1 bar" : `${n} bars`);

function exact(raw: unknown, pattern: RegExp): bigint | null {
  if (typeof raw !== "string" || !pattern.test(raw)) return null;
  const [whole, fraction = ""] = raw.split(".");
  return BigInt(whole + fraction.padEnd(SCALE, "0"));
}

function plain(value: bigint): string {
  const digits = value.toString().padStart(SCALE + 1, "0");
  const fraction = digits.slice(-SCALE).replace(/0+$/, "");
  return digits.slice(0, -SCALE) + (fraction ? "." + fraction : "");
}

/** Rounds half to even at 28 significant digits, as the engine's decimal context rounds a product. */
function engineRounded(value: bigint): bigint {
  const drop = value.toString().length - PRECISION;
  if (drop <= 0) return value;
  const unit = 10n ** BigInt(drop);
  const kept = value / unit;
  const rest = value % unit;
  const up = rest * 2n > unit || (rest * 2n === unit && kept % 2n === 1n);
  return (kept + (up ? 1n : 0n)) * unit;
}

type Entry = { weight: number; words: string; limit: boolean; resting: boolean };

function entry(row: unknown, limitModel: boolean): Entry | null {
  if (!fields(row, ["order_type", "time_in_force", "weight_bps", "limit_price", "timeout_bars"]) ||
      !count(row.weight_bps, 10000)) return null;
  const { order_type: type, time_in_force: duration, limit_price: price, timeout_bars: timeout } = row;
  if (type === "market") {
    if ((duration !== "ioc" && duration !== "fok") || price !== undefined || timeout !== undefined) return null;
    return { weight: row.weight_bps, words: "a market buy", limit: false, resting: false };
  }
  const ceiling = exact(price, AMOUNT);
  if (type !== "limit" || !limitModel || !ceiling) return null;
  if ((duration === "gtd") !== (timeout !== undefined)) return null;
  const at = `a limit at ${price as string}`;
  if (duration === "gtd" && count(timeout, 1_000_000)) {
    const next = timeout === 1 ? "the next bar" : `the next ${timeout} bars`;
    return { weight: row.weight_bps, words: `${at} that can fill on that bar or ${next}`, limit: true, resting: true };
  }
  if (duration === "gtc") {
    return { weight: row.weight_bps, words: `${at} that waits until it fills or is cancelled`, limit: true, resting: true };
  }
  if (duration === "ioc" || duration === "fok") {
    return { weight: row.weight_bps, words: `${at} tried on that bar only`, limit: true, resting: false };
  }
  return null;
}

function weighted<T extends { weight: number }>(rows: unknown, read: (row: unknown) => T | null): T[] | null {
  if (!Array.isArray(rows) || rows.length < 1 || rows.length > 50) return null;
  const result = rows.map(read);
  if (result.some(row => row === null)) return null;
  const parts = result as T[];
  return parts.reduce((total, row) => total + row.weight, 0) === 10000 ? parts : null;
}

/** "Sells 30% at 5% and 70% at 10% above the average buy price", as the Editor lists them. */
function sales(rows: unknown): string | null {
  let last = 0;
  const targets = weighted(rows, row => {
    if (!fields(row, ["gain_bps", "weight_bps"]) || !count(row.gain_bps, 1_000_000) || row.gain_bps <= last ||
        !count(row.weight_bps, 10000)) return null;
    last = row.gain_bps;
    return { weight: row.weight_bps, text: `${percent(row.weight_bps)} at ${percent(row.gain_bps)}` };
  });
  if (!targets) return null;
  const words = targets.map(row => row.text);
  const list = words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}` : words[0];
  return `Sells ${list} above the average buy price.`;
}

const PROTECTIONS = [
  ["cooldown", "cooldown"], ["stoploss_guard", "stop-loss guard"],
  ["drawdown_lock", "drawdown lock"], ["low_profit_lock", "low-profit lock"],
] as const;

/**
 * The saved `risk.protections` in words, for a scheduled plan's review and a
 * single-order one: the paper tick holds only new buys under them, after a
 * closed trade (`domain.protections`). It names the settings, never a lock
 * that holds now. Empty without protections; settings it cannot read say so.
 */
export function protectionText(config: unknown): string {
  if (config === undefined) return "";
  const unknown = " Its protection settings could not be read: check them before starting.";
  if (!fields(config, ["version", ...PROTECTIONS.map(([key]) => key)]) || config.version !== 1) return unknown;
  const holds: string[] = [];
  for (const [key, name] of PROTECTIONS) {
    const rule = config[key];
    if (rule === undefined) continue;
    if (!rule || typeof rule !== "object" || !count((rule as Fields).lock_bars, 1000)) return unknown;
    holds.push(`${name} (${bars((rule as Fields).lock_bars as number)})`);
  }
  if (!holds.length) return unknown;
  const list = holds.length > 1 ? `${holds.slice(0, -1).join(", ")} and ${holds[holds.length - 1]}` : holds[0];
  return ` Its ${list} can hold new buys after a closed trade.`;
}

function amounts(values: bigint[]): string {
  const words = values.map(plain);
  return words.length > 1 ? `${words.slice(0, -1).join(", ")}, then ${words[words.length - 1]}` : words[0];
}

/**
 * The cap of one start, `min(cap_quote, starting cash x max_account_pct / 100)`
 * (`execution.recurring.installment`), and the buys it allows when every due
 * buy is placed: each takes the next entry's share of the installment, or
 * what is left of the cap. A ladder starts again at its first share once the
 * position is sold (`execution.ladder.progress`), so its list holds only while
 * the position stays open. The product rounds as the engine's does; every
 * other step is exact there too. Null without a balance the arm form previews.
 */
export function planBudget(installment: bigint, weights: number[], capQuote: bigint, pct: number, balance: string | undefined) {
  const cash = exact(balance, BALANCE);
  if (cash === null || cash <= 0n) return null;
  const share = engineRounded(cash * BigInt(pct)) / 100n;
  const cap = share < capQuote ? share : capQuote;
  const shares = weights.map(weight => installment * BigInt(weight) / 10000n);
  // Whole cycles of the installment, then the shares of one more cycle, then what remains.
  const cycles = cap / installment;
  let left = cap - cycles * installment;
  let next = 0;
  while (left > 0n && left >= shares[next]) left -= shares[next++];
  const total = cycles * BigInt(weights.length) + BigInt(next) + (left > 0n ? 1n : 0n);
  const last = left > 0n ? left : shares[(next + shares.length - 1) % shares.length];
  const list: bigint[] = [];
  for (let spent = 0n; total <= 4n && spent < cap;) {
    const due = shares[list.length % shares.length];
    list.push(due < cap - spent ? due : cap - spent);
    spent += list[list.length - 1];
  }
  let buys: string;
  if (total === 1n) {
    buys = `one buy of ${plain(list[0])}`;
  } else if (shares.length > 1) {
    buys = (total <= 4n ? amounts(list) : `${total} buys, the last of ${plain(last)},`) + " while the position stays open";
  } else if (total <= 4n) {
    buys = `${total} buys at most: ${amounts(list)}`;
  } else {
    buys = `${total} buys at most, the last of ${plain(last)}`;
  }
  return { cap: plain(cap), buys, balance: balance as string };
}

export type ScheduledInputs = {
  market: string;
  entryRule: string;
  exitRule: string;
  stop: string; // `explainPack` words for the pack stop rule, "... below the entry price"
  source: string;
  pct: number;
  balance?: string;
};

/** Null for any plan Run cannot open as a scheduled plan, or one these words cannot state exactly. */
export function scheduledSummary(plan: unknown, protections: unknown, inputs: ScheduledInputs): Summary | null {
  if (!fields(plan, PLAN_KEYS)) return null;
  const schedule = plan.budget_schedule;
  if (!fields(schedule, ["every_bars", "installment_quote", "cap_quote"]) || !count(schedule.every_bars, 1_000_000)) {
    return null;
  }
  const installment = exact(schedule.installment_quote, AMOUNT);
  const capQuote = exact(schedule.cap_quote, AMOUNT);
  if (!installment || !capQuote || installment > capQuote) return null;
  const limitModel = plan.limit_model === "close_confirmed_v1";
  if (plan.limit_model !== undefined && !limitModel) return null;
  const orders = weighted(plan.entries, row => entry(row, limitModel));
  if (!orders || (limitModel && !orders.some(row => row.limit))) return null;
  const saleText = plan.take_profits === undefined ? "" : sales(plan.take_profits);
  const { trailing_stop_bps: trail, time_exit_bars: holding } = plan;
  if (saleText === null || (trail !== undefined && !count(trail, 9999)) ||
      (holding !== undefined && !count(holding, 1_000_000))) return null;
  if (!count(inputs.pct, 100)) return null;
  const rule = STOP_RULE.exec(inputs.stop);
  if (!rule) return null;

  const every = schedule.every_bars as number;
  const due = every === 1 ? "every bar" : `every ${every} bars`;
  const limit = orders.some(row => row.limit);
  const resting = orders.some(row => row.resting);
  const placed = !limit ? "" : orders.length > 1
    ? ` Due buys place, in turn: ${orders.map(row => row.words).join("; ")}.`
    : ` A due buy places ${orders[0].words}.`;
  // A position the run takes over has no buy price or first buy of its own
  // (`execution.recurring.inherits_position`): no target or holding time sells it.
  const untimed = [saleText ? "profit sales" : "", holding !== undefined ? "time exit" : ""].filter(Boolean);
  // `pack/evaluate`: a bar where an indicator the rules use has no value is warm-up, even mid-run. The tick then
  // places no buy, cancels a waiting limit and raises the stop only by its trail; its own sales go on.
  const selling = ["the stop", saleText ? "profit sales" : "", holding !== undefined ? "the time exit" : ""]
    .filter(Boolean);
  const noValue = " On a closed bar where an indicator in the rules has no value, no buy is placed, " +
    (resting ? "a waiting limit is cancelled, " : "") +
    (trail !== undefined ? "the stop rises only by its trail" : "the stop is not raised") +
    ` and the exit rule cannot sell; ${selling.length > 1 ? `${selling.slice(0, -1).join(", ")} and ` : ""}` +
    `${selling[selling.length - 1]} can still sell.`;
  const trigger = `Buy due ${due} from the first closed bar the run checks, placed only while the entry rule holds: ` +
    inputs.entryRule + placed +
    (limit ? " A limit buys only when a closed bar's price and the simulated fill price are both at or under it." : "") +
    (resting ? " While a limit waits, due bars place no other, and it can still buy after the rule stops holding." : "") +
    noValue +
    ` Sell when ${inputs.exitRule}` + (saleText ? ` ${saleText}` : "") +
    (holding !== undefined
      ? ` The position is sold ${bars(holding as number)} after its first buy, even while new buys are paused or frozen.`
      : "") +
    (untimed.length ? ` A position this strategy holds before Start gets no ${untimed.join(" or ")}.` : "");

  const capRule = `At most ${schedule.cap_quote as string} quote units per start or applied revision, ` +
    `or ${inputs.pct}% of the paper balance at start if that is less.`;
  const budget = planBudget(installment, orders.map(row => row.weight), capQuote, inputs.pct, inputs.balance);
  const each = orders.length > 1
    ? `Each buy takes the next share of ${schedule.installment_quote as string} quote units in turn: ` +
      `${orders.map(row => percent(row.weight)).join(", ")}, fees included. ` +
      "Once the position is sold, the next buy takes the first share again."
    : `Up to ${schedule.installment_quote as string} quote units a buy, fees included.`;
  const size = `${each} ${capRule}` +
    (budget ? ` With ${budget.balance}, the cap is ${budget.cap}: ${budget.buys}.` : "");

  // The tick applies the stop rule to the close of the bar that buys, then raises the one stop
  // to it at each later close where a buy fills, even on a flat bar, or the entry rule holds.
  const [, kind, distance] = rule;
  const stop = `${kind} ${distance} below the close of the bar that buys, ` +
    `raised to ${distance} below each later close where a buy fills or the entry rule holds` +
    (trail !== undefined
      ? `, or to a trail ${percent(trail as number)} under the highest price since the first buy where that is higher`
      : "");
  const loss = "All the paper cash this plan spends can be lost, up to its cap" +
    (budget ? ` of ${budget.cap} quote units` : "") + ", fees included. A new start or applied revision starts a new cap. " +
    `One stop covers every unit bought: ${stop}. It never moves down and cannot guarantee the sale price. ` +
    "A position this strategy holds before Start is sold only by the exit rule or the stop, " +
    (trail !== undefined ? "its trail counted from Start, " : "") + "and its value can be lost as well.";

  const blocks = inputs.source +
    "Too few closed bars, a pause or freeze, a loss limit, too little paper cash for the whole buy, " +
    "an amount under the exchange's minimum order or a used-up cap can skip a due buy. " +
    "A skipped or missed buy is never placed late: the same amount comes due at the next due bar, " +
    "so an amount that stays under the minimum is never bought. " +
    "A run started while this strategy holds a position buys nothing until it sells." +
    (saleText ? " After a partial profit sale, no buys follow until the position is sold." : "") +
    (trail !== undefined ? " A due buy waits while the stop is at or above the close." : "") +
    (resting ? " An exit, stop, pause, freeze or loss limit cancels a waiting limit." : "") +
    protectionText(protections);
  return { market: inputs.market, trigger, size, loss, blocks };
}
