import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SynchronizedModes } from "./SynchronizedModes";

afterEach(cleanup);

it("keeps the three lanes on the same absolute bar and preserves missing backtests", () => {
  const move = vi.fn();
  const bars = [
    { bar_ts: 5000, paper: { signal: "entry" }, replay: { signal: "entry" }, backtest: null, markers: [] },
    { bar_ts: 7000, paper: null, replay: { signal: "flat" }, backtest: { bar_ts: 7000, signal: "exit",
      fills: [{ side: "sell", price: "777", is_stop: true, qty: "1.1" }] }, markers: [] },
    { bar_ts: 13000, paper: { signal: "entry" }, replay: null, backtest: null, markers: [] },
  ];
  const chart = (index: number) => <SynchronizedModes bars={bars} start={7} active={index} open={move} />;
  const view = render(chart(7));
  const lanes = screen.getByRole("region", { name: "Synchronized modes" });
  expect(lanes.textContent).toContain("Backtest unavailable");
  const slider = screen.getByRole("slider", { name: "Shared bar cursor" });
  fireEvent.change(slider, { target: { value: "8" } });
  expect(move).toHaveBeenCalledWith(8);
  view.rerender(chart(8));
  expect(lanes.textContent).toContain("Paper unavailable");
  expect(lanes.textContent).toContain("stop 1.1 at 777");
  view.rerender(chart(9));
  expect(lanes.textContent).toContain("Replay unavailable");
  expect(lanes.textContent).not.toContain("777");
});
