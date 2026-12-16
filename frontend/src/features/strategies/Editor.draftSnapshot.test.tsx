import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Editor, type DraftSummary, type StrategyClient } from "./Editor";
import * as packJson from "./packJson";
import * as owned from "./ownedStrategy";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const parent = owned.seedOwnedStrategyPack("Saved strategy");
const initial = { revision_id: "parent", state: "draft" as const, bytes: JSON.stringify(parent, null, 2) };
const edited = { ...parent, label: "Imported replacement" };
const bytes = JSON.stringify(edited, null, 4) + "\n";
const raw = () => screen.getByLabelText<HTMLTextAreaElement>(/raw json/i);
const save = () => fireEvent.click(screen.getByRole("button", { name: "Save" }));

function client(): StrategyClient {
  return { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
}

function watchReads() {
  const parse = vi.spyOn(packJson, "parsePackJson");
  const form = vi.spyOn(owned, "readOwnedStrategy");
  return (text: string) => {
    expect(parse.mock.calls.filter(([input]) => input === text)).toHaveLength(1);
    expect(form.mock.calls.filter(([pack]) => pack?.label === JSON.parse(text).label)).toHaveLength(1);
  };
}

it("reads the reopened bytes once and keeps mutable Save requests separate from the displayed pack", async () => {
  const once = watchReads();
  const api = client();
  const attempts: unknown[] = [];
  api.edit = vi.fn(async (_id, pack) => {
    const risk = pack.risk as Record<string, unknown>;
    attempts.push(risk.max_account_pct);
    risk.max_account_pct = 99;
    throw new Error("Try again");
  });
  render(<Editor client={api} initial={initial} />);
  save();
  await screen.findByTestId("editor-save-error");
  save();
  await screen.findByTestId("editor-save-error");
  const cap = (parent.risk as Record<string, unknown>).max_account_pct;
  expect(attempts).toEqual([cap, cap]);
  expect(raw().value).toBe(initial.bytes);
  once(initial.bytes);
});

it("uses the file's one checked snapshot after an older Save fails without changing its original bytes", async () => {
  const once = watchReads();
  const api = client();
  const publish = vi.fn();
  let fail!: (error: Error) => void;
  api.edit = vi.fn(() => new Promise<DraftSummary>((_, reject) => { fail = reject; }));
  api.create = vi.fn(async pack => ({ revision_id: "replacement", state: "draft" as const, pack, errors: [] }));
  render(<Editor client={api} initial={initial} onRevision={publish} />);
  save();
  fireEvent.change(screen.getByLabelText(/import pack file/i), {
    target: { files: [new File([bytes], "draft.json")] },
  });
  await waitFor(() => expect(raw().value).toBe(bytes));
  await act(async () => fail(new Error("Old failure")));
  expect(screen.queryByTestId("editor-save-error")).toBeNull();
  expect(publish).not.toHaveBeenCalled();
  save();
  await waitFor(() => expect(publish).toHaveBeenCalledTimes(1));
  expect(publish.mock.calls[0][1]).toBe(bytes);
  expect(api.create).toHaveBeenCalledWith(edited);
  expect(api.edit).toHaveBeenCalledTimes(1);
  once(bytes);
});

it("reads each raw edit once, including an invalid edit, and never saves stale valid bytes", async () => {
  const once = watchReads();
  const api = client();
  render(<Editor client={api} initial={initial} />);
  fireEvent.change(raw(), { target: { value: bytes } });
  fireEvent.click(screen.getByRole("button", { name: "Import" }));
  const duplicate = '{"label":"A","label":"B"}';
  fireEvent.change(raw(), { target: { value: duplicate } });
  save();
  expect(await screen.findByText("Invalid JSON")).toBeDefined();
  expect(api.edit).not.toHaveBeenCalled();
  expect(api.create).not.toHaveBeenCalled();
  once(bytes);
  expect(vi.mocked(packJson.parsePackJson).mock.calls.filter(([s]) => s === duplicate)).toHaveLength(1);
});
