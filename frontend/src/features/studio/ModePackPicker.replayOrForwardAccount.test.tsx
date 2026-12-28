/**
 * Below the built-in examples, Studio says a validated grid, basket or margin plan runs two ways in Strategies: a
 * replay of one recording that keeps nothing, or a forward paper account that keeps its balance and moves only on
 * the bars you send (docs/trading-modes.md).
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ModePackPicker } from "./ModePackPicker";

afterEach(cleanup);

it("tells a grid, basket or margin plan apart as a replay or a forward paper account", async () => {
  const modes = [{ id: "mode-grid", label: "Grid", description: "", pack: { id: "mode-grid", label: "Grid" } }];
  render(<ModePackPicker onPick={vi.fn()} loadModes={async () => ({ schema_version: "1", modes })} />);
  await screen.findByTestId("studio-mode-pack-mode-grid");
  expect(screen.getByTestId("studio-mode-pack-plan-routes").textContent?.replace(/\s+/g, " ").trim()).toBe(
    "A validated grid, basket or margin plan runs two ways in Strategies. A replay runs one recording from start to " +
      "finish and keeps nothing. A forward paper account keeps its balance and moves only when you send the next " +
      "closed bar, also while it closes.",
  );
});

it("keeps the two ways in view when the built-in modes cannot be read", async () => {
  render(<ModePackPicker onPick={vi.fn()} loadModes={() => Promise.reject(new Error("offline"))} />);
  await screen.findByTestId("studio-mode-pack-error");
  expect(screen.getByTestId("studio-mode-pack-plan-routes").textContent).toContain("forward paper account");
});
