import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor, type Pack } from "./Editor";
import { seedOwnedStrategyPack } from "./ownedStrategy";

afterEach(cleanup);

function drafts() {
  return {
    create: vi.fn(async (pack: Pack) => ({ revision_id:"copy", state:"draft" as const, pack, errors:[] })),
    edit: vi.fn(), validate: vi.fn(), arm: vi.fn(),
  };
}

const raw = () => screen.getByLabelText(/raw json/i) as HTMLTextAreaElement;
const button = (name: string) => screen.getByRole("button", {name});
function prepare(example: string) {
  fireEvent.click(screen.getByText("Paper plan examples"));
  const picker = screen.getByRole("combobox", {name:"Example plan"});
  fireEvent.change(picker,{target:{value:example}});
}

it.each(["recurring","scaled","timed","grid","depth","basket","short","perpetualLong","perpetualShort"])(
  "lets a first-time user preview and draft %s without saving, arming or claiming evidence", key => {
    const client = drafts();
    render(<Editor client={client} />);
    prepare(key);
    const instructions = screen.getByTestId("paper-plan-terms").textContent ?? "";
    expect(instructions).toMatch(/hour/i);
    expect(instructions).toMatch(/stop/i);
    expect(instructions).toMatch(/Run|Forward paper account/);
    if (key.startsWith("perpetual") || key === "short")
      expect(instructions).toMatch(/liquidation/i);
    expect(raw().value).toBe("");
    fireEvent.click(button("Use as new draft"));
    const pack = JSON.parse(raw().value);
    expect(pack.schema_version).toBe(1.1);
    expect(pack.execution.entries.length).toBeGreaterThan(0);
    expect(instructions).toContain(pack.markets[0].pair);
    expect(screen.queryByTestId("editor-revision-id")).toBeNull();
    expect((screen.getByTestId("editor-open-in-run") as HTMLButtonElement).disabled).toBe(true);
    expect((button("Validate") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByText("Forward paper account")).toBeNull();
    for (const method of Object.values(client)) expect(method).not.toHaveBeenCalled();
  },
);

it("requires a fresh confirmation if an existing draft or chosen example changes", async () => {
  const client = drafts();
  const initial = {revision_id:"prior", state:"validated" as const, bytes:JSON.stringify(seedOwnedStrategyPack("Saved"))};
  render(<Editor client={client} initial={initial} />);
  prepare("scaled");
  fireEvent.click(button("Use as new draft"));
  expect(raw().value).toBe(initial.bytes);
  fireEvent.click(button("Keep editing"));
  expect(raw().value).toBe(initial.bytes);
  fireEvent.click(button("Use as new draft"));
  fireEvent.change(raw(),{target:{value:"{ incomplete"}});
  expect(screen.queryByText("Replace editor contents")).toBeNull();
  fireEvent.click(button("Use as new draft"));
  fireEvent.change(screen.getByRole("combobox",{name:"Example plan"}),{target:{value:"basket"}});
  expect(screen.queryByText("Replace editor contents")).toBeNull();
  expect(raw().value).toBe("{ incomplete");
  fireEvent.click(button("Use as new draft"));
  fireEvent.click(button("Replace editor contents"));
  const document = JSON.parse(raw().value);
  expect(document.execution.basket.model).toBe("next_open");
  expect(client.create).not.toHaveBeenCalled();
  fireEvent.click(button("Save"));
  await waitFor(()=>expect(client.create).toHaveBeenCalledWith(document));
  expect(client.edit).not.toHaveBeenCalled();
  expect(client.validate).not.toHaveBeenCalled();
  expect(client.arm).not.toHaveBeenCalled();
});

it("keeps a partial form edit and drops stale copy provenance after explicit replacement", () => {
  const bytes = JSON.stringify(seedOwnedStrategyPack("First copy"));
  render(<Editor client={drafts()} copiedDraft={{bytes,origin:{revision_id:"source",state:"validated"}}}/>);
  prepare("timed");
  fireEvent.click(button("Use as new draft"));
  fireEvent.change(screen.getByLabelText("Average length (bars)"),{target:{value:""}});
  expect(screen.queryByText("Replace editor contents")).toBeNull();
  expect((screen.getByLabelText("Average length (bars)") as HTMLInputElement).value).toBe("");
  expect(screen.getByTestId("editor-copy-origin").textContent).toContain("source");
  fireEvent.click(button("Use as new draft"));
  fireEvent.click(button("Replace editor contents"));
  expect(screen.queryByTestId("editor-copy-origin")).toBeNull();
  expect(JSON.parse(raw().value).execution.time_exit_bars).toBe(6);
});

it("explains order minimums and never describes an edited draft as an unchanged example", () => {
  render(<Editor client={drafts()}/>);
  prepare("recurring");
  fireEvent.click(button("Use as new draft"));
  expect(screen.getByText(/Example copied/i)).toBeTruthy();
  fireEvent.change(raw(),{target:{value:"{ unfinished"}});
  expect(screen.queryByText(/Example copied/i)).toBeNull();
  expect(screen.getByTestId("paper-plan-terms").textContent).toMatch(/minimum/i);
});
