import { formatMarket, humanPair, type MarketName } from "../../components/format/marketName";

// A review never grants permission to start. The server still validates the exact saved revision and tape.
const fields = (v: any, names: string[]) => v && typeof v === "object" && !Array.isArray(v) &&
  Object.keys(v).length === names.length && names.every(name => Object.hasOwn(v, name));
const whole = (n: number, max: number) => Number.isInteger(n) && n > 0 && n <= max;
const percent = (n: number) => Number.isFinite(n) && n > 0 && n <= 100;
const exposure = "The whole paper balance can be lost across trades. ";
const manual = "Submit each closed bar yourself. Warm-up bars, stale closes, a freeze or a risk limit can block entries. ";

// Fixed-point prices may carry 24 significant digits. Keep each of the 12 decimal places.
function units(text: string) {
  if (typeof text !== "string" || !/^(0|[1-9]\d{0,11})(\.\d{1,12})?$/.test(text)) return 0n;
  const [integer, fraction=""] = text.split(".");
  return BigInt(integer + fraction.padEnd(12,"0"));
}

function gridReview(pack: any, market: string, entry: string, exit: string) {
  const { grid, entries } = pack.execution;
  const { stop, max_account_pct: cap } = pack.risk;
  if (!fields(grid, ["model","sell_limits"]) || !["grid_cross","depth_constrained"].includes(grid.model) ||
    !Array.isArray(grid.sell_limits) || entries.length < 2 || entries.length > 50 ||
    grid.sell_limits.length !== entries.length ||
    ("mode" in pack && (!fields(pack.mode, ["kind","levels"]) || pack.mode.kind !== "grid" ||
      pack.mode.levels !== entries.length))) return null;
  const levels: string[] = [];
  const orders = new Set<bigint>();
  let total = 0;
  for (const [i,row] of entries.entries()) {
    const sell = grid.sell_limits[i];
    if (!fields(row, ["order_type","time_in_force","weight_bps","limit_price"]) ||
      row.order_type !== "limit" || row.time_in_force !== "gtc" || !whole(row.weight_bps,10000)) return null;
    const buy = units(row.limit_price);
    if (!buy || units(sell) <= buy || orders.has(buy)) return null;
    orders.add(buy);
    total += row.weight_bps;
    levels.push(row.limit_price + " → " + sell + " (" + row.weight_bps / 100 + "%)");
  }
  if (total !== 10000) return null;
  const protection = stop.type === "pct" ? stop.pct + "% below each filled level’s average entry"
    : stop.type === "atr" && fields(stop,["type","len","mult"]) && whole(stop.len,600) && stop.len>=2 &&
      percent(stop.mult) && stop.mult<=20 ? stop.mult + " × the " + stop.len + "-bar average true range below each entry" : null;
  if (!protection) return null;
  const depth = grid.model === "depth_constrained";
  return {
    market: pack.markets.length > 1 && market.includes(", ") ? "Choose one market · " + market : market,
    trigger: "Consider empty levels below the last close when " + entry + " Exit when " + exit + " " +
      (depth ? "Match recorded asks for buys and bids for sales, up to available size."
        : "Buy on a low below the limit. Sell held levels on a high above the target. Touching alone does not fill."),
    size: "Split " + cap + "% of starting cash across levels, including fees. Buy → sell · " + levels.join(", ") + ".",
    loss: exposure + "Stops start " + protection + ". Gaps or missing liquidity can enlarge losses.",
    blocks: manual + "A pending exit or low cash can block buys. " +
      (depth ? "Missing depth can leave orders unfilled." : "Candles cannot confirm available size."),
  };
}

