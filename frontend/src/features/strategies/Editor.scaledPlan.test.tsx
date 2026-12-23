/**
 * A scheduled plan with weighted entries, profit targets or a trailing stop
 * says so before Run (docs/trading-modes.md, ADR 1002). A plan with one
 * entry keeps the recurring-plan hint.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

const entry = { order_type: "market", time_in_force: "ioc" };
const schedule = { every_bars: 2, installment_quote: "100", cap_quote: "100" };

async function hintFor(execution: Record<string, unknown>): Promise<string | null> {
  const pack = { ...seedOwnedStrategyPack("Scaled"), schema_version: 1.1, execution };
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
  return (await screen.findByText(/recurring paper buys/i)).textContent;
}

it.each([
  ["weighted entries", { entries: [{ ...entry, weight_bps: 4000 }, { ...entry, weight_bps: 6000 }] }],
  ["profit targets", { entries: [{ ...entry, weight_bps: 10000 }], take_profits: [{ gain_bps: 500, weight_bps: 10000 }] }],
  ["a trailing stop", { entries: [{ ...entry, weight_bps: 10000 }], trailing_stop_bps: 200 }],
])("explains a plan with %s before Run", async (_name, plan) => {
  expect(await hintFor({ ...plan, budget_schedule: schedule })).toBe(
    "Recurring paper buys can add to the position they build. A run started while this strategy holds a " +
      "position buys nothing until it sells. Entry weights split each cycle. Profit targets sell part of the " +
      "position, and one stop covers the rest. Each installment, sale and skip is recorded in Operations. " +
      "Backtesting is unavailable for this plan.",
  );
});

it("keeps the recurring-plan hint for one entry without targets", async () => {
  expect(await hintFor({ entries: [{ ...entry, weight_bps: 10000 }], budget_schedule: schedule })).toMatch(
    /^Recurring paper buys can add to the position they build\. .* Each installment and skip is recorded/,
  );
});
