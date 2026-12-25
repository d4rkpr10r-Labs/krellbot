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
const ACCOUNT = "A forward paper account moves only when you send it the next closed bar. " +
  "The bars you start it with never buy, nor does the bar open then unless you started in its first millisecond. " +
  "After that a bar can buy only if it is still the latest closed bar when you send it, entries were not frozen at " +
  "your last step before it opened and have not been frozen or released since, no close was requested, and every " +
  "paper loss limit stays clear. With a limit in the account's currency, the bar must also have closed within the " +
  "price age. A bar that cannot buy still sells.";
const COSTS = "Each buy and sale pays the fee rate set when the account starts. No other cost is charged.";

it("states a candle grid's levels, shares, fills, stop and blockers as the engine runs them", () => {
  expect(review(grid)).toEqual({
    market: "Kraken · SUI/USD · 1h (one bar per hour)",
    trigger: "Each level that holds nothing tries to buy on the next bar when its price is under the last closed " +
      `bar's close and the entry rule held on that bar: ${ENTRY} A buy fills at its price on a bar whose low goes ` +
      "below it. A level that holds units when a bar opens sells them at its target if that bar's high goes above " +
      "it. Touching a price is not enough. When the exit rule holds on a closed bar, every level holding units sells " +
      `at the next open: ${EXIT} If both rules hold, the exit rule wins.`,
    size: "20% of the cash the account starts with, split across the levels by weight. " +
      "Buy → target (share): 10 → 12 (50%), 8 → 10 (50%). A level's share pays for its buy and the buy fee, in whole " +
      `0.00000001 units, and stays the same after gains or losses. ${COSTS}`,
    loss: "At most 20% of the starting cash is in the grid at once, buy fees included. Each level's stop sits 30% " +
      "below its buy price, and never moves. A bar whose low reaches it sells the level at the stop, or at the open " +
      "if that is lower, the bar that buys included. If one bar reaches both a level's stop and its target, the stop " +
      "sells. Across repeated trades the account's whole cash can be lost.",
    blocks: `${ACCOUNT} Until every indicator the rules use has enough bars, nothing buys. A level buys again only after it has ` +
      "sold, low cash shrinks or skips its buy, and a share worth less than one 0.00000001 unit never buys. " +
      "Candles cannot show how much was available.",
  });
});

it("keeps every digit of fine grid prices, tiny shares and stops, and offers each of many markets", () => {
  const result = review(fineGrid);
  expect(result.market).toBe("One market you choose when you start: Kraken · BTC/USD, Coinbase · BTC/USD, " +
    "Binance · BTC/USDT, Kraken · SUI/USD · 4h (one bar per 4 hours)");
  expect(result.size).toContain("1% of the cash the account starts with");
  expect(result.size).toContain("Buy → target (share): 999999999999.000000000001 → 999999999999.000000000002 (99.99%), " +
    "0.000000000001 → 999999999999.999999999999 (0.01%).");
  expect(result.loss).toContain("Each level's stop sits 0.000001% below its buy price, and never moves.");
  // A start names its one market: the others are not offered.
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
});

it("states a depth grid's book fills, ATR stop and unsold exits", () => {
  const result = review(depthGrid);
  expect(result.market).toMatch(/^One market you choose when you start: Kraken · SUI\/USD, Kraken · BTC\/USD, Coinbase · ETH\/USD, Binance · SOL\/USDT · 1d/);
  expect(result.trigger).toContain("A buy fills at its price against recorded asks at or under it. A level that " +
    "holds units when a bar opens sells them at its target against recorded bids at or over it. Each fills only up " +
    "to the size those books show.");
  expect(result.trigger).toContain(`every level holding units sells into the next recorded bids: ${EXIT}`);
  expect(result.size).toContain("100% of the cash the account starts with");
  expect(result.size).toContain("10 → 11 (25%), 9 → 10.5 (25%), 8 → 12 (50%)");
  expect(result.loss).toContain("Each level's stop sits 0.5 × the 2-bar average true range of the last closed bar " +
    "below its buy price, and not below zero, and never moves. A bar whose low reaches it, or whose closing best bid " +
    "is at or under it, sells the level into recorded bids at no more than the stop, the bar that buys included. " +
    "Bids too thin leave units unsold until later bids.");
  expect(result.blocks).toContain("Until every indicator the rules use and the stop's average true range have enough bars, nothing buys.");
  expect(result.blocks).toMatch(/While any level still has stop or exit units to sell, no level buys\. Missing depth leaves orders unfilled\.$/);
  expect(result.blocks).not.toContain("Candles cannot show");
});

