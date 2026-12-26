/**
 * A forward grid or basket plan's review, beside the plan in Strategies,
 * states what the engine runs before an account starts: what it trades, how
 * it enters, sizes and gets out, the costs counted and what it can lose.
 * forwardPlanExamples.json lists every sentence these reviews show, once, as
 * claims. tests/test_forward_plan_review_matches_the_engine.py proves each
 * claim with the engine; here each example's rows must be exactly its claims.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import margins from "../strategies/marginReplayExamples.json";
import { StrategyExplanation } from "../strategies/StrategyExplanation";
import examples from "./forwardPlanExamples.json";
import { basketPair } from "./forwardSummary";
import { spotSummary } from "./RunSummary";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const { grid, zeroStopGrid, fineGrid, depthGrid, basket, wideBasket } = examples.plans;
const review = (pack: object, market?: { venue: string; pair: string }) => spotSummary(JSON.stringify(pack), market);
const claim = (id: string) => examples.claims.find(row => row.id === id)!.text;
const PLAN_TERMS = "Entry and exit rules are checked only after a bar closes. Orders then follow the plan's own terms, " +
  "as Before this paper run states.";

it("shows exactly each example's proven claims, in order, and every claim somewhere", () => {
  const names = Object.keys(examples.plans);
  expect(new Set(examples.claims.map(row => row.id)).size).toBe(examples.claims.length);
  for (const row of examples.claims) {
    expect([row.id, row.in.length > 0, row.in.every(name => names.includes(name))]).toEqual([row.id, true, true]);
    // One whole sentence each: the engine test ties it to the engine by its id.
    expect([row.id, /^[A-Z].*\.$/.test(row.text), /\. [A-Z]/.test(row.text)]).toEqual([row.id, true, false]);
  }
  for (const [name, pack] of Object.entries(examples.plans)) {
    const result = review(pack);
    for (const key of ["trigger", "size", "loss", "blocks"] as const) {
      const claims = examples.claims.filter(row => row.row === key && row.in.includes(name)).map(row => row.text);
      expect([name, key, result[key]]).toEqual([name, key, claims.join(" ")]);
    }
  }
  expect(review(grid).market).toBe("Kraken · SUI/USD · 1h (one bar per hour)");
  expect(review(zeroStopGrid).market).toBe("Kraken · SUI/USD · 1h (one bar per hour)");
  expect(review(fineGrid).market).toBe("One market you choose when you start: Kraken · BTC/USD, Coinbase · BTC/USD, " +
    "Binance · BTC/USDT, Kraken · SUI/USD · 4h (one bar per 4 hours)");
  expect(review(depthGrid).market).toBe("One market you choose when you start: Kraken · SUI/USD, Kraken · BTC/USD, " +
    "Coinbase · ETH/USD, Binance · SOL/USDT · 1d (one bar per day)");
  expect(review(basket).market).toBe("Kraken · BTC/USD, Kraken · ETH/USD · 1h (one bar per hour)");
  expect(review(wideBasket).market).toBe("Kraken · BTC/USD, Kraken · ETH/USD, Kraken · SOL/USD, Kraken · DOT/USD · 1d " +
    "(one bar per day)");
});

it("says the bar after one without an indicator value buys nothing, never that bar itself", () => {
  for (const pack of [grid, fineGrid, depthGrid, basket, wideBasket]) {
    const text = Object.values(review(pack)).join(" ");
    expect(text).toContain(": on the next bar nothing ");
    expect(text).not.toMatch(/warm-up|no value[^:]*(buy|rebalance) nothing/i);
  }
  expect(review(depthGrid).trigger).toContain("the exit rule cannot start a sale");
});

it("says a depth grid's self-close sells only into recorded bids and may leave units held", () => {
  expect(review(depthGrid).blocks).toContain(claim("account.depth_closes"));
  expect(review(depthGrid).blocks).not.toContain(claim("account.closes"));
  for (const pack of [grid, fineGrid, basket, wideBasket]) expect(review(pack).blocks).toContain(claim("account.closes"));
});

it("keeps every digit of fine grid prices and names the one market a start chooses", () => {
  expect(review(fineGrid, { venue: "binance", pair: "BTCUSDT" }).market).toBe("Binance · BTC/USDT · 4h (one bar per 4 hours)");
  expect(review(fineGrid, { venue: "binance", pair: "ETHUSDT" }).blocks).toContain("does not name");
  // 24 digits stay apart: the second level is one millionth of a millionth above the first's target.
  const close = structuredClone(fineGrid);
  close.execution.entries[1].limit_price = "999999999999.000000000002";
  close.execution.grid.sell_limits[1] = "999999999999.000000000003";
  expect(review(close).size).toContain("999999999999.000000000002 → 999999999999.000000000003 (0.01%)");
  const same = structuredClone(fineGrid);
  same.execution.entries[1].limit_price = "999999999999.0000000000010";
  expect(review(same).size).toBe("Unknown");
  // A basket trades every market together: choosing one of them still shows them all.
  expect(review(basket, basket.markets[1]).market).toBe("Kraken · BTC/USD, Kraken · ETH/USD · 1h (one bar per hour)");
});

it("says a zero stop never sells, for an ATR stop that would go below zero too", () => {
  expect(review(zeroStopGrid).loss).not.toMatch(/whose low reaches|stop sells/);
  expect(review(wideBasket).loss).not.toMatch(/whose low reaches|below the highest/);
  expect(review(depthGrid).loss).toContain("one that would be below zero sits at zero and never sells");
  const depthZero = edit(depthGrid, p => { p.risk.stop = { type: "pct", pct: 100 } as never; });
  expect(review(depthZero).loss).toBe(`${claim("grid.zero_stop")} ${claim("whole_cash")}`);
});

it("follows each changed term of the saved plan", () => {
  const changed = structuredClone(grid);
  changed.risk = { max_account_pct: 7, stop: { type: "pct", pct: 2.5 } };
  changed.execution.entries[0].weight_bps = 2500;
  changed.execution.entries[1].weight_bps = 7500;
  changed.indicators.mean.len = 9;
  changed.execution.grid.model = "depth_constrained";
  const result = review(changed);
  expect(result.size).toContain("The grid's cash is 7% of the starting cash.");
  expect(result.size).toContain("10 → 12 (25%), 8 → 10 (75%)");
  expect(result.loss).toContain("stop is set once, when it buys, 2.5% below its buy price.");
  expect(result.trigger).toContain("the average of close over the last 9 bars is less than 1.");
  expect(result.trigger).toContain("recorded asks");
  const band = structuredClone(basket);
  band.mode.threshold_pct = 12.5;
  band.mode.targets = [{ symbol: "ETH", weight_pct: 10 }, { symbol: "BTC", weight_pct: 15 }, { symbol: "USD", weight_pct: 75 }];
  band.risk.stop.pct = 1;
  band.execution.basket.signal_pair = "ETHUSD";
  const moved = review(band);
  expect(moved.trigger).toMatch(/^Signals come from ETH\/USD's closed bars\..*more than 12\.5 percentage points/);
  expect(moved.size).toContain("Targets: 10% ETH, 15% BTC and 75% USD.");
  expect(moved.loss).toMatch(/^A rebalance aims for 25% of the basket's value in assets; .*stop sits 1% below/);
});

const unknown = (pack: object) => {
  const result = review(pack);
  expect([result.trigger, result.size, result.loss]).toEqual(["Unknown", "Unknown", "Unknown"]);
  expect(result.blocks).toMatch(/could not be verified/);
};
const edit = <T extends object>(pack: T, change: (copy: T) => void) => {
  const copy = structuredClone(pack);
  change(copy);
  return copy;
};

it.each([
  ["a market entry in a grid", edit(grid, p => { p.execution.entries[1] = { order_type: "market", time_in_force: "ioc", weight_bps: 5000 } as never; })],
  ["a buy written twice", edit(grid, p => { p.execution.entries[1].limit_price = "10.0"; })],
  ["a target at its buy", edit(grid, p => { p.execution.grid.sell_limits[1] = "8"; })],
  ["one target short", edit(grid, p => { p.execution.grid.sell_limits.pop(); })],
  ["weights short of 100%", edit(grid, p => { p.execution.entries[1].weight_bps = 4999; })],
  ["an unknown fill model", edit(grid, p => { p.execution.grid.model = "next_open"; })],
  ["levels that disagree with the mode", edit(depthGrid, p => { p.mode.levels = 2; })],
  ["protections the grid never applies", edit(grid, p => { (p.risk as Record<string, unknown>).protections = { version: 1 }; })],
  ["an unread stop", edit(grid, p => { (p.risk as Record<string, unknown>).stop = { type: "chandelier", pct: 5 }; })],
  ["a price past 12 decimals", edit(grid, p => { p.execution.entries[0].limit_price = "10.0000000000001"; })],
  ["a schedule beside the grid", edit(grid, p => { (p.execution as Record<string, unknown>).budget_schedule = { every_bars: 1, installment_quote: "1", cap_quote: "1" }; })],
  ["an unknown indicator", edit(grid, p => { p.exit = ["slow", "<", 1] as never; })],
  ["a target with no market", edit(basket, p => { p.mode.targets[1].symbol = "SOL"; })],
  ["a market with no target", edit(basket, p => { p.mode.targets = [{ symbol: "BTC", weight_pct: 80 }, { symbol: "USD", weight_pct: 20 }]; })],
  ["asset targets over the account cap", edit(basket, p => { p.risk.max_account_pct = 79; })],
  ["targets short of 100%", edit(basket, p => { p.mode.targets[2].weight_pct = 19.99; })],
  ["a pair that reads two ways", edit(basket, p => { p.markets[1].pair = "SHIBUSD"; p.mode.targets[1].symbol = "SHIB"; })],
  ["two quote currencies", edit(basket, p => { p.markets[1].pair = "ETHUSDT"; })],
  ["two venues", edit(basket, p => { p.markets[1].venue = "coinbase"; })],
  ["a signal outside the basket", edit(basket, p => { p.execution.basket.signal_pair = "SOLUSD"; })],
  ["an older basket model name", edit(basket, p => { p.execution.basket.model = "next_open"; })],
  ["an ATR stop on a basket", edit(basket, p => { (p.risk as Record<string, unknown>).stop = { type: "atr", len: 14, mult: 2 }; })],
  ["a zero band", edit(basket, p => { p.mode.threshold_pct = 0; })],
  ["a margin plan main cannot start as an account", margins.borrow.plan],
] as const)("says it cannot explain %s", (_name, pack) => unknown(pack as object));

it("reads each basket pair as the engine does, or not at all", () => {
  for (const [venue, pair, expected] of examples.pairs) {
    expect([venue, pair, basketPair(venue as string, pair as string)]).toEqual([venue, pair, expected]);
  }
});

it("shows the review and its terms beside the plan in Strategies without asking the engine", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  for (const pack of [grid, depthGrid, basket]) {
    const bytes = JSON.stringify(pack);
    const summary = spotSummary(bytes);
    const view = render(<StrategyExplanation bytes={bytes} revisionId={"a".repeat(64)} />);
    const rows = screen.getByTestId("paper-run-summary");
    expect(Array.from(rows.querySelectorAll("dd"), row => row.textContent)).toEqual(Object.values(summary));
    // The review's size and loss rows show once: the single-order rows are gone.
    expect(view.container.textContent!.split(summary.size)).toHaveLength(2);
    expect(view.container.textContent!.split(summary.loss)).toHaveLength(2);
    expect(screen.queryByTestId("strategy-explanation-allocation")).toBeNull();
    expect(screen.queryByTestId("strategy-explanation-stop")).toBeNull();
    expect(screen.queryByTestId("strategy-explanation-stop-semantics")).toBeNull();
    expect(screen.getByTestId("strategy-explanation-format-limits").textContent).toBe(PLAN_TERMS);
    // The review states the fee, so the panel does not say costs go unstated.
    expect(screen.getByTestId("strategy-explanation-performance").textContent).toBe("Research results and " +
      "performance are not provided by this revision and are not stated here.");
    // Single-order wording, the scheduled venue fee and hourly checks never describe these plans.
    expect(view.container.textContent).not.toMatch(/take partial exits|signal bar's close|per entry|hourly checks|bps slippage/);
    expect(screen.queryByTestId("spot-contract")).toBeNull();
    view.unmount();
  }
  expect(fetch).not.toHaveBeenCalled();
});

it("keeps a malformed grid's single-order wording out of Strategies too", () => {
  const broken = edit(grid, p => { p.execution.grid.sell_limits[0] = "9"; });
  render(<StrategyExplanation bytes={JSON.stringify(broken)} revisionId={null} />);
  expect(screen.queryByTestId("strategy-explanation-allocation")).toBeNull();
  expect(screen.queryByTestId("strategy-explanation-stop")).toBeNull();
  const rows = Array.from(screen.getByTestId("paper-run-summary").querySelectorAll("dd"), row => row.textContent);
  expect(rows).toEqual(Object.values(spotSummary(JSON.stringify(broken))));
  expect([rows[2], rows[3]]).toEqual(["Unknown", "Unknown"]);
  expect(screen.getByTestId("strategy-explanation").textContent).not.toMatch(/take partial exits|signal bar's close|per entry/);
  expect(screen.getByTestId("strategy-explanation-format-limits").textContent).toBe(PLAN_TERMS);
  // A plan the review cannot read claims no cost either.
  expect(screen.getByTestId("strategy-explanation-performance").textContent).toMatch(/^Costs, research results/);
});
