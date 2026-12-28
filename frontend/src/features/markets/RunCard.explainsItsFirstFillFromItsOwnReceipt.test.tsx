/**
 * A prediction run card explains the run's first fill from its own paper
 * receipt: the side, the size, the cost and fees, how much later than the
 * decision the venue stamped the book that filled it, the run's minimum edge and the maximum loss including fees. Amounts are
 * added exactly. Missing or contradictory evidence reads as unknown, never as
 * a number. The runs below are shaped as the workstation answers today
 * (`GET /api/v1/prediction-paper/runs` after a fixture fill on each venue).
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionRunsPanel } from "./PaperMarkets";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const RECORDED = {
  kalshi: { run_id: "weather-kalshi", market_id: "KXTEST-26DEC-T42", probability_yes: "0.9", intent: "buy_yes",
    revision: "7bfc534ba2b7b06fa250b685b7bfd255fe0ba372a00c0b1e6f9e5d863effb3b9", price: "0.5", fee: "0.0875",
    cash_change: "-2.5875", created_ms: 1796256007000, book_observed_ms: 1796256008000, decision_book_ms: 1796256007000,
    edge: "0.38250000", leg: "yes", cost_basis: "2.5", cash: "7.4125" },
  polymarket: { run_id: "weather-polymarket", market_id: "123", probability_yes: "0.1", intent: "buy_no",
    revision: "91b3966fb8b779d1505aa62aef9dc33896e9bb7cb82e988c986f1f588cbbf5c6", price: "0.4", fee: "0.06",
    cash_change: "-2.06", created_ms: 1796256005000, book_observed_ms: 1796256007000, decision_book_ms: 1796256004000,
    edge: "0.48800000", leg: "no", cost_basis: "2", cash: "7.94" },
};

/** A run as the workstation reports it right after the check that filled it. */
function filledRun(provider: keyof typeof RECORDED) {
  const r = RECORDED[provider];
  const provenance = { decision_id: "first", intent_id: "first", owner: "strategy:" + r.run_id, pack_id: r.run_id,
    pack_revision: r.revision, provider_order_id: null as string | null };
  const order: Record<string, unknown> = {
    coid: "prediction-paper-" + provider, status: "filled", intent: r.intent, requested: "5", filled: "5", unfilled: "0",
    fills: [{ price: r.price, quantity: "5", fee: r.fee, native_price: r.price }], limit_price: r.price, fee: r.fee,
    cash_change: r.cash_change, reservation: "0", created_ms: r.created_ms, book_observed_ms: r.book_observed_ms,
    market_observed_ms: 1796256001000, fee_model: provider === "kalshi" ? "kalshi-fees-2026-12-13" : "polymarket-usdc-taker-v1",
    owner: provenance.owner, provenance,
  };
  const forecast = { minimum_edge: "0.01", probability_yes: r.probability_yes, source: "deterministic fixture forecast",
    input_version: "manual-v1", as_of_ms: 1796255999000, expires_at_ms: 1796256600000 };
  return {
    run_id: r.run_id, provider, market_id: r.market_id, state: "armed", capital: "10", quantity: "5",
    probability_yes: r.probability_yes, minimum_edge: "0.01", source: forecast.source, as_of_ms: forecast.as_of_ms,
    expires_at_ms: forecast.expires_at_ms, last_check_ms: r.book_observed_ms, pack_revision: r.revision,
    last_decision: { status: "filled", reason: "forecast_exceeds_estimated_cost", intent: r.intent, quantity: "5.00",
      limit_price: r.price, edge_per_contract: r.edge as unknown, decision_book_ms: r.decision_book_ms, forecast,
      pack_revision: r.revision as unknown, request_id: "first", order } as Record<string, unknown>,
    account: { cash: r.cash, available: r.cash, reserved: "0", fees: r.fee, realized_pnl: "0", orders: [order],
      positions: [{ leg: r.leg, quantity: "5", cost_basis: r.cost_basis, fees: r.fee, realized_pnl: "0", status: "open",
        payout: "0", settled_quantity: "0" }] },
  };
}

type Run = ReturnType<typeof filledRun>;
type Receipt = Record<string, unknown> & { provenance: Record<string, unknown>; fills: Record<string, unknown>[] };
const receipt = (run: Run) => run.account.orders[0] as Receipt;

async function card(run: Run) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.endsWith("/runs") ? { runs: [run] } : {})));
  render(<PredictionRunsPanel initiallyOpen />);
  return within(await screen.findByRole("article", { name: run.run_id }));
}

const text = (scope: Awaited<ReturnType<typeof card>>, start: RegExp) => scope.getByText(start).textContent;

