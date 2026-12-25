/**
 * Before Run, a validated scheduled plan lists the numbers the paper engine
 * runs it with: cadence, installment, cap, entry weights, profit targets and
 * trail (docs/trading-modes.md). A validated plan Run cannot open says so.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

const market = { order_type: "market", time_in_force: "ioc", weight_bps: 10000 };
const schedule = { every_bars: 3, installment_quote: "20", cap_quote: "100" };
const planPack = (execution: Record<string, unknown>) => ({
  ...seedOwnedStrategyPack("Plan terms"),
  schema_version: 1.1,
  execution,
});

async function validate(execution: Record<string, unknown>, runnable = true) {
  const pack = planPack(execution);
  const prepared = { revision_id: "r", state: "validated", runnable, pack, errors: [] };
  const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn().mockResolvedValue(prepared), arm: vi.fn() };
  render(
    <Editor
      client={client}
      initial={{ revision_id: "r", state: "draft", bytes: JSON.stringify(pack) }}
      onOpenInRun={vi.fn()}
      onOpenResearch={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Validate" }));
  await screen.findByText(/validated/i, { selector: "[data-testid='editor-revision-id']" });
  return client;
}

it("lists a scheduled plan's cadence, installment and cap, and no sale it lacks", async () => {
  const client = await validate({ entries: [market], budget_schedule: schedule });
  expect(screen.getByTestId("editor-plan-terms").textContent).toBe(
    "Buy due every 3 bars, placed only while the entry rule holds · Up to 20 quote units a buy · At most 100 quote units per start or applied revision",
  );
  expect(client.arm).not.toHaveBeenCalled();
});

it("says a waiting limit can still buy after the entry rule stops holding", async () => {
  await validate({
    entries: [{ order_type: "limit", time_in_force: "gtc", limit_price: "10", weight_bps: 10000 }],
    budget_schedule: schedule,
    limit_model: "close_confirmed_v1",
  });
  expect(screen.getByTestId("editor-plan-terms").textContent).toBe(
    "Buy due every 3 bars, placed only while the entry rule holds · " +
      "A waiting limit can still buy after the rule stops holding · " +
      "Up to 20 quote units a buy · At most 100 quote units per start or applied revision",
  );
});

it("lists entry weights, profit targets and the trail in plan order", async () => {
  await validate({
    entries: [{ ...market, weight_bps: 4000 }, { ...market, weight_bps: 6000 }],
    budget_schedule: { every_bars: 1, installment_quote: "100", cap_quote: "250.5" },
    take_profits: [
      { gain_bps: 500, weight_bps: 2000 },
      { gain_bps: 1000, weight_bps: 3000 },
      { gain_bps: 1250, weight_bps: 5000 },
    ],
    trailing_stop_bps: 250,
  });
  expect(screen.getByTestId("editor-plan-terms").textContent).toBe(
    "Buy due every bar, placed only while the entry rule holds · Each buy takes the next share of 100 quote units in turn: 40%, 60% · " +
      "At most 250.5 quote units per start or applied revision · " +
      "Sells 20% at 5%, 30% at 10% and 50% at 12.5% above the average buy price · Trailing stop 2.5%",
  );
});

it("says a validated plan Run cannot open is for inspection only, with no terms", async () => {
  await validate({ entries: [market] }, false);
  expect(screen.getByText(/^Spot plan 1\.1\./).textContent).toBe(
    "Spot plan 1.1. Validated for inspection only. Run cannot open it and Research cannot backtest it.",
  );
  expect(screen.queryByTestId("editor-plan-terms")).toBeNull();
  expect((screen.getByTestId("editor-open-in-run") as HTMLButtonElement).disabled).toBe(true);
});

it("does not call a reopened scheduled plan inspection only before it is validated again", () => {
  const pack = planPack({ entries: [market], budget_schedule: schedule });
  const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
  render(<Editor client={client} initial={{ revision_id: "r", state: "validated", bytes: JSON.stringify(pack) }} />);
  expect(screen.getByText(/^Spot plan 1\.1\./).textContent).toBe(
    "Spot plan 1.1. Validate to check whether the paper engine supports every instruction.",
  );
  expect(screen.queryByText(/inspection only/i)).toBeNull();
  expect(screen.queryByTestId("editor-plan-terms")).toBeNull();
});