it("states a basket's shared cash, targets, band, stops and blockers as the engine runs them", () => {
  expect(review(basket)).toEqual({
    market: "Kraken · BTC/USD, Kraken · ETH/USD · 1h (one bar per hour)",
    trigger: "Signals come from BTC/USD's closed bars. At the open after a bar where the entry rule held, when any " +
      "weight, cash included, is more than 0.05 percentage points from its target, the basket sells what is over its " +
      `target, then buys what is under it, at that open. Entry rule: ${ENTRY} At the open after a bar where the exit ` +
      `rule holds, every asset sells: ${EXIT} If both rules hold, the exit rule wins. Otherwise the basket keeps what ` +
      "it holds.",
    size: "One cash balance for every market. Targets: 50% BTC, 30% ETH and 20% USD. A rebalance aims each weight at " +
      "its target share of the basket's value at that open, after the rebalance's own fees, selling first and buying " +
      `only with the cash on hand, in whole 0.00000001 units. ${COSTS}`,
    loss: "A rebalance aims for 80% of the basket's value in assets, and their share can grow between " +
      "rebalances. Each asset's stop sits 20% below the highest price paid for it since it last held none, and never " +
      "moves down. A bar whose low reaches the stop sells all of that asset there, the bar that buys included, or at " +
      "the open if it opens at or below it. Across repeated trades the account's whole cash can be lost.",
    blocks: `${ACCOUNT} Every market needs a bar at the same time. Until every indicator the rules use has enough bars of BTC/USD, ` +
      "nothing rebalances. No rebalance happens within the 0.05-point band, or on a bar whose open sold an asset at " +
      "its stop. Too little cash shrinks a buy.",
  });
  // A basket trades every market together: choosing one of them still shows them all.
  expect(review(basket, basket.markets[1]).market).toBe("Kraken · BTC/USD, Kraken · ETH/USD · 1h (one bar per hour)");
});

it("reads four markets, Kraken's legacy names, exact fractional targets and no cash target", () => {
  const result = review(wideBasket);
  expect(result.market).toBe("Kraken · BTC/USD, Kraken · ETH/USD, Kraken · SOL/USD, Kraken · DOT/USD · 1d (one bar per day)");
  expect(result.trigger).toMatch(/^Signals come from SOL\/USD's closed bars\..*more than 0\.0000001 percentage points/);
  expect(result.size).toContain("Targets: 25.5% BTC, 24.4999% ETH, 0.0001% SOL, 50% DOT and 0% USD.");
  expect(result.loss).toMatch(/^A rebalance aims for 100% of the basket's value in assets/);
  expect(result.loss).toContain("Each asset's stop sits 100% below the highest price paid for it");
});

it("follows each changed term of the saved plan", () => {
  const changed = structuredClone(grid);
  changed.risk = { max_account_pct: 7, stop: { type: "pct", pct: 2.5 } };
  changed.execution.entries[0].weight_bps = 2500;
  changed.execution.entries[1].weight_bps = 7500;
  changed.indicators.mean.len = 9;
  changed.execution.grid.model = "depth_constrained";
  const result = review(changed);
  expect(result.size).toContain("7% of the cash the account starts with");
  expect(result.size).toContain("10 → 12 (25%), 8 → 10 (75%)");
  expect(result.loss).toContain("stop sits 2.5% below its buy price");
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
    expect(screen.getByTestId("strategy-explanation-format-limits").textContent).toBe(
      "Entry and exit rules are checked only after a bar closes. Orders then follow the plan's own terms, as " +
      "Before this paper run states.");
    // Single-order wording, the scheduled venue fee and hourly checks never describe these plans.
    expect(view.container.textContent).not.toMatch(/cannot go short|signal bar's close|per entry|hourly checks|bps slippage/);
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
  expect(screen.getByTestId("strategy-explanation").textContent).not.toMatch(/cannot go short|signal bar's close|per entry/);
});
