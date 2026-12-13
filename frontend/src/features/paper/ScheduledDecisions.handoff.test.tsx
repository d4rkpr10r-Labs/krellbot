import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ScheduledDecisions, type Schedule } from "./ScheduledDecisions";

afterEach(cleanup);

function renderSlot(reason: string, fields: Record<string, unknown>) {
  const point = {bar_ts: 3600000, reason, blocked: true};
  const row = { ...point, signal: "entry", entry_qty: "0", exit_qty: "0", stop_qty: "0", missed_slots: 0,
    deadline_ms: null, cap: "30", allocated: "50", ...fields };
  const report = {version:"1", identity:"a".repeat(64), index:[point], rows:[row],
    unknown:0, start:0, rules:{[reason]:"Check the open lot."}} as Schedule;
  render(<ScheduledDecisions report={report} start="first" open={vi.fn()} />);
}

it("does not present unverified spending as zero", () => {
  renderSlot("schedule_unknown", { allocated: null });
  expect(screen.getByText(/prior allocation unknown/i)).toBeDefined();
  expect(screen.queryByText(/0 of 30/)).toBeNull();
});

it("shows both the carried limit and tighter cap below prior spending", () => {
  renderSlot("cap_reached", { carried_cap: "60", carried_allocated: "50" });
  expect(screen.getByText(/previous cap 60.*prior allocation 50/i)).toBeDefined();
  expect(screen.getByText(/effective cap 30/i)).toBeDefined();
});

it("rejects excess spending absent from the carried evidence", () => {
  renderSlot("cap_reached", { carried_cap: "60", carried_allocated: "25" });
  expect(screen.getByRole("alert")).toBeDefined();
});

it("keeps exact remaining spending differences below binary float resolution", () => {
  renderSlot("cap_reached", { carried_cap: "60", carried_allocated: "50", allocated: "50.0000000000000001" });
  expect(screen.getByRole("alert")).toBeDefined();
});

it("shows a disputed allocation beneath a higher priority refusal", () => {
  renderSlot("frozen", { allocated: null, allocation_unknown:true });
  expect(screen.getByText(/prior allocation unknown/i)).toBeDefined();
  expect(screen.getByText(/wallet and journal/i)).toBeDefined();
  expect(screen.queryByRole("alert")).toBeNull();
});
