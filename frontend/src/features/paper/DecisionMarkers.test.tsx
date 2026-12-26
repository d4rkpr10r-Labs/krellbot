import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DecisionMarkers, type DecisionMarker } from "./DecisionMarkers";

afterEach(cleanup);

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const ts = (index: number) => T0 + index * HOUR;
const bars = (start: number, events: Record<number, DecisionMarker[]>, count = 3) =>
  Array.from({ length: count }, (_, offset) => ({ bar_ts: ts(start + offset), markers: events[start + offset] ?? [] }));

const raised: DecisionMarker = {
  source: "paper", kind: "stop_change", action: "raise", rule: "stop", input_index: 9, from: "3313.58", to: "3403.11",
};
const gapStop: DecisionMarker = {
  source: "paper", kind: "fill", action: "stop", rule: "stop", input_index: 10, price: "3059.98", qty: "0.10696",
  trigger: "3403.11", trigger_bar_ts: ts(10), crossed_index: 10, stop_set_index: 9,
};

it("traces a gap-open stop fill to the bar that crossed it and the raise that set its trigger", () => {
  const open = vi.fn();
  render(<DecisionMarkers start={9} active={10} open={open} bars={bars(9, { 9: [raised], 10: [gapStop] })} />);
  fireEvent.click(screen.getByRole("button", {
    name: "Paper · Fill · stop · 0.10696 at 3059.98 · trigger 3403.11 · Rule stop · Input bar 10",
  }));
  expect(open).toHaveBeenLastCalledWith(10);
  fireEvent.click(screen.getByRole("button", { name: "Stop set on bar 9" }));
  expect(open).toHaveBeenLastCalledWith(9);
  fireEvent.click(screen.getByRole("button", { name: "Stop crossed on bar 10" }));
  expect(open).toHaveBeenLastCalledWith(10);
  fireEvent.click(screen.getByRole("button", {
    name: "Paper · Stop change · raised from 3313.58 to 3403.11 · Rule stop · Input bar 9",
  }));
  expect(open).toHaveBeenLastCalledWith(9);
});

it("reads a daily-loss hold as a refusal with its rule and input bar", () => {
  const open = vi.fn();
  const held: DecisionMarker = {
    source: "paper", kind: "refusal", action: "daily_loss_limit", rule: "daily_loss", input_index: 4,
    text: "The daily loss limit held new entries.",
  };
  render(<DecisionMarkers start={3} active={3} open={open} bars={bars(3, { 4: [held] })} />);
  const button = screen.getByRole("button", {
    name: "Paper · Refusal · daily loss limit · The daily loss limit held new entries. · Rule daily loss · Input bar 4",
  });
  expect(button.getAttribute("data-kind")).toBe("refusal");
  fireEvent.click(button);
  expect(open).toHaveBeenCalledWith(4);
});

it("says when the bar that crossed a stop or the change that set it is unavailable", () => {
  const unknown = { ...gapStop, crossed_index: null, stop_set_index: null };
  render(<DecisionMarkers start={10} active={10} open={vi.fn()} bars={bars(10, { 10: [unknown] })} />);
  expect(screen.getByText("Bar that crossed the stop unavailable")).toBeDefined();
  expect(screen.getByText("Bar that set the stop unavailable")).toBeDefined();
  expect(screen.queryByRole("button", { name: /^Stop (crossed|set) on bar/ })).toBeNull();
});

it("labels each bar with its candle open time and marks the selected bar", () => {
  render(<DecisionMarkers start={9} active={10} open={vi.fn()} bars={bars(9, { 10: [gapStop] })} />);
  const columns = within(screen.getByRole("list", { name: "Bars on this page" })).getAllByRole("listitem")
    .filter(item => item.parentElement?.getAttribute("aria-label") === "Bars on this page");
  expect(columns.map(item => item.querySelector("strong")?.textContent)).toEqual(["Bar 9", "Bar 10", "Bar 11"]);
  expect(columns[1].getAttribute("aria-current")).toBe("true");
  expect(columns[1].textContent).toContain("Candle opened");
  expect(columns[1].querySelector("time")?.getAttribute("dateTime")).toBe(new Date(ts(10)).toISOString());
  expect(screen.getByText(/in this browser's time zone/)).toBeDefined();
  // The panel owns the spoken status: markers add no live region of their own.
  expect(screen.queryByRole("status")).toBeNull();
});

it("tells no markers apart from markers the answer does not carry", () => {
  const { rerender } = render(<DecisionMarkers start={0} active={0} open={vi.fn()} bars={bars(0, {})} />);
  expect(screen.getByText("No markers recorded on these bars.")).toBeDefined();
  rerender(<DecisionMarkers start={0} active={0} open={vi.fn()} bars={[{ bar_ts: ts(0) }]} />);
  expect(screen.getByText("Decision markers unavailable.")).toBeDefined();
  expect(screen.queryByRole("list")).toBeNull();
});

it("heads its section one level below the comparison panel's heading, beside the inspected bar's", () => {
  render(<DecisionMarkers start={9} active={10} open={vi.fn()} bars={bars(9, { 10: [gapStop] })} />);
  const section = screen.getByRole("region", { name: "Decision markers" });
  expect(within(section).getByRole("heading", { level: 4, name: "Decision markers" })).toBeDefined();
});
