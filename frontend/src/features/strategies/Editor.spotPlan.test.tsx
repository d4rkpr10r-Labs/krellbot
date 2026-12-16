import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

it("keeps a validated spot execution plan in Technical JSON and explains why it cannot run", () => {
  const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
  const pack = {
    ...seedOwnedStrategyPack("Planned order"),
    schema_version: 1.1,
    execution: { entries: [{ order_type: "market", time_in_force: "ioc", weight_bps: 10000 }] },
  };
  render(<Editor client={client} initial={{ revision_id: "r", state: "validated", bytes: JSON.stringify(pack) }} />);
  expect((screen.getByTestId("editor-open-in-run") as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/Spot plan 1.1/i)).toBeTruthy();
  expect(JSON.parse((screen.getByLabelText(/raw json/i) as HTMLTextAreaElement).value)).toEqual(pack);
});

it("opens a validated scheduled plan for paper and keeps research unavailable", async () => {
  const pack = {
    ...seedOwnedStrategyPack("Scheduled"),
    schema_version: 1.1,
    execution: {
      entries: [{ order_type: "market", time_in_force: "ioc", weight_bps: 10000 }],
      budget_schedule: { every_bars: 3, installment_quote: "20", cap_quote: "100" },
    },
  };
  const prepared = { revision_id: "r", state: "validated", runnable: true, pack, errors: [] };
  const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn().mockResolvedValue(prepared), arm: vi.fn() };
  const open = vi.fn();
  render(<Editor client={client} initial={{ revision_id: "r", state: "draft", bytes: JSON.stringify(pack) }}
    onOpenInRun={open} onOpenResearch={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Validate" }));
  expect(await screen.findByText(/recurring paper buys/i)).toBeTruthy();
  expect(screen.getByText(/entry weights split each cycle/i)).toBeTruthy();
  expect(screen.queryByRole("button", {name: /open in research/i})).toBeNull();
  fireEvent.click(screen.getByTestId("editor-open-in-run"));
  expect(open).toHaveBeenCalledWith("r");
});

it("describes limits and holding time before a paper run", async () => {
  const pack = {
    ...seedOwnedStrategyPack("Timed order"),
    schema_version: 1.1,
    execution: {
      entries: [{ order_type: "limit", time_in_force: "gtc", limit_price:"10", weight_bps: 10000 }],
      budget_schedule: { every_bars: 3, installment_quote: "20", cap_quote: "100" },
      limit_model: "close_confirmed_v1",
      time_exit_bars: 6,
    },
  };
  const prepared = { revision_id: "r", state: "validated", runnable: true, pack, errors: [] };
  const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn().mockResolvedValue(prepared), arm: vi.fn() };
  render(<Editor client={client} initial={{ revision_id: "r", state: "draft", bytes: JSON.stringify(pack) }} />);
  fireEvent.click(screen.getByRole("button", { name: "Validate" }));
  expect(await screen.findByText(/limits check closed bars/i)).toBeTruthy();
  expect(screen.getByText(/6 bars from the first fill/i)).toBeTruthy();
  expect(client.arm).not.toHaveBeenCalled();
});
