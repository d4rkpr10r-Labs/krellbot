/**
 * The editor tells the person, before Run, that a scheduled plan starts buying
 * only from a flat position: a run started while the strategy holds a position
 * buys nothing until it sells (docs/trading-modes.md, ADR 1001).
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

it("says a scheduled plan adds to the position it builds and buys nothing while an earlier position is held", async () => {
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
  render(
    <Editor
      client={client}
      initial={{ revision_id: "r", state: "draft", bytes: JSON.stringify(pack) }}
      onOpenInRun={vi.fn()}
      onOpenResearch={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Validate" }));

  const hint = await screen.findByText(/recurring paper buys/i);
  expect(hint.textContent).toBe(
    "Recurring paper buys can add to the position they build. A run started while this strategy holds a " +
      "position buys nothing until it sells. Each installment and skip is recorded in Operations. Backtesting is " +
      "unavailable for this plan.",
  );
});
