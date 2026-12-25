/**
 * The start contract for a registry v2 public paper market states the fee
 * the coverage gives: a whole bps rate, or, when the rate is read from the
 * venue's public terms during the run (HollaEx's hosted tier one), its basis
 * and that no figure is known in advance.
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
        expect(text).toContain("no figure known in advance");
        expect(text).not.toMatch(/null|NaN|fee\s+bps|\b0% fee/);
      } else {
        expect(text).toContain(`${row.fee_bps} bps per side`);
      }
      view.unmount();
    }
  }
});

it("keeps the wizard wording honest for a fee read during the run", () => {
  const view = render(<SpotContract venue="hollaex" pair="BTC-USDT" timeframe="1h" wizard />);
  const text = view.container.textContent ?? "";
  expect(text).toContain(expanded.hollaex.fee_basis);
  expect(text).toContain("no figure known in advance");
  expect(text).not.toMatch(/null|NaN|\b0% fee/);
});
