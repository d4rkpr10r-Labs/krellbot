import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DecisionMarkers } from "./DecisionMarkers";

afterEach(cleanup);

it("opens a daily-loss hold and sends a gap fill to its original input and rule", () => {
  const open = vi.fn();
  render(<DecisionMarkers start={10} active={10} open={open} bars={[
    { bar_ts: 5000, markers: [
      { source: "paper", kind: "refusal", action: "daily_loss_limit", input_index: 10, at_ms: 5000 },
      { source: "paper", kind: "stop_change", action: "raise", input_index: 10, at_ms: 5000, from: "95", to: "99" },
    ] },
    { bar_ts: 6000, markers: [
      { source: "replay", kind: "fill", action: "stop", input_index: 9, at_ms: 6000, price: "77", trigger: "80" },
    ] },
  ]} />);
  fireEvent.click(screen.getByRole("button", { name: /Paper.*refusal.*daily loss limit/ }));
  expect(open).toHaveBeenCalledWith(10);
  fireEvent.click(screen.getByRole("button", { name: /Replay.*fill.*stop.*77/ }));
  expect(open).toHaveBeenLastCalledWith(9);
  expect(screen.getByRole("button", { name: /Paper.*stop change.*95.*99/ })).toBeDefined();
});
