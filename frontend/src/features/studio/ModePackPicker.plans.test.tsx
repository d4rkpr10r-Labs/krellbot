/**
 * The built-in examples trade one position. Studio points to the plans the
 * paper engine schedules in Run and says grid and basket plans do not open
 * there (docs/trading-modes.md).
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ModePackPicker } from "./ModePackPicker";

afterEach(cleanup);

it("points from the one-position examples to scheduled plans and keeps grid and basket plans out of Run", async () => {
  const modes = [{ id: "mode-dca", label: "DCA", description: "", pack: { id: "mode-dca", label: "DCA" } }];
  render(<ModePackPicker onPick={vi.fn()} loadModes={async () => ({ schema_version: "1", modes })} />);
  await screen.findByTestId("studio-mode-pack-mode-dca");
  expect(screen.getByText(/^Each example trades one position\./).textContent).toBe(
    "Each example trades one position. Recurring buys and partial profit sales need a 1.1 plan with a " +
      "budget schedule. Validate it in Strategies to see whether it opens in Run. Grid and basket plans do not open in Run.",
  );
});
