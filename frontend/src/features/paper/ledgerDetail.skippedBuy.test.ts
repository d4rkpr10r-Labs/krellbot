import { expect, it } from "vitest";
import { ledgerDetailSummary } from "./ledgerDetail";

function summary(extra: Record<string, unknown>) {
  return ledgerDetailSummary({
    ts: 1, kind: "tick", venue: "kraken", pack: "sample", pair: "SOLUSD",
    detail: { mode: "paper", reason: "entry", entry_qty: "0", ...extra },
  });
}

it.each([
  ["insufficient_cash", "not enough cash within the spending limit"],
  ["minimum_not_met", "below the market minimum"],
])("explains a skipped buy for %s", (code, reason) => {
  expect(summary({ entry_skipped: code })).toBe(`Buy skipped: ${reason}`);
  expect(summary({ entry_skipped: code, owned_qty_after: "2" })).toBe(`Buy skipped: ${reason} · holding 2`);
  expect(summary({ entry_skipped: code, stop_qty: "2" })).toBe("Stop filled, sold 2");
  expect(summary({ entry_skipped: code, entry_qty: "1" })).toBe("Bought 1");
});

it("does not present an unknown raw skip code as a diagnosis", () => {
  expect(summary({ entry_skipped: "private value" })).toBe("Buy skipped");
});
