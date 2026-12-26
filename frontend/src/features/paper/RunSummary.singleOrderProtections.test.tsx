/**
 * Before Start, a single-order strategy's review names the entry protections
 * its saved revision declares, in the sentence a scheduled plan's review uses.
 * The paper tick holds only new buys under them, after a closed trade of this
 * strategy on this market (`domain.protections`, docs/pack-format.md).
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import starter from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import { SavedRunSummary, spotSummary } from "./RunSummary";

afterEach(cleanup);

const market = { venue: "kraken", pair: "SUIUSD" };
const protect = (protections: unknown, pack: object = starter) =>
  JSON.stringify({ ...pack, risk: { ...starter.risk, protections } });
const plain = spotSummary(JSON.stringify(starter), market);
const unreadable = " Its protection settings could not be read: check them before starting.";

it("names each protection of the saved single-order revision and its bars, and drops them for one without any", () => {
  const all = {
    version: 1,
    cooldown: { lock_bars: 1 },
    stoploss_guard: { lock_bars: 2, trades: 3, stops: 1 },
    drawdown_lock: { lock_bars: 3, trades: 5, max_drawdown_bps: 1000 },
    low_profit_lock: { lock_bars: 4, trades: 1, min_profit_bps: -10 },
  };
  const review = (id: string, protections: unknown) => <SavedRunSummary revisionId={id} market={market}
    validated={{ revision_id: id, state: "validated", bytes: protect(protections) }} />;
  const blocks = () => screen.getByText("What can block a trade").nextElementSibling?.textContent;
  const view = render(review("guarded", all));
  expect(blocks()).toBe(plain.blocks + " Its cooldown (1 bar), stop-loss guard (2 bars), drawdown lock (3 bars) " +
    "and low-profit lock (4 bars) can hold new buys after a closed trade.");
  view.rerender(review("plain", undefined));
  expect(blocks()).toBe(plain.blocks);
});

it("words a single-order strategy's protections as a scheduled plan's review does, and changes no other row", () => {
  const protections = { version: 1, cooldown: { lock_bars: 2 }, stoploss_guard: { lock_bars: 4, trades: 3, stops: 2 } };
  const sentence = " Its cooldown (2 bars) and stop-loss guard (4 bars) can hold new buys after a closed trade.";
  const scheduled = { ...starter, schema_version: 1.1, execution: {
    entries: [{ order_type: "market", time_in_force: "ioc", weight_bps: 10000 }],
    budget_schedule: { every_bars: 2, installment_quote: "25", cap_quote: "60" },
  } };
  expect(spotSummary(protect(protections, scheduled), market).blocks.endsWith(sentence)).toBe(true);
  const single = spotSummary(protect(protections), market);
  expect(single.blocks).toBe(plain.blocks + sentence);
  expect({ ...single, blocks: plain.blocks }).toEqual(plain);
  expect(spotSummary(protect({ version: 1, cooldown: { lock_bars: 1000 } }), market).blocks)
    .toBe(plain.blocks + " Its cooldown (1000 bars) can hold new buys after a closed trade.");
});

it.each([
  // A row that is an array lists the arguments: `[[]]` passes an empty array.
  null, "on", [[]], {}, { version: 1 }, { version: 2, cooldown: { lock_bars: 2 } }, { cooldown: { lock_bars: 2 } },
  { version: 1, cooldown: { lock_bars: 2 }, unknown_lock: { lock_bars: 2 } }, { version: 1, cooldown: null },
  { version: 1, cooldown: { lock_bars: 0 } }, { version: 1, cooldown: { lock_bars: 1001 } },
  { version: 1, cooldown: { lock_bars: 1.5 } }, { version: 1, drawdown_lock: { lock_bars: "3", trades: 5, max_drawdown_bps: 1000 } },
])("says a single-order strategy's protection settings could not be read, never leaving them out: %j", protections => {
  expect(spotSummary(protect(protections), market).blocks).toBe(plain.blocks + unreadable);
});
