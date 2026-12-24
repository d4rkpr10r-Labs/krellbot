import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

const market = { venue: "coinbase", pair: "ETH-USD", pack: "sample" };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const PACK = "a".repeat(64);
const DATA = "b".repeat(64);
const PREFIX = "paper-coinbase-ETH-USD-";
type Tag = { index: number; bar_ts: number; class: string; reason_code: string } | null;
type Coverage = { status: string; unobserved_rows: number; missing_both: number; first_missing_both_ms: number | null };
type Options = { total?: number; divergence?: number | null; unknown?: number | null; coverage?: Coverage; ticks?: number };

const ts = (index: number) => T0 + index * HOUR;
const tag = (index: number | null | undefined, cls: string): Tag =>
  index == null ? null : { index, bar_ts: ts(index), class: cls, reason_code: cls };

function row(index: number, options: Options) {
  const cls = index === options.divergence ? "decision_differs" : index === options.unknown ? "unknown" : "match";
  return {
    bar_ts: ts(index), class: cls, side: null, reason_code: cls, reason: "Reason " + index, gate: null,
    paper: {
      signal: "flat", position: "flat", action: "none", stops: [], fill: null, modeled_px: null,
      reconcile_blocked: false, journal_ms: ts(index) + HOUR,
    },
    replay: { signal: "flat", position: "flat", action: "none", held_by: null, stop: null, fill: null },
    fill_comparisons: [],
    attribution: { data: "paired", decision: cls === "match" ? "same" : "different" },
    input: { open: "1", high: "2", low: "0.5", close: "1.5", volume: "3" },
  };
}

/** A paged comparison answer as `GET /api/v1/paper/replay-compare` returns it. */
function compared(url: string, options: Options = {}) {
  const total = options.total ?? 24;
  const query = new URL(url, "http://localhost").searchParams;
  const limit = Number(query.get("limit"));
  const focus = options.divergence ?? options.unknown;
  const start = query.get("start") === "first"
    ? Math.min(Math.max(0, total - limit), focus == null ? total : Math.max(0, focus - Math.floor(limit / 2)))
    : Math.min(total, Number(query.get("start")));
  const bars = Array.from({ length: total }, (_, index) => row(index, options)).slice(start, start + limit);
  return Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample", status: "compared",
    label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
      + "not live results and not market performance.",
    window: { from_bar_ms: ts(0), to_bar_ms: ts(total - 1), paper_ticks: options.ticks ?? total },
    replay: { pack_sha256: PACK, data_manifest_sha256: DATA },
    research_run: null,
    counts: { match: total - (options.divergence == null ? 0 : 1) - (options.unknown == null ? 0 : 1) },
    bar_count: total,
    model_differences: [],
    bars,
    comparison: {
      version: "1",
      first_divergence: tag(options.divergence, "decision_differs"),
      first_unknown: tag(options.unknown, "unknown"),
      rules: { timeframe: "1h", entry: null, exit: null, risk: { stop: null }, indicators: {} },
      attribution: {
        coverage: options.coverage ?? { status: "observed", unobserved_rows: 0, missing_both: 0, first_missing_both_ms: null },
      },
      page: {
        start, limit,
        previous: start ? Math.max(0, start - limit) : null,
        next: start + limit < total ? start + limit : null,
      },
    },
  });
}

async function open() {
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  return screen.findByRole("region", { name: "Paper and replay" });
}

it("reads on demand and explains a refused comparison", async () => {
  const read = vi.fn(async (_url: string) => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample",
    status: "unavailable", unavailable: { message: "No dataset covers this interval." },
  }));
  vi.stubGlobal("fetch", read);
  render(<ReplayComparePanel {...market} />);
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  expect(await screen.findByText(/No dataset/)).toBeDefined();
  expect(read.mock.calls[0][0]).toContain("start=first");
});

it("rejects evidence returned for a different active pack", async () => {
  vi.stubGlobal("fetch", async () => Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "another",
    status: "unavailable", unavailable: { message: "Wrong pack." },
  }));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  expect(await screen.findByText(/cannot verify/i)).toBeDefined();
  expect(screen.queryByText(/Wrong pack/)).toBeNull();
});

