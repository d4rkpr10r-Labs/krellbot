/**
 * The Strategies screen sends a saved revision only to what its kind supports. A validated v1 pack and a
 * runnable 1.1 plan open in Run; event and joint packs never do, and are never offered for a backtest: the hint
 * names where they go in Prediction markets, while the editor shows the validated revision unchanged. A revision
 * that is not validated claims nothing. A plan reopened from the library keeps the eligibility the library listed.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

const client = () => ({ create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() });
const spot = { ...seedOwnedStrategyPack("Spot"), schema_version: 1 };
const recurring = {
  ...seedOwnedStrategyPack("Scheduled"),
  schema_version: 1.1,
  execution: {
    entries: [{ order_type: "market", time_in_force: "ioc", weight_bps: 10000 }],
    budget_schedule: { every_bars: 2, installment_quote: "25", cap_quote: "60" },
  },
};
const event = { schema_version: 2, asset_class: "event_contract", id: "forecast-demo", forecast: {} };
const joint = { schema_version: 3, asset_class: "joint", id: "joint-demo", event_contract: event };
const EVENT_HINT =
  "Prediction market pack. It cannot open in Run or be backtested. Export it, open its contract in " +
  "Prediction markets, choose “Paper trade this market”, then Strategy setup → Import a strategy pack.";
const JOINT_HINT =
  "Joint pack. It cannot open in Run or be backtested. Export it and inspect it under " +
  "Joint BTC paper experiment in Prediction markets.";

function open(pack: object, state: "draft" | "validated", runnable?: boolean) {
  const openInRun = vi.fn();
  const openResearch = vi.fn();
  render(
    <Editor
      client={client()}
      initial={{ revision_id: "r1", state, bytes: JSON.stringify(pack), ...(runnable === undefined ? {} : { runnable }) }}
      onOpenInRun={openInRun}
      onOpenResearch={openResearch}
    />,
  );
  const run = screen.getByTestId("editor-open-in-run") as HTMLButtonElement;
  return { run, openInRun, research: screen.queryByRole("button", { name: "Backtest in Research" }) };
}

it.each([
  ["an event pack", event, EVENT_HINT],
  ["a joint pack", joint, JOINT_HINT],
])("never sends %s to Run or Research and names its place in Prediction markets", (_kind, pack, hint) => {
  const { run, openInRun, research } = open(pack, "validated", false);

  fireEvent.click(run);

  expect(run.disabled).toBe(true);
  expect(openInRun).not.toHaveBeenCalled();
  expect(research).toBeNull();
  expect(screen.getByText(hint)).toBeDefined();
});

it.each([
  ["an event pack", event, EVENT_HINT],
  ["a joint pack", joint, JOINT_HINT],
])("stops naming Prediction markets for %s once the editor holds unsaved edits", (_kind, pack, hint) => {
  const { run } = open(pack, "validated", false);

  fireEvent.change(screen.getByLabelText(/raw json/i), {
    target: { value: JSON.stringify({ ...pack, id: "edited-demo" }, null, 2) },
  });

  expect(run.disabled).toBe(true);
  expect(screen.queryByText(hint)).toBeNull();
  expect(screen.getByText("Needs a validated revision")).toBeDefined();
});

it.each([
  ["a v1 pack", spot],
  ["a 1.1 plan", recurring],
  ["an event pack", event],
  ["a joint pack", joint],
])("claims nothing for %s that is not validated", (_kind, pack) => {
  const { run, research } = open(pack, "draft");

  expect(run.disabled).toBe(true);
  expect(research).toBeNull();
  expect(screen.queryByText(EVENT_HINT)).toBeNull();
  expect(screen.queryByText(JOINT_HINT)).toBeNull();
});

it("opens a validated v1 pack in Run and offers its backtest", () => {
  const { run, openInRun, research } = open(spot, "validated", true);

  fireEvent.click(run);

  expect(openInRun).toHaveBeenCalledWith("r1");
  expect(research).not.toBeNull();
});

it("keeps Run for a runnable plan reopened from the library, and no backtest", () => {
  const { run, openInRun, research } = open(recurring, "validated", true);

  fireEvent.click(run);

  expect(openInRun).toHaveBeenCalledWith("r1");
  expect(research).toBeNull();
  expect(screen.getByTestId("editor-plan-terms")).toBeDefined();
});

it("says a validated plan the library lists as not runnable is for inspection only", () => {
  const { run } = open(recurring, "validated", false);

  expect(run.disabled).toBe(true);
  expect(
    screen.getByText("Spot plan 1.1. Validated for inspection only. Run cannot open it and Research cannot backtest it."),
  ).toBeDefined();
});
