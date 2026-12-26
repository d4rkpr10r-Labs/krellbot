import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { DecisionMarker } from "./DecisionMarkers";
import { ReplayComparePanel } from "./ReplayComparePanel";

const market = { venue: "coinbase", pair: "ETH-USD", pack: "sample" };
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const TOTAL = 9;
const ts = (index: number) => T0 + index * HOUR;
// Each sentence is the server's own for its code (`CODE_TEXT`), as a refusal marker carries it.
const COOLDOWN = "The pack's cooldown after a closed trade held new entries.";
const UNKNOWN = "This version of Krellbot does not know this code, so it cannot say which rule held the decision.";
const KEPT = "The strategy file was missing or could not be read, so new buys were held.";
const MINIMUM = "The buy or its protective stop was below the market's minimum size or value, so nothing was sent.";
const POSITIONS = "Paper and the backtest came into this bar holding different positions (paper flat, backtest long).";
const hold = (source: "paper" | "replay", action: string, rule: string, index: number, text: string): DecisionMarker =>
  ({ source, kind: "refusal", action, rule, input_index: index, text });

type Row = { class: string; side: string | null; reason: string; gate: { code: string; text: string } | null;
  markers: DecisionMarker[] };
const ROWS: Record<number, Row> = {
  // Both held the entry under one rule: one decision, and both holds.
  2: { class: "match", side: "paper", reason: COOLDOWN, gate: { code: "intent_refused", text: COOLDOWN },
    markers: [hold("paper", "cooldown", "intent_refused", 2, COOLDOWN), hold("replay", "cooldown", "protections", 2, COOLDOWN)] },
  3: { class: "signal_gated", side: "paper", reason: UNKNOWN, gate: { code: "intent_refused", text: UNKNOWN },
    markers: [hold("paper", "unknown", "intent_refused", 3, UNKNOWN)] },
  4: { class: "signal_gated", side: "paper", reason: KEPT, gate: { code: "intent_refused", text: KEPT },
    markers: [hold("paper", "strategy_file_unreadable", "intent_refused", 4, KEPT)] },
  // The positions differ, which decides the bar: it names no gate, and paper's hold is still recorded on it.
  5: { class: "decision_differs", side: null, reason: POSITIONS, gate: null,
    markers: [{ source: "paper", kind: "signal", action: "entry", rule: "entry", input_index: 5 },
      hold("paper", "minimum_not_met", "entry_skipped", 5, MINIMUM)] },
};

function row(index: number) {
  const own = ROWS[index] ?? { class: "match", side: null, reason: "Reason " + index, gate: null, markers: [] };
  return {
    bar_ts: ts(index), reason_code: own.class, ...own,
    paper: {
      signal: "entry", position: "flat", action: "none", stops: [], fill: null, modeled_px: null,
      reconcile_blocked: false, journal_ms: ts(index) + HOUR, stop_change: null,
    },
    replay: { signal: "entry", position: index === 5 ? "long" : "flat", action: "none", held_by: null, stop: null, fill: null },
    fill_comparisons: [],
    attribution: { data: "paired", decision: own.class === "match" ? "same" : "different" },
    input: { open: "1", high: "2", low: "0.5", close: "1.5", volume: "3" },
  };
}

/** A paged answer of `GET /api/v1/paper/replay-compare`: bars 0 to 6 of 9, then bars 7 and 8 on `pack`'s evidence. */
function compared(url: string, pack = "a") {
  const later = new URL(url, "http://localhost").searchParams.get("start") === "7";
  const start = later ? 7 : 0;
  return Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample", status: "compared",
    label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
      + "not live results and not market performance.",
    window: { from_bar_ms: ts(0), to_bar_ms: ts(TOTAL - 1), paper_ticks: TOTAL },
    replay: { pack_sha256: pack.repeat(64), data_manifest_sha256: "b".repeat(64) },
    research_run: null,
    counts: { match: 6, signal_gated: 2, decision_differs: 1 },
    bar_count: TOTAL,
    model_differences: [],
    bars: Array.from({ length: TOTAL }, (_, index) => row(index)).slice(start, later ? TOTAL : 7),
    comparison: {
      version: "1",
      first_divergence: { index: 3, bar_ts: ts(3), class: "signal_gated", reason_code: "gated" },
      first_unknown: null,
      rules: { timeframe: "1h", entry: null, exit: null, risk: { stop: null }, indicators: {} },
      attribution: { coverage: { status: "observed", unobserved_rows: 0, missing_both: 0, first_missing_both_ms: null } },
      page: { start, limit: 25, previous: later ? 0 : null, next: later ? null : 7 },
    },
  });
}

const journal = () => within(screen.getByRole("heading", { name: "Journal", level: 5 }).closest("section")!);
const holds = () => journal().queryAllByText(/^(Paper|Replay) hold · /).map(node => node.textContent);
const inspect = (index: number) => fireEvent.change(screen.getByLabelText("Inspect bar"), { target: { value: String(index) } });

it("keeps every hold on a bar in its evidence, with its rule, when a different position decides the bar", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => compared(url)));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 3 · A gate held the signal" });
  // A code this version does not know reads as unknown, with the sentence that says its rule is unknown.
  expect(holds()).toEqual(["Paper hold · unknown code · " + UNKNOWN]);

  inspect(5);
  expect(screen.getByRole("heading", { name: "Bar 5 · Decisions differ" })).toBeDefined();
  expect(screen.getByText(POSITIONS)).toBeDefined();
  expect(holds()).toEqual(["Paper hold · minimum not met · " + MINIMUM]);

  // Two holds on one bar keep two lines, and the bar's gate does not say paper's again.
  inspect(2);
  expect(holds()).toEqual(["Paper hold · cooldown · " + COOLDOWN, "Replay hold · cooldown · " + COOLDOWN]);
  expect(journal().queryByText("intent refused · " + COOLDOWN)).toBeNull();

  inspect(4);
  expect(holds()).toEqual(["Paper hold · strategy file unreadable · " + KEPT]);
  // A bar with no recorded hold shows none from the bar selected before it.
  inspect(6);
  expect(holds()).toEqual([]);
});

it("shows no hold from an earlier page once the evidence changes under the selection", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => compared(url, url.includes("start=7") ? "c" : "a")));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 3 · A gate held the signal" });
  inspect(5);
  expect(holds()).toHaveLength(1);

  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));

  expect(await screen.findByText("The evidence changed. Close and reopen the comparison.")).toBeDefined();
  expect(screen.queryByText(/^(Paper|Replay) hold · /)).toBeNull();
  expect(screen.queryByText(MINIMUM, { exact: false })).toBeNull();
});
