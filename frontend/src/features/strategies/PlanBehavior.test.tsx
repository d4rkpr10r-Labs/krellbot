import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);
const entry = { order_type: "market", time_in_force: "ioc", weight_bps: 10000 };
const plan = {
  entries: [entry], budget_schedule: { every_bars: 3, installment_quote: "20", cap_quote: "100" },
};

async function open(execution: object, runnable = true) {
  const pack = { ...seedOwnedStrategyPack("My plan"), schema_version: 1.1, execution };
  const prepared = { revision_id:"r", state:"validated", runnable, pack, errors:[] };
  const client = { create:vi.fn(), edit:vi.fn(), validate:vi.fn().mockResolvedValue(prepared), arm:vi.fn() };
  render(<Editor client={client} initial={{ revision_id:"r", state:"draft", bytes:JSON.stringify(pack) }} />);
  fireEvent.click(screen.getByRole("button", { name: "Validate" }));
  await screen.findByText(/validated/i, { selector: "[data-testid='editor-revision-id']" });
  return client;
}

it("reports the actual cadence and ceiling without inventing a profit order", async () => {
  const client = await open(plan);
  expect((await screen.findByText(/every 3 bars/i)).textContent).toContain("20");
  screen.getByText(/100 quote units/i);
  expect(screen.queryByText(/take-profit|trailing stop/i)).toBeNull();
  expect(client.arm).not.toHaveBeenCalled();
});

it("distinguishes weighted entries and scaled exits, with a trailing stop", async () => {
  await open({
    ...plan, entries: [{ ...entry, weight_bps:4000 }, { ...entry, weight_bps:6000 }],
    take_profits: [{gain_bps:500, weight_bps:3000}, {gain_bps:1000,weight_bps:7000}],
    trailing_stop_bps:200,
  });
  screen.getByText(/40%.*60%/);
  screen.getByText(/30%.*5%/);
  screen.getByText(/70%.*10%/);
  screen.getByText(/trailing stop.*2%/i);
});

it("separates inspection from validation and execution", async () => {
  await open({ entries:[entry] }, false);
  screen.getByText(/inspection only/i);
  expect((screen.getByTestId("editor-open-in-run") as HTMLButtonElement).disabled).toBe(true);
});

it.each([["grid","Grid replay"],["basket","Basket replay"],["margin","Margin replay"]])(
  "a %s runs from the recording with no scheduled wallet",
  async (key,title) => {
    await open({entries:[entry],[key]:{}},false);
    screen.getByText(new RegExp(title+" only","i"));
    expect(screen.getByText(/does not start a scheduled run/i)).toBeTruthy();
    expect((screen.getByTestId("editor-open-in-run") as HTMLButtonElement).disabled).toBe(true);
  },
);