it("explains a Kalshi YES fill from its own receipt and decision", async () => {
  const shown = await card(filledRun("kalshi"));
  expect(text(shown, /^First fill/)).toBe("First fill · 5 YES contracts for 2.5 USD plus 0.0875 USD in fees, "
    + "from a book the venue stamped 1 second later than the decision.");
  expect(text(shown, /^Why it bought/)).toBe("Why it bought · its estimated edge after fees had to be at least "
    + "0.01 per contract. This decision estimated 0.3825.");
  expect(text(shown, /^Maximum loss/)).toBe("Maximum loss · 2.5875 USD, the cost plus fees, if YES pays nothing.");
});

it("explains a Polymarket NO fill in pUSD", async () => {
  const shown = await card(filledRun("polymarket"));
  expect(text(shown, /^First fill/)).toBe("First fill · 5 NO contracts for 2 pUSD plus 0.06 pUSD in fees, "
    + "from a book the venue stamped 2 seconds later than the decision.");
  expect(text(shown, /^Why it bought/)).toContain("This decision estimated 0.488.");
  expect(text(shown, /^Maximum loss/)).toBe("Maximum loss · 2.06 pUSD, the cost plus fees, if NO pays nothing.");
});

it.each(["holding", "settled"])("still explains the first fill once the last decision is %s", async status => {
  const run = filledRun("kalshi");
  run.last_decision = { status, reason: "observe_position", request_id: "second", pack_revision: run.pack_revision,
    forecast: run.last_decision.forecast };
  if (status === "settled") Object.assign(run.account.positions[0], { status: "settled", quantity: "0", cost_basis: "0",
    payout: "5", settled_quantity: "5", realized_pnl: "2.5" });
  const shown = await card(run);
  expect(text(shown, /^First fill/)).toContain("5 YES contracts for 2.5 USD plus 0.0875 USD in fees");
  expect(text(shown, /^Why it bought/)).toBe("Why it bought · its estimated edge after fees had to be at least "
    + "0.01 per contract.");
  expect(text(shown, /^Maximum loss/)).toContain("2.5875 USD");
});

it("leaves out the estimate a recovered check never recorded", async () => {
  const run = filledRun("kalshi");
  // An interrupted check is recovered with its order and request, but no estimate or forecast.
  run.last_decision = { request_id: "first", status: "filled", reason: "interrupted_tick",
    pack_revision: run.pack_revision, order: receipt(run) };
  const shown = await card(run);
  expect(text(shown, /^Why it bought/)).toBe("Why it bought · its estimated edge after fees had to be at least "
    + "0.01 per contract.");
});

it("says a zero minimum edge still needed a positive estimate", async () => {
  const run = filledRun("kalshi");
  run.minimum_edge = "0";
  run.last_decision.forecast = { ...run.last_decision.forecast as object, minimum_edge: "0" };
  const shown = await card(run);
  expect(text(shown, /^Why it bought/)).toBe("Why it bought · its estimated edge after fees had to be above 0 per "
    + "contract. This decision estimated 0.3825.");
});

it("keeps the reason when a zero minimum met an estimate that rounds to 0 at 8 places", async () => {
  // A real Polymarket case: minimum 0, YES 0.618345, NO ask 0.37. The exact edge is about 3.1e-9 per contract,
  // which the engine records at 8 places as 0.00000000.
  const run = filledRun("polymarket");
  run.minimum_edge = "0";
  run.probability_yes = "0.618345";
  Object.assign(receipt(run), { requested: "1000.02", filled: "1000.02", fee: "11.65523", cash_change: "-381.66263",
    limit_price: "0.37", fills: [{ price: "0.37", quantity: "1000.02", fee: "11.65523", native_price: "0.37" }] });
  run.last_decision = { ...run.last_decision, quantity: "1000.02", limit_price: "0.37", edge_per_contract: "0.00000000",
    forecast: { ...run.last_decision.forecast as object, minimum_edge: "0", probability_yes: "0.618345" } };
  const shown = await card(run);
  expect(text(shown, /^First fill/)).toBe("First fill · 1000.02 NO contracts for 370.0074 pUSD plus 11.65523 pUSD in "
    + "fees, from a book the venue stamped 2 seconds later than the decision.");
  expect(text(shown, /^Why it bought/)).toBe("Why it bought · its estimated edge after fees had to be above 0 per "
    + "contract.");
  expect(text(shown, /^Maximum loss/)).toBe("Maximum loss · 381.66263 pUSD, the cost plus fees, if NO pays nothing.");
});

it("adds a partial fill over two prices exactly and explains the first order that filled", async () => {
  const run = filledRun("kalshi");
  const order = receipt(run);
  Object.assign(order, { status: "partial", requested: "5", filled: "2", unfilled: "3", fee: "0.03", cash_change: "-0.33",
    fills: [{ price: "0.1", quantity: "1", fee: "0.01" }, { price: "0.2", quantity: "1", fee: "0.02" }] });
  const cancelled = { ...order, coid: "prediction-paper-earlier", status: "cancelled", filled: "0", unfilled: "5",
    fills: [], fee: "0", cash_change: "0", provenance: { ...order.provenance, intent_id: "earlier" } };
  run.account.orders = [cancelled, order];
  run.last_decision = { ...run.last_decision, status: "partial", order };
  const shown = await card(run);
  expect(text(shown, /^First fill/)).toBe("First fill · 2 of 5 YES contracts for 0.3 USD plus 0.03 USD in fees, "
    + "from a book the venue stamped 1 second later than the decision.");
  expect(text(shown, /^Maximum loss/)).toBe("Maximum loss · 0.33 USD, the cost plus fees, if YES pays nothing.");
});

