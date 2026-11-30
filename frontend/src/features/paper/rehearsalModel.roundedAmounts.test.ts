/**
 * The rehearsal reads like money (M39.41): position and stop show as sent
 * up to 8 places and round only past 8 ("under 0.00000001" for dust), with
 * the exact line for a `title`; cash balances read in cents. Fixture
 * numbers only, not market data.
 */
import { describe, expect, it } from "vitest";
import type { RehearsalStatus } from "./rehearsalClient";
import { exactLineTitle, positionSentence, rehearsalBalances, stopSentence } from "./rehearsalModel";

function status(over: Partial<RehearsalStatus> = {}): RehearsalStatus {
  return {
    schema_version: "1",
    label: "SYNTHETIC PAPER REHEARSAL — simulated fixture, not market data",
    status: "running",
    cursor: 3,
    total_bars: 20,
    balances: { USD: "1000" },
    position: "0.5",
    resting_stop: "95.5",
    recent_fills: [],
    ...over,
  };
}

describe("the rehearsal's lines", () => {
  it("shows a position and a stop with 8 places or fewer as sent, with no title", () => {
    expect(positionSentence(status())).toBe("Position 0.5");
    expect(stopSentence(status())).toBe("Resting stop 95.5");
    expect(exactLineTitle(positionSentence, status())).toBeUndefined();
    expect(exactLineTitle(stopSentence, status())).toBeUndefined();
  });

  it("rounds past 8 places, reads dust as under 0.00000001 and keeps the exact line for the title", () => {
    const s = status({ position: "0.000000004", resting_stop: "165.670000004" });
    expect(positionSentence(s)).toBe("Position under 0.00000001");
    expect(exactLineTitle(positionSentence, s)).toBe("Position 0.000000004");
    expect(stopSentence(s)).toBe("Resting stop 165.67");
    expect(exactLineTitle(stopSentence, s)).toBe("Resting stop 165.670000004");
  });

  it("reads cash in cents and a coin balance as sent up to 8 places", () => {
    const { entries } = rehearsalBalances(status({ balances: { USD: "0.004", BTC: "0.00540", ETH: "0.000000004" } }));
    expect(entries.map((e) => [e.asset, e.amount, e.exact])).toEqual([
      ["BTC", "0.00540", "0.00540"],
      ["ETH", "under 0.00000001", "0.000000004"],
      ["USD", "under 0.01", "0.004"],
    ]);
  });
});
