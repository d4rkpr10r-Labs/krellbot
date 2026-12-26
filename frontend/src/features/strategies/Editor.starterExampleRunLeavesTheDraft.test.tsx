/**
 * A starter's example run in Strategies, under Free Starter Examples (docs/offline-examples.md, ADR 1108).
 *
 * Both the first chooser (no draft) and the compact one above a draft offer each shipped starter's saved
 * run, through the same toggle and slot as Workspace's chooser. Opening one, changing its buy size and
 * closing it never replaces, dirties or checks the draft, and never moves its caret: only Use does, as it
 * always has. A catalogue pack whose rules differ from the run's shows no numbers.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import type { FleetArmedClient } from "../paper/client";
import { Editor, type StrategyClient } from "./Editor";
import type { LibraryClient } from "./libraryClient";
import { CONSUMER_STARTER_CARDS } from "./consumerStarterCopy";
import { fetchStarters, type StarterExample } from "./StarterPicker.client";
import saved from "../onboarding/starterRuns.json";

vi.mock("./StarterPicker.client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./StarterPicker.client")>()),
  fetchStarters: vi.fn(),
}));

/** Reports the starter section visible as soon as it is observed, as a browser showing the editor does. */
class VisibleIntersectionObserver {
  constructor(private readonly callback: IntersectionObserverCallback) {}
  observe(target: Element): void {
    this.callback([{ isIntersecting: true, target } as IntersectionObserverEntry],
      this as unknown as IntersectionObserver);
  }
  disconnect(): void {}
  unobserve(): void {}
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}

beforeAll(() => {
  vi.stubGlobal("IntersectionObserver", VisibleIntersectionObserver as unknown as typeof IntersectionObserver);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  cleanup();
  vi.doUnmock("../onboarding/StarterRunPanel");
});

const here = dirname(fileURLToPath(import.meta.url));
const title = (id: string) => CONSUMER_STARTER_CARDS[id]!.title;
const heading = (id: string) => `${title(id)}: what buy size changes`;
const see = (id: string) => `See an example run of ${title(id)}`;
const UNMATCHED = "Example unavailable. This starter could not be matched to the rules its saved run used.";

/** The shipped starter packs, read from the engine's package data, as the local catalogue serves them. */
function shippedCatalogue(): StarterExample[] {
  const root = join(here, "../../../../src/krellbot/packs/examples");
  const manifest = JSON.parse(readFileSync(join(root, "catalogue.json"), "utf8")) as {
    examples: { id: string; file: string; label: string; description: string }[];
  };
  return manifest.examples.map(({ id, file, label, description }) => ({
    id, label, description, pack: JSON.parse(readFileSync(join(root, file), "utf8")),
  }));
}

function serve(examples: StarterExample[]): void {
  vi.mocked(fetchStarters).mockResolvedValue({ schema_version: "1", catalogue_version: "1", examples });
}

/** Every way the editor could save, check or hand on a draft, and no armed run to open instead. */
function editorProps() {
  const client = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
  return {
    client: client as unknown as StrategyClient,
    spies: client,
    armedRunsClient: { listFleet: vi.fn().mockRejectedValue(new Error("offline")) } as FleetArmedClient,
    libraryClient: { listOwned: vi.fn().mockResolvedValue([]), getJson: vi.fn() } as unknown as LibraryClient,
    onRevision: vi.fn(),
    onOpenInRun: vi.fn(),
    onUnsavedDraftChange: vi.fn(),
  };
}

/** A starter's list row: the starter with its one Use, then its example link and, when open, the example. */
async function row(id: string): Promise<HTMLElement> {
  return (await screen.findByTestId(`starter-picker-item-${id}`)).closest("li")!;
}

function rawJson(): HTMLTextAreaElement {
  return screen.getByLabelText(/raw json/i) as HTMLTextAreaElement;
}

/** Heading levels in the editor go down one at a time: none skips a level under the one before it. */
function expectNoSkippedHeading(): void {
  const editor = screen.getByRole("region", { name: "Strategy editor" });
  const levels = [...editor.querySelectorAll("h1, h2, h3, h4, h5, h6")].map(node => Number(node.tagName[1]));
  levels.reduce((previous, level) => {
    expect(level).toBeLessThanOrEqual(previous + 1);
    return level;
  });
}