it("says nothing about a fill when no order filled", async () => {
  const run = filledRun("kalshi");
  Object.assign(receipt(run), { status: "cancelled", filled: "0", unfilled: "5", fills: [], fee: "0", cash_change: "0" });
  run.last_decision = { status: "cancelled", reason: "forecast_exceeds_estimated_cost", request_id: "first" };
  const shown = await card(run);
  expect(shown.getByText(/^Last decision · cancelled/)).toBeDefined();
  expect(shown.queryByText(/First fill|Why it bought|Maximum loss/)).toBeNull();
});

const RECEIPT_FAULTS: Record<string, (order: Receipt) => void> = {
  "a cash change without the fee": order => { order.cash_change = "-2.5"; },
  "fees that do not add up": order => { order.fee = "0.5"; order.cash_change = "-3"; },
  "fills that do not add up to the filled size": order => { order.fills[0].quantity = "4"; },
  "a book no later than the decision": order => { order.book_observed_ms = order.created_ms; },
  "a side the run never buys": order => { order.intent = "sell_yes"; },
  "an amount sent as a number": order => { order.fills[0].fee = 0.0875; },
  "another run's receipt": order => { order.provenance.pack_id = "another-run"; },
  "a receipt without its times": order => { delete order.created_ms; },
  "a receipt without the check that placed it": order => { delete order.provenance.intent_id; },
  "an amount with an exponent": order => { order.fee = "8.75E-2"; },
  "a filled size the fills do not match": order => { Object.assign(order, { status: "partial", filled: "4", unfilled: "1" }); },
  "sizes that do not add up to the size asked for": order => { order.requested = "6"; },
  "a partial status with nothing unfilled": order => { order.status = "partial"; },
  "a fill at a price of one": order => {
    Object.assign(order, { cash_change: "-2.3875", fills: [{ price: "1", quantity: "2", fee: "0.0875" },
      { price: "0.1", quantity: "3", fee: "0" }] });
  },
  "a fill at a price of zero": order => {
    order.fills = [{ price: "0", quantity: "1", fee: "0" }, { price: "0.625", quantity: "4", fee: "0.0875" }];
  },
  "a fill of no contracts": order => { order.fills.push({ price: "0.3", quantity: "0", fee: "0" }); },
};

it.each(Object.keys(RECEIPT_FAULTS))("leaves the fill unknown for %s", async fault => {
  const run = filledRun("kalshi");
  RECEIPT_FAULTS[fault](receipt(run));
  const shown = await card(run);
  expect(text(shown, /^First fill/)).toBe("First fill · unknown. The paper receipt is incomplete or inconsistent.");
  expect(shown.queryByText(/Why it bought|Maximum loss/)).toBeNull();
  expect(shown.queryByText(/2\.5875 USD|0\.3825/)).toBeNull();
});

const REASON_FAULTS: Record<string, (run: Run) => void> = {
  "another pack revision made the order, as in an older run": run => {
    receipt(run).provenance.pack_revision = "b".repeat(64);
  },
  "the run has no saved pack revision": run => { run.pack_revision = undefined as unknown as string; },
  "the decision's estimate is below the minimum edge": run => { run.last_decision.edge_per_contract = "0.005"; },
  "the decision's estimate is not a plain decimal": run => { run.last_decision.edge_per_contract = "1e999"; },
  "the decision names another minimum edge": run => {
    run.last_decision.forecast = { ...run.last_decision.forecast as object, minimum_edge: "0.5" };
  },
  "the decision's estimate is 0 against a positive minimum": run => { run.last_decision.edge_per_contract = "0.00000000"; },
  "the decision is this check's but its order is another": run => {
    run.last_decision.order = { ...receipt(run), coid: "another-order" };
  },
  "the decision carries this order but another check's request": run => { run.last_decision.request_id = "second"; },
  "the decision names another pack revision": run => { run.last_decision.pack_revision = "c".repeat(64); },
  "the decision names another side": run => { run.last_decision.intent = "buy_no"; },
};

it.each(Object.keys(REASON_FAULTS))("leaves why it bought unknown when %s", async fault => {
  const run = filledRun("kalshi");
  REASON_FAULTS[fault](run);
  const shown = await card(run);
  expect(text(shown, /^Why it bought/)).toBe("Why it bought · unknown. The saved strategy or decision does not "
    + "match this fill.");
  expect(shown.queryByText(/0\.3825/)).toBeNull();
  expect(text(shown, /^Maximum loss/)).toBe("Maximum loss · 2.5875 USD, the cost plus fees, if YES pays nothing.");
});
