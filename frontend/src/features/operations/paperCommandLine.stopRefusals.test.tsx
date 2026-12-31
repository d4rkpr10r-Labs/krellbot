import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { JournalBrowsePanel } from "./JournalBrowsePanel";
import type { JournalRecordRow } from "./client";
import { paperCommandLine, paperCommandTitle } from "./paperCommandLine";

function refused(code: string, mode: unknown): JournalRecordRow {
  return {
    ts: 1800000000,
    kind: "paper_command",
    venue: "kraken",
    pack: "test-run",
    bar_ts: 0,
    mode: "paper",
    summary: "",
    detail: { command: "disarm", outcome: "refused", pair: "SUIUSD", code, mode },
  };
}

it.each(["LIVE", "shadow", "", null, undefined, 1])(
  "does not guess the run mode from the row when the receipt records %j",
  (mode) => {
    const row = refused("stored_mode_not_live", mode);
    expect(paperCommandLine(row)).toBe(
      "Stop refused: this record does not identify a live run (SUI/USD on Kraken, mode unknown)",
    );
    expect(paperCommandTitle(row)).toContain("code: stored_mode_not_live");
  },
);

it.each([
  ["paper", "stored_mode_not_live", "this record does not identify a live run"],
  ["live", "armed_again", "the run changed before it could be stopped"],
  ["live", "live_state_needs_newer_build", "this build cannot manage the saved live state"],
])("explains a %s Stop refusal and preserves %s in the title", (mode, code, reason) => {
  const row = refused(code, mode);
  expect(paperCommandLine(row)).toBe(`Stop refused: ${reason} (SUI/USD on Kraken, ${mode})`);
  expect(paperCommandTitle(row)).toContain(`code: ${code}`);
});

afterEach(cleanup);

it.each([["LIVE", "mode unknown"], ["live", "live"], ["paper", "paper"]])(
  "uses the receipt mode %s consistently in both journal columns",
  async (mode, label) => {
    const client = {
      getOperations: vi.fn(),
      promote: vi.fn(),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      engageKill: vi.fn(),
      releaseKill: vi.fn(),
      ackAlert: vi.fn(),
      listJournal: vi.fn().mockResolvedValue([refused("armed_again", mode)]),
    };
    render(<JournalBrowsePanel client={client} />);
    expect((await screen.findByTestId("ops-journal-mode-cell-0")).textContent).toBe(label);
    expect(screen.getByTestId("ops-journal-row-0").textContent).toContain(`(SUI/USD on Kraken, ${label})`);
  },
);
