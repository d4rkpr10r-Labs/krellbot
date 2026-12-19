import { cleanup, render, screen } from "@testing-library/react";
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