it("opens the first difference and labels both sides as simulations, not market performance", async () => {
  vi.stubGlobal("fetch", async (url: string) => compared(url, { divergence: 10 }));
  render(<ReplayComparePanel {...market} />);
  const panel = await open();
  expect(await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeDefined();
  expect(panel.textContent).toContain("not live results and not market performance");
  expect(panel.textContent).toContain("First difference at index 10. Indexes count from zero.");
  expect(panel.textContent).not.toMatch(/ruled out/);
});

it("does not read an unknown bar before the first difference as agreement", async () => {
  vi.stubGlobal("fetch", async (url: string) => compared(url, { divergence: 10, unknown: 3 }));
  render(<ReplayComparePanel {...market} />);
  const panel = await open();
  await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" });
  expect(panel.textContent).toContain("First observed difference at index 10");
  expect(panel.textContent).toContain("an earlier difference cannot be ruled out");
  expect(panel.textContent).not.toContain("First difference at index 10");
});

it("does not read a bar neither side has before the first difference as agreement", async () => {
  const coverage = { status: "unknown", unobserved_rows: 0, missing_both: 1, first_missing_both_ms: ts(2) + HOUR / 2 };
  vi.stubGlobal("fetch", async (url: string) => compared(url, { divergence: 10, coverage }));
  render(<ReplayComparePanel {...market} />);
  const panel = await open();
  await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" });
  expect(panel.textContent).toContain("an earlier difference cannot be ruled out");
  expect(panel.textContent).toContain("1 due bar missing on both sides");
});

it("never calls an unknown bar a difference when no decision differs", async () => {
  vi.stubGlobal("fetch", async (url: string) => compared(url, { unknown: 5 }));
  render(<ReplayComparePanel {...market} />);
  const panel = await open();
  expect(await screen.findByRole("heading", { name: "Bar 5 · Unknown" })).toBeDefined();
  expect(panel.textContent).toContain("No observed decision difference. First unknown at index 5. Indexes count from zero.");
  expect(screen.queryByRole("button", { name: "First difference" })).toBeNull();
});

it("moves keyboard focus to the new bar after reading later bars", async () => {
  const read = vi.fn(async (url: string) => compared(url, { total: 60, divergence: 10 }));
  vi.stubGlobal("fetch", read);
  render(<ReplayComparePanel {...market} />);
  await open();
  await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" });
  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));
  const heading = await screen.findByRole("heading", { name: "Bar 25 · Same decision" });
  expect(read.mock.calls.at(-1)?.[0]).toContain("start=25");
  expect(document.activeElement).toBe(heading);
});

it("reports changed evidence when a tick arrives between pages", async () => {
  let ticks = 60;
  vi.stubGlobal("fetch", async (url: string) => compared(url, { total: 60, divergence: 10, ticks: ticks++ }));
  render(<ReplayComparePanel {...market} />);
  await open();
  await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" });
  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));
  expect(await screen.findByText("The evidence changed. Close and reopen the comparison.")).toBeDefined();
  expect(screen.queryByRole("heading", { name: /^Bar 25/ })).toBeNull();
});

it("a history traversal to another bar of the page on screen opens that bar again", async () => {
  const link = (index: number, part: string) => "#" + PREFIX + index + "-" + ts(index) + "-" + PACK + "-" + DATA + "-" + part;
  window.history.replaceState(null, "", "/?view=workstation" + link(10, "Journal"));
  const read = vi.fn(async (url: string) => compared(url, { divergence: 10 }));
  vi.stubGlobal("fetch", read);
  render(<ReplayComparePanel {...market} />);
  expect(await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeDefined();
  expect(read.mock.calls[0][0]).toContain("start=10");
  fireEvent.change(screen.getByLabelText("Inspect bar"), { target: { value: "11" } });
  expect(screen.getByRole("heading", { name: "Bar 11 · Same decision" })).toBeDefined();
  expect(window.location.hash).toBe("");
  act(() => {
    window.history.replaceState(null, "", "/?view=workstation" + link(10, "Rule"));
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
  expect(await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" })).toBeDefined();
  expect(read.mock.calls.at(-1)?.[0]).toContain("start=10");
});
