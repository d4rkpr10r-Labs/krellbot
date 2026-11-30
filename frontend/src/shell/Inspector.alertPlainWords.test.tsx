// The viewer's zone and "now" are pinned, so the plain times below never depend on the host.
process.env.TZ = "America/New_York";

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AlertRow } from "../features/operations/client";
import { Inspector, selectionFromAlert } from "./Inspector";

/**
 * A selected alert reads in the Inspector as it does in Run's list (M40.9):
 * its plain headline, where, severity and local time. The raw id, kind,
 * code and exact stamps sit behind a collapsed Details toggle. Fixture
 * alerts only.
 */
const NOW = Date.UTC(2026, 10, 30, 12, 0, 0);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  cleanup();
});

const STALE: AlertRow = {
  id: "eae36562ad323ede",
  kind: "scheduler_stale",
  severity: "warning",
  code: "tick_stale",
  venue: "kraken",
  pair: null,
  count: 1,
  first_ts: Date.UTC(2026, 10, 29, 14, 31, 32) / 1000,
  last_ts: Date.UTC(2026, 10, 30, 2, 0, 0) / 1000,
  acknowledged: false,
};

describe("a selected alert in the Inspector", () => {
  it("is described in the same plain words as its row, with the exact values set apart", () => {
    expect(selectionFromAlert(STALE)).toEqual({
      id: "eae36562ad323ede",
      kind: "alert",
      label: "Market checks are overdue",
      detail: "kraken · Warning · last check Nov 29, 9:31 AM",
      exact:
        "Alert eae36562ad323ede (scheduler_stale, tick_stale) · first 2026-11-29T14:31:32.000Z · last 2026-11-30T02:00:00.000Z",
    });
  });

  it("shows the headline, never the raw id, and keeps the id and code behind a collapsed Details toggle", () => {
    render(<Inspector selection={selectionFromAlert(STALE)} />);
    const selected = screen.getByTestId("inspector-selection");
    expect(selected.querySelector(".kbot-inspector__selected-id")).toBeNull();
    expect(selected.querySelector(".kbot-inspector__selected-title")?.textContent).toBe("Market checks are overdue");
    expect(screen.getByTestId("inspector-selection-detail").textContent).toBe(
      "kraken · Warning · last check Nov 29, 9:31 AM",
    );
    const details = selected.querySelector("details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    const toggle = within(details).getByText("Details");
    expect(toggle.tagName).toBe("SUMMARY");
    expect(within(details).getByTestId("inspector-selection-exact").textContent).toContain("eae36562ad323ede (scheduler_stale, tick_stale)");
    fireEvent.click(toggle);
    expect(details.open).toBe(true);
  });

  it("says nothing about when for an alert with no stamp", () => {
    const selection = selectionFromAlert({ ...STALE, kind: "needs_reconcile", severity: "critical", code: "coid-1", venue: null, first_ts: 0, last_ts: 0 });
    expect(selection.detail).toBe("Critical");
    expect(selection.exact).toBe("Alert eae36562ad323ede (needs_reconcile, coid-1)");
  });
});