/** Opens a starter's example from its link as a click would, changes its buy size, resets it and closes it. */
async function exploreAndClose(id: string): Promise<void> {
  const card = await row(id);
  const toggle = within(card).getByRole("button", { name: see(id) });
  toggle.focus();
  fireEvent.click(toggle);
  const trial = await within(card).findByRole("region", { name: heading(id) });
  // It opens in its starter's row, in the slot the link names, under the editor's own headings.
  expect(document.getElementById(toggle.getAttribute("aria-controls")!)?.contains(trial)).toBe(true);
  expect(screen.getByTestId(`starter-picker-item-${id}`).contains(trial)).toBe(false);
  const top = within(trial).getByRole("heading", { level: 3, name: heading(id) });
  await waitFor(() => expect(document.activeElement).toBe(top));
  expectNoSkippedHeading();
  // The served pack is the exact one the run used, so its saved numbers show, at its original size first.
  const choice = (await within(trial).findByLabelText("Buy size")) as HTMLSelectElement;
  expect(choice.value).toBe(String(saved.starters.find(starter => starter.id === id)!.original_percent));
  fireEvent.change(choice, { target: { value: "5" } });
  expect(within(trial).getByRole("status").textContent).toMatch(/^5%: the gain was .+ USD and the loss .+ USD/);
  fireEvent.click(within(trial).getByRole("button", { name: "Reset buy size" }));
  expect(document.activeElement).toBe(choice);
  fireEvent.click(toggle);
  expect(within(card).queryByRole("region")).toBeNull();
  expect(document.activeElement).toBe(toggle);
  expect(toggle.textContent).toBe("See an example run");
}

it("offers each shipped starter's example run in the editor's first chooser, and only Use starts a draft", async () => {
  const catalogue = shippedCatalogue();
  serve(catalogue);
  const props = editorProps();
  render(<Editor {...props} />);
  await row(catalogue[0].id);
  expect(screen.getByTestId("starter-picker").hasAttribute("data-compact")).toBe(false);
  const reported = props.onUnsavedDraftChange.mock.calls.length;
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);

  for (const { id } of catalogue) {
    // The starter keeps its one button, Use; its example link sits after it in its row.
    expect(within(screen.getByTestId(`starter-picker-item-${id}`)).getAllByRole("button")
      .map(button => button.getAttribute("aria-label"))).toEqual([`Use ${title(id)}`]);
    await exploreAndClose(id);
    expect(rawJson().value).toBe("");
  }

  // One example at a time: opening another closes the one that was open.
  const [first, , last] = catalogue;
  fireEvent.click(within(await row(first.id)).getByRole("button", { name: see(first.id) }));
  await screen.findByRole("region", { name: heading(first.id) });
  fireEvent.click(within(await row(last.id)).getByRole("button", { name: see(last.id) }));
  await screen.findByRole("region", { name: heading(last.id) });
  expect(screen.queryByRole("region", { name: heading(first.id) })).toBeNull();

  expect(fetch).not.toHaveBeenCalled();
  expect(props.onUnsavedDraftChange.mock.calls.length).toBe(reported);
  for (const spy of [...Object.values(props.spies), props.onRevision, props.onOpenInRun]) {
    expect(spy).not.toHaveBeenCalled();
  }
  fireEvent.click(within(await row(last.id)).getByRole("button", { name: `Use ${title(last.id)}` }));
  expect(rawJson().value).toBe(JSON.stringify(last.pack, null, 2));
});

