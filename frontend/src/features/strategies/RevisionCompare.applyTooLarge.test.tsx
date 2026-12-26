/**
 * A paper run reads at most 1 MiB of its strategy on each check, so the engine
 * refuses to apply a larger saved revision to one (`revision_too_large_for_paper`,
 * ADR 0719). The refusal says so in plain words, with the limit and the way to a
 * revision that can run; the code stays under a closed Details.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LibraryClient, OwnedDraftSummary, OwnedRevisionBytes, RunningRevision } from "./libraryClient";
import { RevisionCompare, readApplyAnswer, type ApplyToPaperRun } from "./RevisionCompare";

vi.mock("../../session", () => ({ getCsrf: () => "csrf-for-tests" }));

afterEach(() => {
  cleanup();
});

const CODE = "revision_too_large_for_paper";
const RUNNING_ID = "a".repeat(64);
const DRAFT_ID = "b".repeat(64);
const WORDS =
  "This revision's file is larger than 1 MiB, the most a paper run reads on each check, so nothing was changed. " +
  "To use it on paper, save a smaller version of the strategy as a new revision and apply that.";

const runningPack = {
  schema_version: 1,
  id: "trend-follow",
  version: "1.0.0",
  label: "Trend follow",
  author: "tests",
  timeframe: "1h",
  indicators: { sma: { fn: "sma", src: "close", len: 20 } },
  entry: ["close", ">", "sma"],
  exit: ["close", "<", "sma"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
};
const largerPack = { ...runningPack, version: "1.1.0", risk: { max_account_pct: 10, stop: { type: "pct", pct: 3 } } };

const row: OwnedDraftSummary = {
  revision_id: DRAFT_ID,
  strategy_id: "trend-follow",
  parent_revision_id: null,
  state: "validated",
  runnable: true,
  created_at: "2026-12-10T10:00:00Z",
  id: "trend-follow",
  label: "Trend follow",
  pair: "SUIUSD",
  timeframe: "1h",
};

function client(): LibraryClient {
  const packs: Record<string, Record<string, unknown>> = { [RUNNING_ID]: runningPack, [DRAFT_ID]: largerPack };
  const run: RunningRevision = { venue: "kraken", pair: "SUIUSD", mode: "paper", revision_id: RUNNING_ID, reason: null };
  return {
    listOwned: vi.fn(),
    getJson: vi.fn(
      (revisionId: string): Promise<OwnedRevisionBytes> =>
        Promise.resolve({ revision_id: revisionId, state: "validated", bytes: JSON.stringify(packs[revisionId]) }),
    ),
    listRunning: vi.fn((): Promise<RunningRevision[]> => Promise.resolve([run])),
  };
}

describe("RevisionCompare — a revision too large for a paper run", () => {
  it("reads the route's refusal as a refusal with its code", () => {
    const body = { schema_version: "1", ok: false, code: CODE, message: "This saved revision's file is larger." };
    expect(readApplyAnswer(403, body)).toEqual({ outcome: "refused", code: CODE, detail: CODE });
  });

  it("says in plain words that a paper run reads at most 1 MiB, and how to get a revision that can run", async () => {
    const apply = vi.fn<ApplyToPaperRun>(() => Promise.resolve({ outcome: "refused", code: CODE, detail: CODE }));
    render(<RevisionCompare client={client()} rows={[row]} row={row} applyToPaperRun={apply} />);
    fireEvent.click(screen.getByTestId("revision-compare-mode-running"));
    await waitFor(() => expect(screen.getByTestId("revision-compare-apply-open")).toBeTruthy());
    fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    await act(async () => {
      fireEvent.click(screen.getByTestId("revision-compare-apply-go"));
    });

    const refused = screen.getByTestId("revision-compare-apply-refused");
    expect(refused.textContent).toBe(WORDS);
    expect(refused.textContent).not.toContain(CODE);
    const details = screen.getByTestId("revision-compare-apply-refused-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toBe(`Details${CODE}`);
  });
});
