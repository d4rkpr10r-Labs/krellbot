/** Read instructions only. The engine still validates the revision and its market. */
type Fields = Record<string, unknown>;
const fields = (value: unknown, keys: string[]): value is Fields =>
  !!value && typeof value === "object" && !Array.isArray(value) &&
  Object.keys(value).every(key => keys.includes(key));

const count = (n: unknown, max = 1_000_000): n is number =>
  typeof n === "number" && Number.isSafeInteger(n) && n > 0 && n <= max;
const percent = (bps: number) => bps / 100 + "%";
const bars = (value: number) => value + (value === 1 ? " bar" : " bars");

// Keep all twelve decimal places when the two budgets differ by a fraction of a cent.
function units(raw: unknown) {
  if (typeof raw !== "string" || !/^(0|[1-9]\d{0,11})(\.\d{1,12})?$/.test(raw)) return 0n;
  const [whole, fraction = ""] = raw.split(".");
  return BigInt(whole + fraction.padEnd(12, "0"));
}

function weighted<T>(rows: unknown, read: (row: Fields) => T | null) {
  if (!Array.isArray(rows) || rows.length < 1 || rows.length > 50) return null;
  const result: T[] = [];
  let total = 0;
  for (const row of rows) {
    if (!row || typeof row !== "object" || !count(row.weight_bps, 10000)) return null;
    const part = read(row);
    if (!part) return null;
    total += row.weight_bps;
    result.push(part);
  }
  return total === 10000 ? result : null;
}

function entry(row: Fields) {
  if (!count(row.weight_bps, 10000)) return null;
  const share = percent(row.weight_bps);
  const immediate = row.time_in_force === "ioc" || row.time_in_force === "fok";
  const base = ["order_type", "weight_bps", "time_in_force"];
  if (row.order_type === "market" && immediate && fields(row, base)) return share + " at market";
  if (row.order_type !== "limit" || !units(row.limit_price)) return null;
  const timed = row.time_in_force === "gtd";
  if (!fields(row, [...base, "limit_price", ...(timed ? ["timeout_bars"] : [])])) return null;
  const duration = immediate ? "this check only" : row.time_in_force === "gtc" ? "until filled or cancelled" :
    timed && count(row.timeout_bars) ? "expires after " + bars(row.timeout_bars) : null;
  return duration && share + " at a limit of " + row.limit_price + " (" + duration + ")";
}

function sales(rows: unknown) {
  if (rows === undefined) return "";
  let last = 0;
  const targets = weighted(rows, row => {
    if (!fields(row, ["gain_bps", "weight_bps"]) || !count(row.gain_bps) ||
        row.gain_bps <= last || !count(row.weight_bps, 10000)) return null;
    last = row.gain_bps;
    return percent(row.weight_bps) + " at +" + percent(row.gain_bps);
  });
  return targets && " Profit sales target " + targets.join(", then ") + " above the average buy price.";
}

function protectionText(config: unknown) {
  if (config === undefined) return "";
  const names = [
    ["cooldown", "cooldown"], ["stoploss_guard", "stop-loss guard"],
    ["drawdown_lock", "drawdown lock"], ["low_profit_lock", "low-profit lock"],
  ] as const;
  const unknown = " Protection settings are unknown. Check the cooldown and locks before starting.";
  if (!fields(config, ["version", ...names.map(([key]) => key)]) || config.version !== 1) return unknown;
  const holds: string[] = [];
  for (const [key, name] of names) {
    if (!(key in config)) continue;
    const hold = config[key];
    if (!hold || typeof hold !== "object" || !("lock_bars" in hold) || !count(hold.lock_bars, 1000)) return unknown;
    holds.push(name + " of " + bars(hold.lock_bars));
  }
  return holds.length ? " New buys can also pause for a " + holds.join(" or ") + "." : "";
}

export function scheduledSummary(plan: unknown, market: string, entryRule: string, exitRule: string,
    allocation: string, stop: string, source: string, protections: unknown) {
  if (!fields(plan, ["entries", "budget_schedule", "take_profits", "trailing_stop_bps", "limit_model",
    "time_exit_bars"])) return null;
  const budget = plan.budget_schedule;
  if (!fields(budget, ["every_bars", "installment_quote", "cap_quote"]) || !count(budget.every_bars) ||
      !units(budget.installment_quote) || units(budget.installment_quote) > units(budget.cap_quote)) return null;
  const orders = weighted(plan.entries, entry);
  const salesText = sales(plan.take_profits);
  if (!orders || salesText === null || !Array.isArray(plan.entries)) return null;
  const resting = plan.entries.some(row => row.time_in_force === "gtd" || row.time_in_force === "gtc");
  const hasLimit = plan.entries.some(row => row.order_type === "limit");
  if (plan.limit_model !== (hasLimit ? "close_confirmed_v1" : undefined)) return null;
  const { time_exit_bars: age, trailing_stop_bps: trail } = plan;
  if (age !== undefined && !count(age) || trail !== undefined && !count(trail, 9999)) return null;
  const cadence = budget.every_bars === 1 ? "every bar" : "every " + bars(budget.every_bars);
  const split = orders.join(", then ") + ".";
  const sizing = hasLimit ? "See the order sequence above." :
    orders.length > 1 ? "Split across successive buys, " + split : "One market buy per cycle.";
  return {
    market,
    scheduled: true,
    trigger: "Check " + cadence + " for a buy when " + entryRule + (hasLimit ? " The order sequence is " + split : "") +
      (resting ? " A resting limit can fill on later closes between scheduled checks, even if the buy signal fades." : "") +
      " Sell when " + exitRule + salesText + (age ? " Seek an exit " + bars(age) + " after the first fill." : ""),
    size: "Up to " + budget.installment_quote + " quote units per cycle, including fees. " + sizing +
      " Total budget " + budget.cap_quote + " quote units, " + allocation + "." +
      " Starting flat gives you a fresh budget. If you keep an open position, earlier purchases count against the lower of the old and new caps.",
    loss: "You can lose all the money spent on new buys, including fees. " +
      "That can reach the whole paper balance only if both caps allow it. " + stop +
      " cannot guarantee the sale price." +
      (trail ? " The trailing stop starts " + percent(trail) +
        " below the entry close and can tighten with each higher bar high. It cannot loosen." : ""),
    blocks: source + "A freeze, a pause, missing bars, insufficient cash, a loss limit, the venue minimum or the spending cap can block a buy. " +
      "Missed buys are not backfilled." + protectionText(protections) +
      (hasLimit ? " The modeled price must be at or below the limit." : ""),
  };
}