it.each([
  ["a saved revision", { initial: { revision_id: "rev-saved", state: "validated" as const, bytes: "" } }],
  ["unfinished typing that is not yet JSON", {}],
])("keeps %s exactly as it was while an example above it opens, changes and closes", async (_, open) => {
  const catalogue = shippedCatalogue();
  serve(catalogue);
  const props = editorProps();
  const bytes = JSON.stringify({ ...catalogue[0].pack, label: "My crossover" }, null, 2);
  const initial = "initial" in open ? { ...open.initial, bytes } : undefined;
  render(<Editor {...props} initial={initial} />);
  await row(catalogue[0].id);
  const raw = rawJson();
  if (initial === undefined) fireEvent.change(raw, { target: { value: '{"label": "My cross' } });
  expect(screen.getByTestId("starter-picker").getAttribute("data-compact")).toBe("true");
  raw.focus();
  raw.setSelectionRange(3, 7);
  const before = {
    text: raw.value,
    status: screen.getByTestId("editor-save-status").textContent,
    revision: screen.queryByTestId("editor-revision-id")?.textContent ?? null,
    reported: props.onUnsavedDraftChange.mock.calls.length,
  };
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);

  for (const { id } of catalogue) await exploreAndClose(id);

  // The same field, the same text and caret; nothing saved, checked, reported or requested.
  expect(rawJson()).toBe(raw);
  expect({
    text: raw.value,
    status: screen.getByTestId("editor-save-status").textContent,
    revision: screen.queryByTestId("editor-revision-id")?.textContent ?? null,
    reported: props.onUnsavedDraftChange.mock.calls.length,
  }).toEqual(before);
  expect([raw.selectionStart, raw.selectionEnd]).toEqual([3, 7]);
  expect(fetch).not.toHaveBeenCalled();
  for (const spy of [...Object.values(props.spies), props.onRevision, props.onOpenInRun]) {
    expect(spy).not.toHaveBeenCalled();
  }

  // Use still replaces the draft, by the editor's existing rules: a fresh copy with no revision.
  const last = catalogue[2];
  fireEvent.click(within(await row(last.id)).getByRole("button", { name: `Use ${title(last.id)}` }));
  expect(rawJson().value).toBe(JSON.stringify(last.pack, null, 2));
  expect(screen.queryByTestId("editor-revision-id")).toBeNull();
});

it.each([
  ["first", undefined],
  ["compact", { revision_id: "rev-saved", state: "draft" as const, bytes: '{"label": "Mine"}' }],
])("shows no numbers in the %s chooser for a catalogue pack whose rules differ from its saved run", async (_, initial) => {
  const [first, ...rest] = shippedCatalogue();
  serve([{ ...first, pack: { ...first.pack, timeframe: "4h" } }, ...rest]);
  render(<Editor {...editorProps()} initial={initial} />);
  const card = await row(first.id);
  expect(screen.getByTestId("starter-picker").hasAttribute("data-compact")).toBe(initial !== undefined);
  fireEvent.click(within(card).getByRole("button", { name: see(first.id) }));
  const trial = await within(card).findByRole("region", { name: heading(first.id) });
  expect((await within(trial).findByRole("alert")).textContent).toBe(UNMATCHED);
  expect(within(trial).queryByLabelText("Buy size")).toBeNull();
  expect(trial.textContent).not.toMatch(/USD|\d/);

  // A starter whose pack is the one its run used still shows its numbers.
  const other = rest[0];
  fireEvent.click(within(await row(other.id)).getByRole("button", { name: see(other.id) }));
  const matched = await screen.findByRole("region", { name: heading(other.id) });
  expect(await within(matched).findByLabelText("Buy size")).toBeTruthy();
});

it("loads the saved runs only when an example first opens, not with the editor", async () => {
  vi.resetModules();
  const loaded = vi.fn();
  vi.doMock("../onboarding/StarterRunPanel", async (importOriginal) => {
    loaded();
    return importOriginal();
  });
  const [{ Editor: FreshEditor }, client] = await Promise.all([import("./Editor"), import("./StarterPicker.client")]);
  const catalogue = shippedCatalogue();
  vi.mocked(client.fetchStarters).mockResolvedValue({ schema_version: "1", catalogue_version: "1", examples: catalogue });
  render(<FreshEditor {...editorProps()} />);
  const card = await row(catalogue[0].id);
  expect(loaded).not.toHaveBeenCalled();
  fireEvent.click(within(card).getByRole("button", { name: see(catalogue[0].id) }));
  await within(card).findByRole("region", { name: heading(catalogue[0].id) });
  expect(loaded).toHaveBeenCalledTimes(1);
});
