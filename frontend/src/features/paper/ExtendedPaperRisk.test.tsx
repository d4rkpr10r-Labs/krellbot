import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { SpotContract } from "./PaperContract";

afterEach(cleanup);

for (const wizard of [true, false]) {
  it("explains the observed HollaEx fee without implying zero, wizard " + wizard, () => {
    const { container } = render(
      <SpotContract venue="hollaex" pair="BTC-USDT" timeframe="1h" wizard={wizard} />
    );
    const text = container.textContent;
    expect(text).toContain("fee rate unknown");
    expect(text).toContain("BTC on buys");
    expect(text).toContain("USDT on sells");
    expect(text).toContain("api.hollaex.com");
    expect(text).not.toMatch(/0% fee|0 bps per side/);
  });
}

it("keeps the fixed Hyperliquid charge separate from slippage", () => {
  const { container } = render(<SpotContract venue="hyperliquid" pair="UBTC-USDC" timeframe="1h" />);
  expect(container.textContent).toContain("7 bps per side");
  expect(container.textContent).toContain("5 bps slippage");
});
