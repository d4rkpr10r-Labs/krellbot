type Side = "yes" | "no";
type Both<T> = { kalshi:T; polymarket:T };
type Leg = {
  side:Side; filled:string; fee:string|null; debit:string|null; status:string; currency?:string;
  next_order_minimum?:string;
};
export type Simulation = {
  review_sha256:string; result_sha256:string; basis:string; matched:string; requested?:string;
  legs: Both<Leg>; unmatched: Both<string>;
};

// Quantities are fixed-point strings with up to twelve fractional digits.
function units(text:unknown) {
  if (typeof text !== "string" || !/^\d{1,24}(?:\.\d{1,12})?$/.test(text)) throw new Error();
  const [whole, fraction=""] = text.split(".");
  return BigInt(whole + fraction.padEnd(12,"0"));
}

export function consistent(report:Simulation, form:FormData, digest:string, minimumFor:(venue:keyof Both<Leg>)=>unknown) {
  const requested = units(form.get("quantity"));
  const matched = units(report.matched);
  const { kalshi, polymarket } = report.legs;
  if (!requested || requested > units("1000000") || report.review_sha256 !== digest ||
    (report.requested !== undefined && requested !== units(report.requested)) ||
    typeof report.result_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(report.result_sha256) ||
    kalshi.side !== form.get("direction") || (kalshi.side !== "yes" && kalshi.side !== "no") ||
    polymarket.side !== (kalshi.side === "yes" ? "no" : "yes")) return false;
  const k = units(kalshi.filled);
  const p = units(polymarket.filled);
  const quoteOnly = kalshi.status === "quote_only" || polymarket.status === "quote_only";
  if (matched !== (k < p ? k : p) || report.basis !== (quoteOnly ? "quote_only" : matched ? "recorded_depth" : "unmatched")) return false;
  for (const venue of ["kalshi","polymarket"] as const) {
    const leg = report.legs[venue];
    const filled = units(leg.filled);
    if (filled > requested || units(report.unmatched[venue]) !== filled - matched) return false;
    if (leg.next_order_minimum !== undefined) {
      const minimum = units(leg.next_order_minimum);
      if (leg.status !== "partial" || minimum !== units(minimumFor(venue)) ||
        minimum > requested || minimum <= requested - filled) return false;
    }
    if (filled) {
      if (leg.status !== (filled === requested ? "filled" : "partial") ||
        leg.currency !== (venue === "kalshi" ? "USD" : "pUSD") ||
        ![leg.fee,leg.debit].every(v => typeof v === "string" && /^\d+(?:\.\d+)?$/.test(v))) return false;
    } else if (leg.fee !== null || leg.debit !== null || typeof leg.status !== "string" ||
      !/^[a-z_]+$/.test(leg.status) || ["filled","partial"].includes(leg.status)) return false;
  }
  return true;
}
