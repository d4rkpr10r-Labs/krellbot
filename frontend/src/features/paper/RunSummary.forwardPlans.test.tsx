/**
 * A forward grid or basket plan's review, beside the plan in Strategies,
 * states what the engine runs before an account starts: what it trades, how
 * it enters, sizes and gets out, the costs counted and what it can lose.
 * tests/test_forward_plan_review_matches_the_engine.py runs the engine on
 * these same plans (forwardPlanExamples.json) for every claim pinned here.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import margins from "../strategies/marginReplayExamples.json";
import { StrategyExplanation } from "../strategies/StrategyExplanation";
import examples from "./forwardPlanExamples.json";
import { basketPair } from "./forwardSummary";
import { spotSummary } from "./RunSummary";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const { grid, fineGrid, depthGrid, basket, wideBasket } = examples.plans;
const review = (pack: object, market?: { venue: string; pair: string }) => spotSummary(JSON.stringify(pack), market);
const ENTRY = "the close price is greater than 1.";
const EXIT = "the average of close over the last 2 bars is less than 1.";
const PLAN_TERMS = "Entry and exit rules are checked only after a bar closes, and only on bars where every indicator " +
  "they use has a value. Orders then follow the plan's own terms, as Before this paper run states. The plan cannot go short.";

// tests/test_forward_plan_review_matches_the_engine.py proves the sentences of these rows against the engine.
it("states each example plan's five rows as the engine test reads them", () => {
  for (const [name, pack] of Object.entries(examples.plans)) {
    expect([name, review(pack)]).toEqual([name, examples.reviews[name as keyof typeof examples.reviews]]);
    expect(Object.values(review(pack)).join(" ")).not.toMatch(/unknown|per entry|signal bar/i);
  }
  expect(Object.keys(examples.reviews)).toEqual(Object.keys(examples.plans));
  expect(review(grid).trigger).toContain(`the entry rule held on that bar: ${ENTRY}`);
  expect(review(grid).trigger).toContain(`every level holding units sells at the next open: ${EXIT}`);
  expect(review(basket).trigger).toContain(`Entry rule: ${ENTRY}`);
  expect(review(basket).trigger).toContain(`every asset sells: ${EXIT}`);
});

it("says a bar where an indicator has no value cannot buy or sell by the exit rule, for both kinds", () => {
  for (const pack of [grid, fineGrid, depthGrid]) {
    expect(review(pack).trigger).toContain("A closed bar counts only when every indicator in the rules has a value on " +
      "it. After any other bar nothing buys and the exit rule cannot sell, but stops and targets still sell.");
  }
  for (const pack of [basket, wideBasket]) {
    expect(review(pack).trigger).toContain("A closed bar counts only when every indicator in the rules has a value on " +
      "it. After any other bar nothing rebalances and the exit rule cannot sell, but stops still sell.");
  }
  for (const pack of Object.values(examples.plans)) {
    expect(review(pack).trigger).toMatch(/cannot go short\.$/);
    expect(review(pack).blocks).toContain("Near its engine limits on bars, book rows or fills, the account closes " +
      "itself: that bar buys nothing and from the next bar it sells everything.");
  }
});

it("keeps every digit of fine grid prices and names the one market a start chooses", () => {
  expect(review(fineGrid).market).toBe("One market you choose when you start: Kraken · BTC/USD, Coinbase · BTC/USD, " +
    "Binance · BTC/USDT, Kraken · SUI/USD · 4h (one bar per 4 hours)");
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

it("words a depth grid's ATR stop and blockers apart from a candle grid's", () => {
  expect(review(depthGrid).loss).toContain("Each level's stop is set once, when it buys: its buy price minus 0.5 × the " +
    "2-bar average true range of the last closed bar, never below zero.");
  expect(review(depthGrid).blocks).toContain("A level buys only once the stop's average true range has a value.");
  expect(review(depthGrid).blocks).not.toContain("Candles cannot show");
  expect(review(grid).blocks).not.toMatch(/average true range|recorded/);
  expect(review(grid).loss).toContain("Each level's stop is set once, when it buys: 30% below its buy price.");
});

it("follows each changed term of the saved plan", () => {
  const changed = structuredClone(grid);
  changed.risk = { max_account_pct: 7, stop: { type: "pct", pct: 2.5 } };
  changed.execution.entries[0].weight_bps = 2500;
  changed.execution.entries[1].weight_bps = 7500;
  changed.indicators.mean.len = 9;
  changed.execution.grid.model = "depth_constrained";
  const result = review(changed);
  expect(result.size).toContain("The grid's cash is 7% of the cash the account starts with");
  expect(result.size).toContain("10 → 12 (25%), 8 → 10 (75%)");
  expect(result.loss).toContain("stop is set once, when it buys: 2.5% below its buy price.");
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
  expect(moved.loss).toMatch(/^A rebalance aims for 25% of the basket's value in assets, .*stop sits 1% below/);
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
    expect(screen.getByTestId("strategy-explanation-allocation").textContent).toBe(summary.size);
    expect(screen.getByTestId("strategy-explanation-stop").textContent).toBe(summary.loss);
    expect(screen.queryByTestId("strategy-explanation-stop-semantics")).toBeNull();
    expect(screen.getByTestId("strategy-explanation-format-limits").textContent).toBe(PLAN_TERMS);
    // The review states the fee, so the panel does not say costs go unstated.
    expect(screen.getByTestId("strategy-explanation-performance").textContent).toBe("Research results and " +
      "performance are not provided by this revision and are not stated here. Its only cost is the fee rate set when " +
      "an account starts.");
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
  expect(screen.getByTestId("strategy-explanation-allocation").textContent).toBe("Unknown");
  expect(screen.getByTestId("strategy-explanation-stop").textContent).toBe("Unknown");
  expect(screen.getByTestId("strategy-explanation").textContent).not.toMatch(/take partial exits|signal bar's close|per entry/);
  expect(screen.getByTestId("strategy-explanation-format-limits").textContent).toBe(PLAN_TERMS);
  // A plan the review cannot read claims no cost either.
  expect(screen.getByTestId("strategy-explanation-performance").textContent).toMatch(/^Costs, research results/);
});
