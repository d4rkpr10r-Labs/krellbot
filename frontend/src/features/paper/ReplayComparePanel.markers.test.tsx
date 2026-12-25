import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
const TOTAL = 40;
const DIVERGENCE = 30;
const ts = (index: number) => T0 + index * HOUR;
const fill = (input: number, action: string): DecisionMarker =>
  ({ source: "replay", kind: "fill", action, rule: action, input_index: input, price: "10", qty: "1" });
// Each replay fill sits on the bar it executed on and answers the decision one bar earlier.
const MARKERS: Record<number, DecisionMarker[]> = { 15: [fill(14, "entry")], 21: [fill(20, "exit")] };

function row(index: number) {
  const cls = index === DIVERGENCE ? "decision_differs" : "match";
  return {
    bar_ts: ts(index), class: cls, side: null, reason_code: cls, reason: "Reason " + index, gate: null,
    paper: {
      signal: "flat", position: "flat", action: "none", stops: [], fill: null, modeled_px: null,
      reconcile_blocked: false, journal_ms: ts(index) + HOUR, stop_change: null,
    },
    replay: { signal: "flat", position: "flat", action: "none", held_by: null, stop: null, fill: null },
    fill_comparisons: [],
    attribution: { data: "paired", decision: cls === "match" ? "same" : "different" },
    input: { open: "1", high: "2", low: "0.5", close: "1.5", volume: "3" },
    markers: MARKERS[index] ?? [],
  };
}

/** A paged answer of `GET /api/v1/paper/replay-compare`, with markers. */
function compared(url: string) {
  const query = new URL(url, "http://localhost").searchParams;
  const limit = Number(query.get("limit"));
  const start = query.get("start") === "first"
    ? Math.min(TOTAL - limit, Math.max(0, DIVERGENCE - Math.floor(limit / 2)))
    : Math.min(TOTAL, Number(query.get("start")));
  return Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample", status: "compared",
    label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
      + "not live results and not market performance.",
    window: { from_bar_ms: ts(0), to_bar_ms: ts(TOTAL - 1), paper_ticks: TOTAL },
    replay: { pack_sha256: "a".repeat(64), data_manifest_sha256: "b".repeat(64) },
    research_run: null,
    counts: { match: TOTAL - 1, decision_differs: 1 },
    bar_count: TOTAL,
    model_differences: [],
    bars: Array.from({ length: TOTAL }, (_, index) => row(index)).slice(start, start + limit),
    comparison: {
      version: "1",
      first_divergence: {
        index: DIVERGENCE, bar_ts: ts(DIVERGENCE), class: "decision_differs", reason_code: "decision_differs",
      },
      first_unknown: null,
      rules: { timeframe: "1h", entry: null, exit: null, risk: { stop: null }, indicators: {} },
      attribution: {
        coverage: { status: "observed", unobserved_rows: 0, missing_both: 0, first_missing_both_ms: null },
      },
      page: {
        start, limit,
        previous: start ? Math.max(0, start - limit) : null,
        next: start + limit < TOTAL ? start + limit : null,
      },
    },
  });
}

it("opens a marker's input bar on this page, or a page that starts at it", async () => {
  const read = vi.fn(async (url: string) => compared(url));
  vi.stubGlobal("fetch", read);
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 30 · Decisions differ" });
  const said = () => screen.getAllByRole("status").map(node => node.textContent);
  await waitFor(() => expect(said()).toEqual(["Bar 30 · Decisions differ"]));

  // The fill sits on bar 21 and opens its decision, bar 20, as the bar list would: no new read, nothing stale spoken.
  fireEvent.click(screen.getByRole("button", { name: /^Replay · Fill · exit .* Input bar 20$/ }));
  expect(screen.getByRole("heading", { name: "Bar 20 · Same decision" })).toBeDefined();
  expect(said()).toEqual([""]);
  expect(read).toHaveBeenCalledTimes(1);

  // The fill on bar 15, the first on this page, answers bar 14 on the page before.
  fireEvent.click(screen.getByRole("button", { name: /^Replay · Fill · entry .* Input bar 14$/ }));
  const heading = await screen.findByRole("heading", { name: "Bar 14 · Same decision" });
  expect(read.mock.lastCall?.[0]).toContain("start=14");
  expect(document.activeElement).toBe(heading);
});

it("holds focus on the opened bar from the moment its page appears", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => compared(url)));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 30 · Decisions differ" });

  // The first look at the new page, before any later work: the pressed marker is gone, so focus must be here already.
  let focused: string | null | undefined;
  const seen = new MutationObserver(() => {
    if (focused === undefined && screen.queryByRole("heading", { name: "Bar 14 · Same decision" })) {
      focused = document.activeElement?.textContent;
    }
  });
  seen.observe(document.body, { childList: true, subtree: true });
  fireEvent.click(screen.getByRole("button", { name: /^Replay · Fill · entry .* Input bar 14$/ }));
  await screen.findByRole("heading", { name: "Bar 14 · Same decision" });
  seen.disconnect();
  expect(focused).toBe("Bar 14 · Same decision");
});
