import { exact, PLACES } from "./EventWaitGuide";

/** What a run card knows about its run. Every field is read as untrusted until checked here. */
type RunEvidence = {
  run_id: string; provider: string; pack_revision?: string; minimum_edge: string;
  last_decision: unknown; account: { orders: readonly unknown[] };
};
type Fact = Record<string, unknown>;

const ONE = 10n ** BigInt(PLACES);

function record(value: unknown): Fact | null {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Fact : null;
}

function stamp(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

/** Exact units at `places` decimal places, as plain decimal text without trailing zeros. */
function plain(units: bigint, places = PLACES): string {
  const digits = units.toString().padStart(places + 1, "0");
  const fraction = digits.slice(-places).replace(/0+$/, "");
  return digits.slice(0, -places) + (fraction ? "." + fraction : "");
}

/**
 * The receipt's own amounts, added exactly: what was bought, its cost and fees, and the most it can lose.
 * Null when the receipt is not this run's buy or its amounts and times do not agree with each other.
 */
function readFill(run: RunEvidence, order: Fact) {
  const provenance = record(order.provenance);
  const side = order.intent === "buy_yes" ? "YES" : order.intent === "buy_no" ? "NO" : null;
  const [requested, filled, unfilled, fee] = [order.requested, order.filled, order.unfilled, order.fee].map(exact);
  const fills = Array.isArray(order.fills) ? order.fills.map(record) : [];
  const cash = order.cash_change;
  const loss = typeof cash === "string" && cash.startsWith("-") ? exact(cash.slice(1)) : null;
  if (!provenance || typeof run.run_id !== "string" || provenance.pack_id !== run.run_id || typeof order.coid !== "string" ||
      typeof provenance.intent_id !== "string" || !side || (order.status !== "filled" && order.status !== "partial") || requested === null || filled === null ||
      unfilled === null || fee === null || loss === null || filled <= 0n || filled + unfilled !== requested ||
      (order.status === "filled") !== (unfilled === 0n) || fills.length === 0 ||
      !stamp(order.created_ms) || !stamp(order.book_observed_ms) || order.created_ms >= order.book_observed_ms) return null;
  let [size, cost, fees] = [0n, 0n, 0n];
  for (const fill of fills) {
    const [price, quantity, charge] = [fill?.price, fill?.quantity, fill?.fee].map(exact);
    if (price === null || quantity === null || charge === null || price <= 0n || price >= ONE || quantity <= 0n) return null;
    size += quantity;
    cost += quantity * price;
    fees += charge;
  }
  // The cash the buy took is its cost plus its fees, the most it can lose if its side pays nothing.
  if (size !== filled || fees !== fee || loss * ONE !== cost + fee * ONE) return null;
  // The decision's time is this computer's and the book's is the venue's, so the gap is not elapsed time.
  return { provenance, side, requested, filled, cost, fee, loss, gap: order.book_observed_ms - order.created_ms };
}

/**
 * The run's minimum edge, when its saved strategy made this order, and the estimate of the check that filled it
 * while that check is still the run's last decision. Null when the saved strategy or decision contradicts the fill.
 */
function readReason(run: RunEvidence, order: Fact, provenance: Fact) {
  const revision = run.pack_revision;
  const minimum = exact(run.minimum_edge);
  if (typeof revision !== "string" || !/^[0-9a-f]{64}$/.test(revision) || provenance.pack_revision !== revision ||
      minimum === null || minimum >= ONE) return null;
  const decision = record(run.last_decision);
  const sameRequest = decision !== null && decision.request_id === provenance.intent_id;
  const sameOrder = decision !== null && record(decision.order)?.coid === order.coid;
  if (sameRequest !== sameOrder) return null;
  if (!decision || !sameRequest) return { minimum, edge: null };
  const forecast = record(decision.forecast);
  const recorded = forecast?.minimum_edge === undefined ? minimum : exact(forecast.minimum_edge);
  const edge = decision.edge_per_contract === undefined ? null : exact(decision.edge_per_contract);
  if (decision.pack_revision !== revision || (decision.intent !== undefined && decision.intent !== order.intent) ||
      recorded !== minimum || (decision.edge_per_contract !== undefined &&
        (edge === null || edge > ONE || edge < minimum))) return null;
  // The engine records the estimate at 8 places, so a buy above a zero minimum can show an estimate of 0.
  return { minimum, edge: edge === 0n ? null : edge };
}

/** The run's first fill, explained from its own receipt. Later quotes never enter it. */
export function FillExplanation({ run }: { run: RunEvidence }) {
  const orders = Array.isArray(run.account.orders) ? run.account.orders : [];
  const order = orders.map(record).find(entry => entry !== null && (entry.status === "filled" || entry.status === "partial"
    || (exact(entry.filled) ?? 0n) > 0n));
  if (!order) return null;
  const unit = run.provider === "kalshi" ? "USD" : run.provider === "polymarket" ? "pUSD" : null;
  const fill = unit ? readFill(run, order) : null;
  if (!fill) return <p>First fill · unknown. The paper receipt is incomplete or inconsistent.</p>;
  const reason = readReason(run, order, fill.provenance);
  const size = plain(fill.filled) + (fill.filled === fill.requested ? "" : " of " + plain(fill.requested));
  const seconds = fill.gap / 1000;
  return <>
    <p>{`First fill · ${size} ${fill.side} contracts for ${plain(fill.cost, 2 * PLACES)} ${unit} plus ${plain(fill.fee)} `
      + `${unit} in fees, from a book the venue stamped ${seconds} ${seconds === 1 ? "second" : "seconds"} later than the `
      + "decision."}</p>
    <p>{reason
      ? `Why it bought · its estimated edge after fees had to be ${reason.minimum === 0n ? "above" : "at least"} `
        + `${plain(reason.minimum)} per contract.`
        + (reason.edge === null ? "" : ` This decision estimated ${plain(reason.edge)}.`)
      : "Why it bought · unknown. The saved strategy or decision does not match this fill."}</p>
    <p>{`Maximum loss · ${plain(fill.loss)} ${unit}, the cost plus fees, if ${fill.side} pays nothing.`}</p>
  </>;
}
