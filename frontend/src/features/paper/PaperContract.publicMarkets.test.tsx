/**
 * The start contract for a registry v2 public paper market states the fee
 * the coverage gives: a whole bps rate, or its basis when the rate has no
 * whole number of basis points (HollaEx's hosted tier one).
 */
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { SpotContract } from "./PaperContract";
import expanded from "./expandedCoverage.json";
import { EXTRA_VENUES } from "./marketAvailability";

afterEach(cleanup);

it.each(EXTRA_VENUES)("states %s's paper fee without inventing a rate", (venue) => {
  const row = expanded[venue];
  for (const [pair, intervals] of Object.entries(row.instruments)) {
    for (const timeframe of intervals) {
      const view = render(<SpotContract venue={venue} pair={pair} timeframe={timeframe} />);
      const text = view.container.textContent ?? "";
      expect(text).toContain(row.source);
      expect(text).toContain(pair);
      expect(text).toContain(`${row.slippage_bps} bps slippage`);
      if (row.fee_bps === null) {
        expect(text).toContain(row.fee_basis);
        expect(text).not.toMatch(/null|NaN|fee\s+bps|\b0% fee/);
      } else {
        expect(text).toContain(`${row.fee_bps} bps per side`);
      }
      view.unmount();
    }
  }
});

it("keeps the guided wording honest for a fee with no whole bps rate", () => {
  const view = render(<SpotContract venue="hollaex" pair="BTC-USDT" timeframe="1h" wizard />);
  const text = view.container.textContent ?? "";
  expect(text).toContain(expanded.hollaex.fee_basis);
  expect(text).not.toMatch(/null|NaN|\b0% fee/);
});