function basketReview(pack: any, market: string, entry: string, exit: string) {
  const { basket } = pack.execution;
  const { mode, markets, risk } = pack;
  if (!fields(basket,["signal_pair","model"]) || basket.model !== "next_open" ||
    !fields(mode,["kind","targets","threshold_pct"]) || mode.kind !== "rebalance" ||
    !percent(mode.threshold_pct) || !Array.isArray(mode.targets) || mode.targets.length>8) return null;
  const assets = new Set<string>();
  let currency: string|undefined;
  let signal: string|undefined;
  for (const m of markets) {
    const pair = humanPair(m);
    // A compact stablecoin suffix can admit two splits (for example SHI/BUSD and SHIB/USD).
    if (m.venue !== markets[0].venue || !pair || /^[A-Z0-9]{3,}(PYUSD|RLUSD|FDUSD|TUSD|BUSD)$/.test(m.pair)) return null;
    const [asset,quote] = pair.split("/");
    if (!quote || assets.has(asset) || asset===quote || (currency && currency!==quote)) return null;
    currency = quote;
    assets.add(asset);
    if (m.pair===basket.signal_pair) signal = pair;
  }
  if (!signal) return null;
  let invested = 0n, cash = 0n;
  const labels: string[] = [];
  for (const target of mode.targets) {
    if (!fields(target,["symbol","weight_pct"]) || !percent(target.weight_pct)) return null;
    const weight = units(String(target.weight_pct));
    if (!weight) return null;
    if (target.symbol === currency && cash===0n) cash = weight;
    else if (assets.delete(target.symbol)) invested += weight;
    else return null;
    labels.push(target.weight_pct + "% " + target.symbol);
  }
  if (assets.size || invested + cash !== units("100") || invested > units(String(risk.max_account_pct))) return null;
  return {
    market,
    trigger: "Use " + signal + " as the signal. Rebalance at the next open if drift exceeds " +
      mode.threshold_pct + " percentage points and " + entry + " Exit the basket when " + exit,
    size: "Shared wallet targets · " + labels.join(", ") + ". Sell excess first. Buys use remaining cash after fees.",
    loss: exposure + "Each asset’s stop starts " + risk.stop.pct +
      "% below its purchase price and can rise with later buys. Gaps can increase losses.",
    blocks: manual + "All pairs need aligned candles. No rebalance inside the drift band.",
  };
}

export function forwardSummary(pack: any, marketLabel: string, entry: string, exit: string) {
  if (pack?.schema_version!==1.1 || !marketLabel || !entry || !exit || /unknown indicator/i.test(entry+exit) ||
    !Array.isArray(pack.markets) || !whole(pack.markets.length,4) ||
    !pack.markets.every((m:MarketName)=>fields(m,["venue","pair"]) && typeof m.venue==="string" && typeof m.pair==="string") ||
    !fields(pack.risk,["max_account_pct","stop"]) || !whole(pack.risk.max_account_pct,100)) return null;
  const { execution, risk, markets } = pack;
  const pct = fields(risk.stop,["type","pct"]) && risk.stop.type==="pct" && percent(risk.stop.pct);
  if (!Array.isArray(execution?.entries) || !risk.stop || (risk.stop.type==="pct" && !pct)) return null;
  if (fields(execution,["entries","grid"])) return gridReview(pack, marketLabel, entry, exit);
  const [order] = execution.entries;
  if (!pct || execution.entries.length!==1 || !fields(order,["order_type","time_in_force","weight_bps"]) ||
    order.order_type!=="market" || order.time_in_force!=="ioc" || order.weight_bps!==10000) return null;
  if (fields(execution,["entries","basket"])) {
    // An individual selection never shrinks the shared wallet to one asset.
    const label = markets.map(formatMarket).join(", ") + " · " + pack.timeframe;
    return basketReview(pack, label, entry, exit);
  }
  const margin = execution.margin;
  if (!fields(execution,["entries","margin"]) || markets.length!==1 || "mode" in pack ||
    !fields(margin,["side","product","collateral","leverage"]) || margin.collateral!=="isolated" ||
    !whole(margin.leverage,100) || !["long","short"].includes(margin.side) ||
    !["linear_perpetual","spot_margin_short"].includes(margin.product)) return null;
  const borrowed = margin.product==="spot_margin_short";
  const short = margin.side==="short";
  if (borrowed && !short) return null;
  return {
    market: marketLabel,
    trigger: "Open a " + (borrowed ? "borrowed short" : margin.side + " perpetual") +
      " at the next open when " + entry + " Close at the next open when " + exit,
    size: "Use up to " + risk.max_account_pct + "% of available cash for isolated collateral and entry fees at " +
      margin.leverage + "× leverage. Round down to whole lots.",
    loss: exposure + "Stop uses the mark price " + risk.stop.pct + "% " + (short ? "above" : "below") +
      " entry. Liquidation can come first. Any shortfall beyond collateral is recorded separately.",
    blocks: manual + "Check contract terms, aligned marks and " + (borrowed ? "borrow rates" : "funding rates") +
      ". Liquidation prevents another entry.",
  };
}
