/**
 * Applying a revision that buys on a schedule says what its schedule does next.
 *
 * A schedule's budget belongs to the arm, so an apply starts a new one, and
 * only from a flat position: a run that holds a position when the revision is
 * applied buys nothing until it sells that position (docs/trading-modes.md,
 * ADR 1001). A revision with no schedule is asked about as before.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LibraryClient, OwnedDraftSummary, OwnedRevisionBytes, RunningRevision } from "./libraryClient";
import { RevisionCompare, type ApplyToPaperRun } from "./RevisionCompare";

vi.mock("../../session", () => ({ getCsrf: () => "csrf-for-tests" }));

afterEach(cleanup);

const RUNNING_ID = "a".repeat(64);
const DRAFT_ID = "b".repeat(64);

const v1Pack = {
  schema_version: 1,
  id: "scheduled-sui",
  version: "1.0.0",
  label: "Scheduled SUI",
  author: "tests",
  timeframe: "1h",
  indicators: { sma2: { fn: "sma", src: "close", len: 2 } },
  entry: ["close", ">", 9],
  exit: ["sma2", "<", 1],
  risk: { max_account_pct: 50, stop: { type: "pct", pct: 5 } },
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
};

const scheduledPack = {
  ...v1Pack,
  schema_version: 1.1,
  execution: {
    entries: [{ order_type: "market", time_in_force: "ioc", weight_bps: 10000 }],
    budget_schedule: { every_bars: 2, installment_quote: "25", cap_quote: "60" },
  },
};

const SCHEDULE =
  "This revision buys on a schedule, with a new budget. If the run holds a position when you apply it, it buys " +
  "nothing until it sells that position.";

function summary(): OwnedDraftSummary {
  return {
    revision_id: DRAFT_ID,
    strategy_id: "scheduled-sui",
    parent_revision_id: null,
    state: "validated",
    runnable: true,
    created_at: "2026-12-10T10:00:00Z",
    id: "scheduled-sui",
    label: "Scheduled SUI, renamed",
    pair: "SUIUSD",
    timeframe: "1h",
  };
}

function paperRun(): RunningRevision {
  return { venue: "kraken", pair: "SUIUSD", mode: "paper", revision_id: RUNNING_ID, reason: null };
}

function clientWith(running: Record<string, unknown>, draft: Record<string, unknown>): LibraryClient {
  const packs: Record<string, Record<string, unknown>> = { [RUNNING_ID]: running, [DRAFT_ID]: draft };
  return {
    listOwned: vi.fn(),
    getJson: vi.fn(
      (revisionId: string): Promise<OwnedRevisionBytes> =>
        Promise.resolve({ revision_id: revisionId, state: "validated", bytes: JSON.stringify(packs[revisionId]) }),
    ),
    listRunning: vi.fn((): Promise<RunningRevision[]> => Promise.resolve([paperRun()])),
  };
}

/** Compare with what runs, then open the question before an apply. */
async function askToApply(running: Record<string, unknown>, draft: Record<string, unknown>): Promise<HTMLElement> {
  const apply = vi.fn<ApplyToPaperRun>();
  const row = summary();
  render(<RevisionCompare client={clientWith(running, draft)} rows={[row]} row={row} applyToPaperRun={apply} />);
  fireEvent.click(screen.getByTestId("revision-compare-mode-running"));
  fireEvent.click(await screen.findByTestId("revision-compare-apply-open"));
  expect(apply).not.toHaveBeenCalled();
  return screen.getByTestId("revision-compare-apply-go");
}

describe("RevisionCompare — applying a revision that buys on a schedule", () => {
  it.each([
    ["a run with no schedule", v1Pack],
    ["a run with a schedule", scheduledPack],
  ])("tells the person a schedule starts a new budget and waits for a flat position, applied to %s", async (_name, running) => {
    const go = await askToApply(running, { ...scheduledPack, label: "Scheduled SUI, renamed" });

    const note = screen.getByTestId("revision-compare-apply-schedule");
    expect(note.textContent).toBe(SCHEDULE);
    expect(screen.getByTestId("revision-compare-apply-confirm").contains(note)).toBe(true);
    expect(go.getAttribute("aria-describedby")?.split(" ")).toContain(note.id);
  });

  it("says nothing about a schedule for a revision with none", async () => {
    const go = await askToApply(v1Pack, { ...v1Pack, label: "Scheduled SUI, renamed" });

    expect(screen.queryByTestId("revision-compare-apply-schedule")).toBeNull();
    expect(go.getAttribute("aria-describedby")?.split(" ")).toEqual([
      screen.getByTestId("revision-compare-apply-effect").id,
      screen.getByTestId("revision-compare-apply-keeps").id,
    ]);
  });
});
