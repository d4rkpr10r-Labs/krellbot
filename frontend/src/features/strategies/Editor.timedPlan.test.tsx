/**
 * A scheduled plan with a limit model or a holding time says what each does
 * before Run (docs/trading-modes.md, ADR 1004). Plans without them keep their
 * hint word for word (Editor.scaledPlan.test.tsx).
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

const schedule = { every_bars: 3, installment_quote: "20", cap_quote: "100" };
const limit = { order_type: "limit", time_in_force: "gtc", limit_price: "10", weight_bps: 10000 };
const market = { order_type: "market", time_in_force: "ioc", weight_bps: 10000 };

async function hintFor(execution: Record<string, unknown>) {
  const pack = { ...seedOwnedStrategyPack("Timed order"), schema_version: 1.1, execution };
  const prepared = { revision_id: "r", state: "validated", runnable: true, pack, errors: [] };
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
  const hint = (await screen.findByText(/recurring paper buys/i)).textContent;
  return { hint, client };
}

const opening =
  "Recurring paper buys can add to the position they build. A run started while this strategy holds a " +
  "position buys nothing until it sells. ";
const closing = "Each installment and skip is recorded in Operations. Backtesting is unavailable for this plan.";
const limits =
  "A limit buys only when a closed bar's price and the simulated fill price are both at or under it. " +
  "An exit, stop, pause, freeze or loss limit cancels a waiting limit. ";

it("explains a limit and a holding time before Run, and arms nothing", async () => {
  const { hint, client } = await hintFor({
    entries: [limit],
    budget_schedule: schedule,
    limit_model: "close_confirmed_v1",
    time_exit_bars: 6,
  });
  expect(hint).toBe(
    opening +
      limits +
      "The position is sold 6 bars after its first buy, even while new buys are paused or frozen. " +
      closing,
  );
  expect(client.arm).not.toHaveBeenCalled();
});

it("names one bar of holding time in the singular, for market buys too", async () => {
  const { hint } = await hintFor({ entries: [market], budget_schedule: schedule, time_exit_bars: 1 });
  expect(hint).toBe(
    opening + "The position is sold 1 bar after its first buy, even while new buys are paused or frozen. " + closing,
  );
});
