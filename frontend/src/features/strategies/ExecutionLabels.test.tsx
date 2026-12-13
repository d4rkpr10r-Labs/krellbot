import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TradingViewAlertPreview } from "../paper/TradingViewAlertPreview";
import { PriceWithTradesChart, readPriceSeries, readTradeMarkers } from "../research/PriceWithTradesChart";
import { ModePackPicker } from "../studio/ModePackPicker";

afterEach(cleanup);

it("names the rule in Studio even with an older catalogue and keeps the original pack", async () => {
  const modes = ["DCA", "Grid", "Rebalance"].map((label) => {
    const id = "mode-" + label.toLowerCase();
    return { id, label, description: "", pack: { id, label } };
  });
  const onPick = vi.fn();
  render(<ModePackPicker onPick={onPick} loadModes={async () => ({ schema_version: "1", modes })} />);
  const buttons = await screen.findAllByRole("button");
  expect(buttons.map((button) => button.textContent)).toEqual([
    "Buy and hold with a stop", "Range entry and exit", "Moving average switch",
  ]);
  fireEvent.click(buttons[0]);
  expect(onPick.mock.calls[0][0]).toBe(modes[0].pack);
});

it("identifies a preview before pasting a TradingView alert", () => {
  render(<TradingViewAlertPreview />);
  expect(screen.getByText(/Preview only/).textContent).toContain("cannot place orders");
});

it("distinguishes signals from dated receipt rows in text and in the chart", () => {
  const trace = ["entry", "flat", "exit"].map((reason, index) => ({
    bar_ts: 1000 + index, input: { close: 10 }, target: { reason },
  }));
  const markers = readTradeMarkers({ trades: [{ side: "buy", bar_ts: 1001 }] }, trace);
  render(<PriceWithTradesChart series={readPriceSeries(trace)} markers={markers} />);
  expect(screen.getByRole("heading").textContent).toBe("Price and signals");
  expect(screen.getByRole("img").getAttribute("aria-label")).toBe(
    "Price and signals, 3 bars, 1 entry signal, 1 exit signal, 1 receipt marker",
  );
  expect(screen.getAllByTestId("research-price-trade-marker-buy").map((node) => node.textContent))
    .toEqual(["Entry signal", "Buy receipt at bar close · fill price unknown"]);
});

it("keeps a dated receipt visible around a same-side signal at the same bar", () => {
  const trace = ["entry", "exit"].map((reason, index) => ({
    bar_ts: 1000 + index, input: { close: 10 }, target: { reason },
  }));
  const markers = readTradeMarkers({ trades: [
    { side: "buy", bar_ts: 1000 }, { side: "sell", ts_ms: 1001 }, { side: "sell" },
  ] }, trace);
  render(<PriceWithTradesChart series={readPriceSeries(trace)} markers={markers} />);
  expect(screen.getByRole("img").getAttribute("aria-label")).toContain("1 entry signal, 1 exit signal, 2 receipt markers");
  for (const side of ["buy", "sell"]) {
    const [signal, receipt] = screen.getAllByTestId("research-price-trade-marker-" + side);
    expect(signal.textContent).toContain("signal");
    expect(receipt.textContent).toContain("receipt at bar close · fill price unknown");
    expect(receipt.getAttribute("data-bar-ts")).toBe(signal.getAttribute("data-bar-ts"));
    expect(receipt.getAttribute("data-shared")).toBe("true");
    expect(receipt.getAttribute("d")).not.toEqual(signal.getAttribute("d"));
  }
});
