import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StarterPicker } from "./StarterPicker";
import originals from "../onboarding/starterRuns.json";

afterEach(cleanup);

it.each([false, true])("exposes all three original pinned runs in the editor, compact=%s", async compact => {
  const onPick = vi.fn();
  const examples = originals.map(({ pack }) => ({ id: pack.id, label: pack.label, description: pack.label, pack }));
  render(<StarterPicker eager compact={compact} onPick={onPick}
    loadStarters={async () => ({ schema_version: "1", catalogue_version: "1", examples })}/>);
  for (const { pack, versions } of originals) {
    const item = within(await screen.findByTestId("starter-picker-item-" + pack.id));
    fireEvent.click(item.getByText("Explore a pinned run"));
    const choice = item.getByLabelText("Example allocation");
    fireEvent.change(choice, { target: { value: "5" } });
    expect(item.getByRole("status").textContent).toContain("Limit 5%");
    expect(item.getByText(versions.find(v => v.allocation === 5)!.trial.scenario_sha256)).toBeTruthy();
    expect(onPick).not.toHaveBeenCalled();
    fireEvent.click(item.getByRole("button", { name: /^Use / }));
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ pack }));
    onPick.mockClear();
  }
});

it("refuses to attach a saved receipt to different editor rules under the same name", async () => {
  const { pack } = originals[0];
  render(<StarterPicker eager onPick={vi.fn()} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1", examples: [
      { id: pack.id, label: pack.label, description: pack.label, pack: { ...pack, timeframe: "4h" } },
    ],
  })}/>);
  await screen.findByTestId("starter-picker-item-" + pack.id);
  expect(screen.queryByText("Explore a pinned run")).toBeNull();
});
