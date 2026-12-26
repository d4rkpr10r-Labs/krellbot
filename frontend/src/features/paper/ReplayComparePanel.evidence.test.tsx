import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import type { DecisionMarker } from "./DecisionMarkers";
import { ReplayComparePanel } from "./ReplayComparePanel";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// A paper tick read as one evaluation that sent nothing.
const tick = {
  signal: "entry", action: "none", position: "flat", journal_ms: 5500, reconcile_blocked: false,
  fill: null, modeled_px: null, stop_change: null, stops: [],
};
// Two ticks on one bar, or one whose quantities cannot be read, as the comparison sends it: no paper decision.
const unread = { ...tick, signal: null, action: null, position: null, reconcile_blocked: null };
const replayed: DecisionMarker = { source: "replay", kind: "signal", action: "entry", rule: "entry", input_index: 0 };
const bar = {
  class: "unknown", side: "paper", reason_code: "unknown", reason: "Reason.", gate: null, fill_comparisons: [],
  attribution: { decision: "unknown" }, input: { close: "99" }, markers: [replayed],
  replay: { signal: "entry", action: "entered", position: "flat", held_by: null, stop: null,
    fill: { kind: "entry", qty: "2", price: "101", bar_ts: 6000 } },
};

async function inspect(bars: object[]) {
  vi.stubGlobal("fetch", async () => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "demo", label: "Simulated.",
    status: "compared", replay: { pack_sha256: "a", data_manifest_sha256: "b" }, research_run: null,
    comparison: {
      version: "1", page: { start: 0, next: null, previous: null }, rules: {},
      attribution: { coverage: { status: "unknown", unobserved_rows: bars.length, missing_both: 0 } },
    },
    bars, bar_count: bars.length, counts: { match: 0 }, model_differences: [],
  }));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="demo" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  return screen.findByLabelText("Inspect bar");
}

it.each([
  ["duplicate_ticks", null, "The journal has more than one paper tick for this bar, so which one acted is unknown."],
  ["tick_unreadable", 5500, "This paper tick's quantities cannot be read."],
] as const)("reads the paper decision and fill of %s as unknown, never as no fill", async (code, journal_ms, reason) => {
  await inspect([{ ...bar, reason_code: code, reason, bar_ts: 5000, paper: { ...unread, journal_ms } }]);
  expect(screen.getByText(reason)).toBeDefined();
  expect(screen.getByText(/^Paper tick/).textContent).toBe("Paper tick · "
    + (journal_ms ? plainTime(journal_ms).text : "unknown") + " · Signal unknown · Position unknown · Action unknown");
  expect(screen.getByText("Reconciliation hold · unknown")).toBeDefined();
  expect(screen.getByText("Paper reference · unknown")).toBeDefined();
  expect(screen.getByText("Paper · unknown")).toBeDefined();
  expect(screen.queryByText(/No recorded market order fill/)).toBeNull();
  // The replay's own evidence stays, and the timeline and the shared lanes say the same about paper.
  expect(screen.getByText(/^Replay signal entry/)).toBeDefined();
  expect(screen.getByText(/^Replay · entry 2 at 101/)).toBeDefined();
  expect(screen.getByRole("button", { name: /^Replay · Signal · entry/ })).toBeDefined();
  expect(screen.queryByRole("button", { name: /^Paper ·/ })).toBeNull();
  expect(screen.getByRole("region", { name: "Three modes on one time axis" }).textContent)
    .toContain("Paper · unknown on this bar");
});

it("keeps a recorded stop and hold beside no recorded market order fill", async () => {
  await inspect([{ ...bar, bar_ts: 5000, class: "signal_gated", gate: { code: "reconciliation", text: "Entry held." },
    paper: { ...tick, reconcile_blocked: true, stops: [{ trigger: "90", trigger_bar_ts: 4000, price: "89", qty: "1" }] },
  }]);
  expect(screen.getByText("Reconciliation hold · yes")).toBeDefined();
  expect(screen.getByText("reconciliation · Entry held.")).toBeDefined();
  expect(screen.getByText(/Paper stop trigger 90/)).toBeDefined();
  expect(screen.getByText("Paper · stop 1 at 89")).toBeDefined();
  expect(screen.getByText("Paper · No recorded market order fill")).toBeDefined();
});

it("tells no market fill from a fill without a price and a missing tick as the bar changes", async () => {
  const cursor = await inspect([
    { ...bar, bar_ts: 5000, reason_code: "entry_hold_not_journaled", paper: tick },
    { ...bar, bar_ts: 6000, reason_code: "dataset_ends", paper: { ...tick, action: "entered",
      journal_ms: 6500, fill: { kind: "entry", qty: "1.5", price: null }, modeled_px: "103" } },
    { ...bar, bar_ts: 7000, class: "bar_missing", reason_code: "paper_tick_missing", paper: null },
  ]);
  expect(screen.getByText(/Signal entry · Position flat · Action none/)).toBeDefined();
  expect(screen.getByText("Paper · No recorded market order fill")).toBeDefined();
  fireEvent.change(cursor, { target: { value: "1" } });
  expect(screen.getByText("Paper · entry 1.5 at unknown price")).toBeDefined();
  expect(screen.getByText("Paper reference · 103")).toBeDefined();
  fireEvent.change(cursor, { target: { value: "2" } });
  expect(screen.getByText("Journal tick unavailable.")).toBeDefined();
  expect(screen.getByText("Paper · unknown")).toBeDefined();
  expect(screen.queryByText("Paper reference · 103")).toBeNull();
});
