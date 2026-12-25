/**
 * Before Start, a scheduled 1.1 plan's review states what the paper engine
 * runs (docs/trading-modes.md): the cadence, what each buy spends, the cap of
 * one start, `min(cap_quote, starting cash x max_account_pct / 100)`, what
 * can be lost and what skips a buy. The numbers pinned here are the ones the
 * engine's own ticks produce for these plans and balances
 * (tests/test_recurring_spot_orders.py works the same plans).
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import crossover from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import { explainPack } from "../strategies/explainPack";
import type { PaperArmDraftSummary, PaperClient } from "./client";
import { spotSummary } from "./RunSummary";
import { StatusPanel } from "./StatusPanel";

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

const market = { order_type: "market", time_in_force: "ioc", weight_bps: 10000 };
const planPack = <T extends object>(execution: T, risk: object = {}) => ({
  ...crossover,
  schema_version: 1.1,
  id: "scheduled-review",
  risk: { ...crossover.risk, max_account_pct: 10, ...risk },
  execution,
});
// The three plans docs/trading-modes.md shows.
const recurring = planPack({ entries: [market], budget_schedule: { every_bars: 2, installment_quote: "25", cap_quote: "60" } });
const scaled = planPack({
  entries: [{ ...market, weight_bps: 4000 }, { ...market, time_in_force: "fok", weight_bps: 6000 }],
  budget_schedule: { every_bars: 2, installment_quote: "100", cap_quote: "100" },
  take_profits: [{ gain_bps: 500, weight_bps: 3000 }, { gain_bps: 1000, weight_bps: 7000 }],
  trailing_stop_bps: 200,
});
const timed = planPack({
  entries: [{ order_type: "limit", limit_price: "10", time_in_force: "gtd", timeout_bars: 2, weight_bps: 10000 }],
  limit_model: "close_confirmed_v1",
  time_exit_bars: 6,
  budget_schedule: { every_bars: 5, installment_quote: "25", cap_quote: "100" },
});
const review = (pack: object, balance?: string) =>
  spotSummary(JSON.stringify(pack), { venue: "kraken", pair: "SUIUSD" }, balance);

it.each([
  ["1000", "With 1000, the cap is 60: 3 buys at most: 25, 25, then 10."],
  // The account cap binds: 10% of the balance is under the plan's 60.
  ["500", "With 500, the cap is 50: 2 buys at most: 25, then 25."],
  ["333.33", "With 333.33, the cap is 33.333: 2 buys at most: 25, then 8.333."],
])("states the engine's cap and each buy of a recurring plan for a balance of %s", (balance, buys) => {
  const result = review(recurring, balance);
  expect(result.market).toBe("Kraken · SUI/USD · 1h (one bar per hour)");
  expect(result.trigger).toMatch(/^Buy due every 2 bars from the first closed bar the run checks, placed only while the entry rule holds: the average of close over the last 10 bars crosses above/);
  expect(result.trigger).toMatch(/Sell when the average of close over the last 10 bars crosses below .*30 bars\.$/);
  expect(result.size).toBe("Up to 25 quote units a buy, fees included. " +
    "At most 60 quote units per start or applied revision, or 10% of the paper balance at start if that is less. " + buys);
  const cap = buys.match(/the cap is ([\d.]+)/)![1];
  expect(result.loss).toBe(`All the paper cash this plan spends can be lost, up to its cap of ${cap} quote units, fees included. ` +
    "A new start or applied revision starts a new cap. One stop covers every unit bought: a percentage stop 5% below " +
    "the close of the bar that buys. It never moves down and cannot guarantee the sale price.");
  expect(result.blocks).toMatch(/too little paper cash for the whole buy, an amount under the exchange's minimum order or a used-up cap can skip a due buy\./);
  // The last 10 of the cap, under a market's minimum, is refused each time it comes due, never bought late.
  expect(result.blocks).toContain("the same amount comes due at the next due bar, so an amount that stays under the minimum is never bought.");
  expect(Object.values(result).join(" ")).not.toMatch(/unknown|per entry|whole paper balance/i);
});

it("reviews a scheduled plan in the start form and follows the typed balance", async () => {
  const draft = { revision_id: "rev-plan", strategy_id: "scheduled-review", state: "validated", runnable: true,
    label: "Scheduled review", pair: "SUIUSD", timeframe: "1h", markets: [crossover.markets[0]] } as PaperArmDraftSummary;
  const client = {
    getStatus: vi.fn().mockResolvedValue({ schema_version: "1", armed: false }),
    listOwnedDrafts: vi.fn().mockResolvedValue([draft]),
    readRunSummary: vi.fn().mockResolvedValue({ revision_id: "rev-plan", state: "validated", bytes: JSON.stringify(recurring) }),
    arm: vi.fn(), pauseEntries: vi.fn(), resumeEntries: vi.fn(), disarm: vi.fn(),
  } as unknown as PaperClient;
  render(<StatusPanel client={client} />);
  const summary = await screen.findByTestId("paper-run-summary");
  await waitFor(() => expect(summary.textContent).toContain("With 1000, the cap is 60: 3 buys at most: 25, 25, then 10."));
  fireEvent.change(screen.getByTestId("paper-arm-balance"), { target: { value: "333.33" } });
  expect(summary.textContent).toContain("With 333.33, the cap is 33.333: 2 buys at most: 25, then 8.333.");
  fireEvent.change(screen.getByTestId("paper-arm-balance"), { target: { value: "abc" } });
  expect(summary.textContent).toContain("or 10% of the paper balance at start if that is less.");
  expect(summary.textContent).not.toMatch(/With abc|the cap is/);
  expect(client.readRunSummary).toHaveBeenCalledWith("rev-plan");
  expect(client.arm).not.toHaveBeenCalled();
});

it("states a scaled plan's shares, profit sales and trail as the ladder runs them", () => {
  const result = review(scaled, "1000");
  expect(result.size).toBe("Each buy takes the next share of 100 quote units in turn: 40%, 60%, fees included. " +
    "Once the position is sold, the next buy takes the first share again. " +
    "At most 100 quote units per start or applied revision, or 10% of the paper balance at start if that is less. " +
    "With 1000, the cap is 100: 40, then 60 while the position stays open.");
  expect(result.trigger).toContain("Sells 30% at 5% and 70% at 10% above the average buy price.");
  expect(result.loss).toContain("One stop covers every unit bought: the higher of a percentage stop 5% below the close of " +
    "the bar that buys and a trail 2% under the highest price since the first buy. It never moves down");
  expect(result.blocks).toContain("After a partial profit sale, no buys follow until the position is sold.");
  expect(result.blocks).toContain("A due buy waits while the stop is at or above the close.");
  // A cap that is no whole number of cycles ends on what remains of it.
  const longer = planPack({ ...scaled.execution, budget_schedule: { every_bars: 1, installment_quote: "100", cap_quote: "250.5" } });
  expect(review(longer, "10000").size).toContain("With 10000, the cap is 250.5: 6 buys, the last of 10.5, while the position stays open.");
  // A sold position restarts the shares, so a ladder never promises a count it can exceed.
  expect(review(longer, "10000").size).not.toContain("at most, the last");
});

it("states a limit's fill window and rule apart from the time exit counted from the first buy", () => {
  const result = review(timed, "1000");
  expect(result.trigger).toContain("Buy due every 5 bars from the first closed bar the run checks");
  expect(result.trigger).toContain("Each due buy places a limit at 10 that can fill on that bar or the next 2 bars. " +
    "A limit buys only when a closed bar's price and the simulated fill price are both at or under it. " +
    "A waiting limit can still buy after the rule stops holding.");
  expect(result.trigger).toMatch(/The position is sold 6 bars after its first buy, even while new buys are paused or frozen\.$/);
  expect(result.size).toContain("With 1000, the cap is 100: 4 buys at most: 25, 25, 25, then 25.");
  expect(result.blocks).toContain("An exit, stop, pause, freeze or loss limit cancels a waiting limit.");
  const immediate = planPack({ ...timed.execution,
    entries: [{ order_type: "limit", limit_price: "10", time_in_force: "ioc", weight_bps: 10000 }] });
  expect(review(immediate).trigger).toContain("Each due buy places a limit at 10 tried on that bar only.");
  expect(review(immediate).trigger).not.toContain("waiting limit");
  expect(review(immediate).blocks).not.toContain("waiting limit");
});

it("states only the cap rule when no balance is typed", () => {
  const result = review(recurring);
  expect(result.size).toBe("Up to 25 quote units a buy, fees included. " +
    "At most 60 quote units per start or applied revision, or 10% of the paper balance at start if that is less.");
  expect(result.loss).toMatch(/^All the paper cash this plan spends can be lost, up to its cap, fees included\./);
  const many = planPack({ entries: [market], budget_schedule: { every_bars: 1, installment_quote: "0.7", cap_quote: "60" } });
  expect(review(many, "1000").size).toContain("With 1000, the cap is 60: 86 buys at most, the last of 0.5.");
});

it("keeps every digit of large amounts and rounds the cap only where the engine does", () => {
  const budget_schedule = { every_bars: 1, installment_quote: "999999999999.999999999998", cap_quote: "999999999999.999999999999" };
  const huge = planPack({ entries: [market], budget_schedule }, { max_account_pct: 100 });
  expect(review(huge, "1000000000000").size)
    .toContain("With 1000000000000, the cap is 999999999999.999999999999: 2 buys at most: 999999999999.999999999998, then 0.000000000001.");
  // Balance x 1% has 30 significant digits: the engine's 28-digit context rounds it half to even.
  const wide = planPack({ entries: [market], budget_schedule: { every_bars: 1, installment_quote: "999999999999", cap_quote: "999999999999" } },
    { max_account_pct: 1 });
  expect(review(wide, "123456789012.123456789012345678").size)
    .toContain("the cap is 1234567890.121234567890123457: one buy of 1234567890.121234567890123457.");
  // A balance the start form's preview refuses gets no number.
  const refused = review(recurring, "1.1234567890123456789");
  expect(refused.size).not.toContain("the cap is");
  expect(refused.size).toContain("or 10% of the paper balance at start if that is less.");
});

it("names the plan's protections and flags settings it cannot read", () => {
  const guarded = planPack(recurring.execution, {
    protections: { version: 1, cooldown: { lock_bars: 2 }, stoploss_guard: { lock_bars: 4, trades: 3, stops: 2 } },
  });
  expect(review(guarded).blocks).toContain("Its cooldown (2 bars) and stop-loss guard (4 bars) can hold new buys after a closed trade.");
  expect(review(planPack(recurring.execution, { protections: { cooldown_bars: 2 } })).blocks)
    .toContain("Its protection settings could not be read: check them before starting.");
  expect(review(recurring).blocks).not.toMatch(/cooldown|protection/);
});

const { entries, budget_schedule } = recurring.execution;
it.each([
  null, {}, { ...recurring.execution, unknown: true }, { ...recurring.execution, grid: {} },
  { entries, budget_schedule: { ...budget_schedule, every_bars: 0 } },
  { entries, budget_schedule: { ...budget_schedule, cap_quote: "24.999999999999" } },
  { entries, budget_schedule: { ...budget_schedule, installment_quote: "1e1" } },
  { entries, budget_schedule: { ...budget_schedule, cap_quote: "60\n" } },
  { entries, budget_schedule: { ...budget_schedule, extra: 1 } },
  { entries: [null], budget_schedule },
  { entries: [{ ...market, weight_bps: 9999 }], budget_schedule },
  { entries: [{ ...market, time_in_force: "gtc" }], budget_schedule },
  { ...scaled.execution, take_profits: [{ weight_bps: 10000, gain_bps: 0 }] },
  { ...scaled.execution, take_profits: [{ weight_bps: 5000, gain_bps: 500 }, { weight_bps: 5000, gain_bps: 500 }] },
  { ...scaled.execution, trailing_stop_bps: "2" },
  { ...timed.execution, limit_model: "unknown" },
  { ...timed.execution, limit_model: undefined },
  { ...timed.execution, entries: [{ ...timed.execution.entries[0], timeout_bars: undefined }] },
  { ...timed.execution, time_exit_bars: -1 },
  { ...recurring.execution, limit_model: "close_confirmed_v1" },
])("shows nothing it cannot read exactly for schedule %j", execution => {
  const result = spotSummary(JSON.stringify({ ...recurring, execution }), undefined, "1000");
  expect(result.size).toBe("Unknown");
  expect(result.trigger).toBe("Unknown");
  expect(result.blocks).toMatch(/could not be verified/);
});

it("keeps the market check and calls a plan's percent a cap on all its buys", () => {
  expect(spotSummary(JSON.stringify(recurring), { venue: "coinbase", pair: "BTC-USD" }).blocks).toContain("does not name");
  expect(explainPack(JSON.stringify(recurring), "saved").allocation.text)
    .toBe("at most 10% of the paper balance at start, across all of this plan's buys");
  expect(explainPack(JSON.stringify(crossover), "saved").allocation.text).toContain("per entry");
});
