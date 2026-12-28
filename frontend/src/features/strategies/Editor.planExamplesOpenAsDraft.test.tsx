/**
 * A plan example opens in the editor as a new, unsaved draft through the
 * same path as a starter pick. It saves, validates and arms nothing, reads
 * nothing from the network, asks before it replaces unsaved work, and the
 * next Save creates a new revision instead of editing the one that was open.
 * Fake clients only.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { FleetArmedClient } from "../paper/client";
import type { DraftSummary, Pack, StrategyClient } from "./client";
import { Editor } from "./Editor";
import type { LibraryClient, OwnedDraftSummary } from "./libraryClient";
import { PLAN_EXAMPLES, planExampleBytes } from "./PlanExamples";

const SAVED: Pack = {
  schema_version: 1,
  id: "trend-follow",
  version: "1.0.0",
  label: "Trend follow",
  author: "local workstation",
  timeframe: "4h",
  indicators: { ma: { fn: "ema", src: "close", len: 36 } },
  entry: ["close", "crosses_above", "ma"],
  exit: ["close", "crosses_below", "ma"],
  risk: { max_account_pct: 40, stop: { type: "pct", pct: 6.5 } },
  markets: [{ venue: "kraken", pair: "XXBTZUSD" }],
};
const SAVED_BYTES = JSON.stringify(SAVED, null, 2);
const GRID = PLAN_EXAMPLES.find((example) => example.key === "grid")!;
const RECURRING = PLAN_EXAMPLES.find((example) => example.key === "recurring")!;

function client(): StrategyClient {
  return {
    create: vi.fn().mockImplementation(
      async (pack: Pack): Promise<DraftSummary> => ({ revision_id: "rev-new", state: "draft", pack, errors: [] }),
    ),
    edit: vi.fn(),
    validate: vi.fn(),
    arm: vi.fn(),
  };
}

const fetchSpy = vi.fn();

beforeEach(() => {
  fetchSpy.mockReset();
  vi.stubGlobal("fetch", fetchSpy);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function rawJson(): HTMLTextAreaElement {
  return screen.getByLabelText(/raw json/i) as HTMLTextAreaElement;
}

async function openExamples(): Promise<HTMLElement> {
  const section = screen.getByTestId("plan-examples");
  fireEvent.click(within(section).getByText("Plan examples"));
  await within(section).findByRole("combobox", { name: "Example plan" });
  return section;
}

function choose(section: HTMLElement, title: string): void {
  fireEvent.change(within(section).getByRole("combobox", { name: "Example plan" }), {
    target: { value: PLAN_EXAMPLES.find((example) => example.title === title)!.key },
  });
}

describe("Editor plan examples", () => {
  it("opens over a saved revision as a new draft that Save creates, never edits, with no request", async () => {
    const strategies = client();
    render(<Editor client={strategies} initial={{ revision_id: "rev-saved", state: "validated", bytes: SAVED_BYTES }} />);
    expect(screen.getByTestId("editor-revision-id").textContent).toContain("rev-saved");
    const section = await openExamples();
    choose(section, GRID.title);
    fireEvent.click(within(section).getByRole("button", { name: `Open ${GRID.title} as a draft` }));

    // Nothing to keep: the saved revision is unchanged, so no question is asked.
    expect(within(section).queryByRole("group")).toBeNull();
    expect(rawJson().value).toBe(planExampleBytes(GRID));
    expect(screen.queryByTestId("editor-revision-id")).toBeNull();
    expect(within(section).getByRole("status").textContent).toBe(
      `${GRID.title} is in the editor as a new draft. Nothing is saved or started yet. Its rules are in Technical JSON.`,
    );
    // The form can't show a 1.1 plan: the editor points at Technical JSON, as it does for a starter.
    expect(screen.getByTestId("owned-strategy-form-json-only")).toBeTruthy();
    expect(screen.queryByTestId("owned-strategy-form-unsupported")).toBeNull();
    expect(screen.getByTestId("editor-open-in-run")).toHaveProperty("disabled", true);
    expect(strategies.create).not.toHaveBeenCalled();
    expect(strategies.edit).not.toHaveBeenCalled();
    expect(strategies.validate).not.toHaveBeenCalled();
    expect(strategies.arm).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
    await waitFor(() => expect(strategies.create).toHaveBeenCalledTimes(1));
    expect(vi.mocked(strategies.create).mock.calls[0][0]).toEqual(GRID.pack);
    expect(strategies.edit).not.toHaveBeenCalled();
    // Saved: the draft is no longer unsaved, so the status says nothing more.
    await waitFor(() => expect(within(section).getByRole("status").textContent).toBe(""));
  });

  it("asks before it replaces unsaved edits, and keeping them changes nothing", async () => {
    render(<Editor client={client()} initial={{ revision_id: "rev-saved", state: "validated", bytes: SAVED_BYTES }} />);
    const edited = SAVED_BYTES.replace('"Trend follow"', '"Trend follow, edited"');
    fireEvent.change(rawJson(), { target: { value: edited } });
    const section = await openExamples();
    const open = within(section).getByRole("button", { name: `Open ${RECURRING.title} as a draft` });

    fireEvent.click(open);
    const question = within(section).getByRole("group", {
      name: `Replace the draft in the editor with ${RECURRING.title}? Changes you haven't saved are lost. Saved revisions stay in the Library.`,
    });
    const keep = within(question).getByRole("button", { name: "Keep my draft" });
    expect(document.activeElement).toBe(keep);
    fireEvent.click(keep);
    expect(within(section).queryByRole("group")).toBeNull();
    expect(document.activeElement).toBe(open);
    expect(rawJson().value).toBe(edited);

    fireEvent.click(open);
    fireEvent.keyDown(within(section).getByRole("group"), { key: "Escape" });
    expect(within(section).queryByRole("group")).toBeNull();
    expect(document.activeElement).toBe(open);
    expect(rawJson().value).toBe(edited);

    fireEvent.click(open);
    fireEvent.click(within(section).getByRole("button", { name: "Replace the draft" }));
    expect(rawJson().value).toBe(planExampleBytes(RECURRING));
    expect(document.activeElement).toBe(open);
    expect(within(section).getByRole("status").textContent).toContain(`${RECURRING.title} is in the editor`);

    // An example still as it opened loses nothing: the next one opens without a question.
    choose(section, GRID.title);
    fireEvent.click(within(section).getByRole("button", { name: `Open ${GRID.title} as a draft` }));
    expect(within(section).queryByRole("group")).toBeNull();
    expect(rawJson().value).toBe(planExampleBytes(GRID));
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("drops the line naming a copied revision once an example replaces the copy", async () => {
    render(
      <Editor
        client={client()}
        copiedDraft={{ bytes: SAVED_BYTES, origin: { revision_id: "rev-owned-1", state: "validated", label: "Trend follow" } }}
      />,
    );
    expect(screen.getByTestId("editor-copy-origin").textContent).toContain("rev-owned-1");
    const section = await openExamples();
    fireEvent.click(within(section).getByRole("button", { name: `Open ${RECURRING.title} as a draft` }));
    fireEvent.click(within(section).getByRole("button", { name: "Replace the draft" }));
    expect(rawJson().value).toBe(planExampleBytes(RECURRING));
    expect(screen.queryByTestId("editor-copy-origin")).toBeNull();
  });

  it("drops the line naming the running revision once an example replaces its copy", async () => {
    const running: Pack = { ...SAVED, id: "running-strategy", label: "Running strategy" };
    const row: OwnedDraftSummary = {
      revision_id: "rev-running",
      strategy_id: "strat-1",
      parent_revision_id: null,
      state: "deployed",
      runnable: true,
      created_at: "2026-12-04T10:00:00Z",
      id: "running-strategy",
      label: "Running strategy",
      pair: "",
      timeframe: "4h",
    };
    const runs: FleetArmedClient = {
      listFleet: vi.fn().mockResolvedValue({
        schema_version: "1",
        armed: true,
        deployments: [
          {
            venue: "kraken",
            pair: "XXBTZUSD",
            mode: "paper",
            pack_id: "running-strategy",
            entries_paused: false,
            last_tick_ts_ms: null,
            last_tick_result: "no tick yet",
            last_refusal_code: null,
            detail_href: "",
            revision_id: "rev-running",
          },
        ],
      }),
    };
    const library: LibraryClient = {
      listOwned: vi.fn().mockResolvedValue([row]),
      getJson: vi.fn().mockResolvedValue({ revision_id: "rev-running", state: "deployed", bytes: JSON.stringify(running) }),
    };
    render(<Editor client={client()} armedRunsClient={runs} libraryClient={library} />);
    fireEvent.click(await screen.findByRole("button", { name: "Make an editable copy" }));
    expect(screen.getByTestId("editor-copy-origin").textContent).toContain("rev-running");
    const section = await openExamples();
    fireEvent.click(within(section).getByRole("button", { name: `Open ${RECURRING.title} as a draft` }));
    fireEvent.click(within(section).getByRole("button", { name: "Replace the draft" }));
    expect(rawJson().value).toBe(planExampleBytes(RECURRING));
    expect(screen.queryByTestId("editor-copy-origin")).toBeNull();
  });
});
