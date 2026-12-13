import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RefusalInspector } from "./RefusalInspector";

afterEach(cleanup);
it("filters blocked orders by source, direction and rule and opens the original index", () => {
  const open = vi.fn();
  render(<RefusalInspector open={open} data={{
    rules: { daily_loss_limit: "The daily loss limit held this entry.", stop_bar: "Replay stop bar." },
    events: [
      { index: 10, bar_ts: 12000, signal: "entry", source: "replay", code: "stop_bar" },
      { index: 333, bar_ts: 800000, signal: "entry", source: "paper", code: "daily_loss_limit" },
    ],
  }} />);
  fireEvent.click(screen.getByText(/Rejected decisions/));
  fireEvent.change(screen.getByLabelText("Refusal source"), { target: { value: "paper" } });
  expect(screen.queryByText("Replay stop bar.")).toBeNull();
  fireEvent.change(screen.getByLabelText("Refusal direction"), { target: { value: "exit" } });
  screen.getByText(/No recorded refusals match/);
  fireEvent.change(screen.getByLabelText("Refusal direction"), { target: { value: "entry" } });
  fireEvent.change(screen.getByLabelText("Refusal code"), { target: { value: "daily_loss_limit" } });
  screen.getByText("The daily loss limit held this entry.");
  fireEvent.click(screen.getByRole("button", { name: "Inspect bar 333" }));
  expect(open).toHaveBeenCalledWith(333);
});
