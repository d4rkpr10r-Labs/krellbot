import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import starter from "../../../../src/krellbot/packs/examples/starter-dual-ma-crossover.json";
import { SavedRunSummary, spotSummary } from "./RunSummary";

afterEach(cleanup);

function bytes(protections: unknown) {
  return JSON.stringify({ ...starter, risk: { ...starter.risk, protections } });
}

const guards = {
  version: 1,
  cooldown: { lock_bars: 1 },
  stoploss_guard: { lock_bars: 2, trades: 3, stops: 1 },
  drawdown_lock: { lock_bars: 3, trades: 5, max_drawdown_bps: 1000 },
  low_profit_lock: { lock_bars: 4, trades: 1, min_profit_bps: -10 },
};

it("names each configured entry lock in the saved single-order review, and clears them on revision change", () => {
  const review = (id: string, settings: unknown) => <SavedRunSummary revisionId={id} market={starter.markets[0]}
    validated={{ revision_id: id, state: "validated", bytes: bytes(settings) }} />;
  const view = render(review("guarded", guards));
  const blocks = screen.getByText("What can block a trade").nextElementSibling?.textContent;
  expect(blocks).toContain("Too few closed bars");
  expect(blocks).toContain("cooldown of 1 bar");
  expect(blocks).toMatch(/stop-loss guard of 2 bars.*1 stop.*3 trades/);
  expect(blocks).toMatch(/drawdown lock of 3 bars.*10%.*5 trades/);
  expect(blocks).toMatch(/low-profit lock of 4 bars.*-0.1%.*1 trade/);
  expect(blocks).toMatch(/closing bar.*following/i);
  expect(blocks).not.toMatch(/currently|active|locked until/i);

  view.rerender(review("plain", undefined));
  expect(screen.getByText("What can block a trade").nextElementSibling?.textContent)
    .toBe(spotSummary(JSON.stringify(starter)).blocks);
});

it("describes only the configured protection and keeps other rows of the review unchanged", () => {
  const base = spotSummary(JSON.stringify(starter));
  const summary = spotSummary(bytes({ version: 1, cooldown: { lock_bars: 1000 } }));
  expect(summary.blocks).toContain("cooldown of 1000 bars");
  expect(summary.blocks).not.toMatch(/drawdown|low-profit|stop-loss guard/);
  expect({ ...summary, blocks: base.blocks }).toEqual(base);
});

it.each([null, { version: 1 }, { ...guards, version: 2 }, { ...guards, extra: true },
  { ...guards, cooldown: { lock_bars: 1001 } },
  { ...guards, stoploss_guard: { lock_bars: 3, trades: 2, stops: 3 } },
  { ...guards, drawdown_lock: { lock_bars: 2, trades: 3 } },
  { ...guards, low_profit_lock: { lock_bars: 2, trades: 1, min_profit_bps: -10001 } },
])("keeps malformed or unsupported entry protection data unknown %j", setting => {
  const blocks = spotSummary(bytes(setting)).blocks;
  expect(blocks).toMatch(/protection settings are unknown/i);
  expect(blocks).not.toMatch(/of [0-9]+ bars?/);
});
