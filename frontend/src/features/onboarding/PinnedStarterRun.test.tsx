import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StarterPicker } from "../strategies/StarterPicker";
import { FirstRunWizard, writeFirstRunWizardState } from "./FirstRunWizard";
import examples from "./starterRuns.json";

afterEach(() => { cleanup(); window.localStorage.clear(); });

it("offers a separate offline run for every starter without rewriting the pack selected later", async () => {
  const pick = vi.fn();
  const rows = examples.map(({pack}) => ({ id: pack.id, pack, label: pack.label, description: "Example" }));
  render(<StarterPicker variant="consumer" eager onPick={pick} loadStarters={async () => ({
    schema_version: "1", catalogue_version: "1", examples: rows,
  })} />);
  for (const { pack, versions } of examples) {
    const li = await screen.findByTestId("starter-picker-item-" + pack.id);
    const preview = within(li).getByText("Explore a pinned run");
    fireEvent.click(preview);
    const choices = within(li).getByLabelText("Example allocation");
    expect((choices as HTMLSelectElement).value).toBe(String(pack.risk.max_account_pct));
    for (const { allocation, trial } of versions) {
      fireEvent.change(choices, { target: { value: String(allocation) } });
      expect(li.textContent).toContain(trial.scenario_sha256);
      expect(li.textContent).toContain(trial.pack_sha256);
      expect(li.textContent).toContain("Kraken SUI/USD");
      if (trial.selected.fills.length === 2) expect(li.textContent).toContain("stop sold on the same bar");
    }
    fireEvent.change(choices, {target:{value:"5"}});
    expect(pick).not.toHaveBeenCalled();
    fireEvent.click(within(li).getByRole("button", {name:/^Use /}));
    expect(pick.mock.calls[0][0].pack).toEqual(pack);
    pick.mockClear();
  }
});

it("hides the pinned result if a fetched catalogue reuses an ID for a different pack", async () => {
  const {pack} = examples[0];
  render(<StarterPicker variant="consumer" eager onPick={vi.fn()} loadStarters={async () => ({
    schema_version:"1", catalogue_version:"1", examples:[
      { id:pack.id, label:pack.label, description:"Different", pack:{...pack, timeframe:"4h"} },
    ],
  })}/>);
  await screen.findByTestId("starter-picker-item-" + pack.id);
  expect(screen.queryByText("Explore a pinned run")).toBeNull();
});

it("makes the original examples available before connecting the wizard, independent of market overrides", () => {
  writeFirstRunWizardState({ status:"active", stepId:"choose", selectedStarterId:null });
  const load = vi.fn();
  render(<FirstRunWizard loadStarters={load}/>);
  fireEvent.change(screen.getByTestId("first-run-wizard-market"), {target:{value:"coinbase"}});
  expect(screen.getAllByText("Explore a pinned run")).toHaveLength(examples.length);
  const li = screen.getByTestId("first-run-wizard-tile-" + examples[0].pack.id);
  fireEvent.click(within(li).getByText("Explore a pinned run"));
  expect(li.textContent).toContain("Kraken SUI/USD");
  expect(load).not.toHaveBeenCalled();
});
