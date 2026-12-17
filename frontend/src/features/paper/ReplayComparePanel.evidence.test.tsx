import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ReplayComparePanel } from "./ReplayComparePanel";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const tick = {
  signal: "entry", action: null, position: null, journal_ms: null, reconcile_blocked: null,
  fill: null, modeled_px: null, stops: [],
};
const bar = {
  class: "unknown", gate: null, attribution: { decision: "unknown" }, input: { close: "99" },
  replay: { signal: "entry", action: "entered", position: "flat", stop: null,
    fill: { kind: "entry", qty: "2", price: "101", bar_ts: 6000 } },
};

function openPanel(bars: (object | null)[]) {
  vi.stubGlobal("fetch", async () => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "demo",
    status: "compared", replay: { pack_sha256: "a", data_manifest_sha256: "b" },
    comparison: {
      version: "1", page: { start: 0, next: null, previous: null }, rules: {},
      attribution: { coverage: { status: "unknown", unobserved_rows: bars.length, missing_both: 0 } },
    },
    bars, bar_count: bars.length, counts: { match: 0 }, model_differences: [],
  }));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="demo" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
}

async function inspect(bars: object[]) {
  openPanel(bars);
  return screen.findByLabelText("Inspect bar");
}

it.each([0, 1])("rejects a null row at offset %i before displaying the page", async offset => {
  const row = { ...bar, bar_ts: 5000, paper: tick };
  openPanel(offset === 0 ? [null, row] : [row, null]);
  expect((await screen.findByRole("alert")).textContent).toContain("evidence changed");
  expect(screen.queryByLabelText("Inspect bar")).toBeNull();
});

it.each([
  ["duplicate_ticks", null, "Several ticks evaluated this bar."],
  ["tick_unreadable", 5500, "Cannot read the paper quantities."],
] as const)("keeps the paper signal and fill unknown for %s", async (reason_code, journal_ms, reason) => {
  await inspect([{ ...bar, reason_code, reason, bar_ts: 5000, paper: { ...tick, journal_ms } }]);
  expect(screen.getByText(reason)).toBeDefined();
  expect(screen.getByText("Paper unavailable")).toBeDefined();
  const stamp = journal_ms ? plainTime(journal_ms).text : "unknown";
  expect(screen.getByText(/^Paper tick/).textContent).toBe(
    "Paper tick · " + stamp + " · Signal unknown · Position unknown · Action unknown"
  );
  expect(screen.getByText("Reconciliation hold · unknown")).toBeDefined();
  expect(screen.getByText("Paper reference · unknown")).toBeDefined();
  expect(screen.getByText("Paper · unknown")).toBeDefined();
  expect(screen.queryByText("Paper · No recorded market order fill")).toBeNull();
  expect(screen.getByText(/Replay signal entry/)).toBeDefined();
  expect(screen.getByText(/^Replay · entry 2 at 101/)).toBeDefined();
});

it("keeps the replay marker but withholds the paper signal from an unreadable tick", async () => {
  const marker = { kind: "signal", action: "entry", input_index: 0, at_ms: 5000 };
  await inspect([{ ...bar, reason_code: "tick_unreadable", bar_ts: 5000, paper: { ...tick, journal_ms: 5500 },
    markers: [{ ...marker, source: "paper" }, { ...marker, source: "replay" }] }]);
  expect(screen.getByRole("button", { name: /Replay · signal · entry/ })).toBeDefined();
  expect(screen.queryByRole("button", { name: /Paper · signal · entry/ })).toBeNull();
});

it("does not infer a missing fill or use unverified stop and hold details", async () => {
  await inspect([{ ...bar, bar_ts: 5000, side: "paper", gate: { code: "daily_loss", text: "Entry held." }, paper: {
    ...tick, modeled_px: "103", reconcile_blocked: true, position: "long",
    stops: [{ trigger: "90", trigger_bar_ts: 4000, price: "89", qty: "1" }],
  } }]);
  expect(screen.queryByText("Paper · No recorded market order fill")).toBeNull();
  expect(screen.getByText("Paper · unknown")).toBeDefined();
  expect(screen.getByText("Paper reference · unknown")).toBeDefined();
  expect(screen.getByText("Reconciliation hold · unknown")).toBeDefined();
  expect(screen.getByText(/Position unknown · Action unknown/)).toBeDefined();
  expect(screen.queryByText(/Paper stop trigger/)).toBeNull();
  expect(screen.queryByText(/Paper · stop/)).toBeNull();
  expect(screen.queryByText(/Entry held/)).toBeNull();
});

it("keeps a verified stop and hold separate from a missing market fill", async () => {
  await inspect([{ ...bar, bar_ts: 5000, class: "signal_gated", side: "paper",
    gate: { code: "reconciliation", text: "Entry held." },
    paper: { ...tick, action: "none", position: "flat", reconcile_blocked: true,
      stops: [{ trigger: "90", trigger_bar_ts: 4000, price: "89", qty: "1" }] },
  }]);
  expect(screen.getByText("Reconciliation hold · yes")).toBeDefined();
  expect(screen.getByText("reconciliation · Entry held.")).toBeDefined();
  expect(screen.getByText(/Paper stop trigger 90/)).toBeDefined();
  expect(screen.getByText("Paper · stop 1 at 89")).toBeDefined();
  expect(screen.getByText("Paper · No recorded market order fill")).toBeDefined();
});

it("distinguishes no market fill from a missing price and a missing tick when switching bars", async () => {
  const paper = { ...tick, action: "none", position: "flat", journal_ms: 5500 };
  const cursor = await inspect([
    { ...bar, bar_ts: 5000, reason_code: "entry_hold_not_journaled", paper },
    { ...bar, bar_ts: 6000, reason_code: "dataset_ends", paper: { ...paper, action: "entered",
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
