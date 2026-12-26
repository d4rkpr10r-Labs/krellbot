import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
  window.dispatchEvent(new PopStateEvent("popstate"));
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const TOTAL = 30;
const PACK = "a".repeat(64);
const DATA = "b".repeat(64);
const RUN = "c".repeat(64);
const RESTARTED = "d".repeat(64);
const CHANGED = "The evidence changed. Close and reopen the comparison.";
const ts = (index: number) => T0 + index * HOUR;
const HOLD = { source: "paper", signal: "entry", code: "entries_paused", rule: "entries_paused", text: "New buys were paused." };

function row(index: number) {
  return {
    bar_ts: ts(index), class: "match", side: null, reason_code: "same_decision", reason: "Reason " + index, gate: null,
    paper: {
      signal: "flat", position: "flat", action: "none", stops: [], fill: null, modeled_px: null,
      reconcile_blocked: false, journal_ms: ts(index) + HOUR, stop_change: null,
    },
    replay: { signal: "flat", position: "flat", action: "none", held_by: null, stop: null, fill: null },
    fill_comparisons: [],
    attribution: { data: "paired", decision: "same" },
    input: { open: "1", high: "2", low: "0.5", close: "1.5", volume: "3" },
    markers: [],
  };
}

function refusals(query: URLSearchParams) {
  const filter = { source: query.get("refusal_source"), signal: query.get("refusal_signal"), code: query.get("refusal_code") };
  const items = [{ index: 3, bar_ts: ts(3), class: "match", ...HOLD }].filter(item =>
    (filter.source ?? item.source) === item.source && (filter.signal ?? item.signal) === item.signal &&
    (filter.code ?? item.code) === item.code);
  return {
    version: "1", total: 1, bars: 1,
    facets: { source: { paper: 1, replay: 0 }, signal: { entry: 1, exit: 0 }, code: { entries_paused: 1 } },
    filter, matching: items.length, page: { start: 0, limit: 20, previous: null, next: null }, items,
    journal: { lines: 0, files: 0 },
  };
}

/** Two runs of one strategy started in the same second: the same pack, data, window and bars. Only the run differs. */
function serve(run: unknown) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const query = new URL(url, "http://localhost").searchParams;
    const limit = Number(query.get("limit"));
    const start = query.get("start") === "first" ? 0 : Math.min(TOTAL, Number(query.get("start")));
    return Response.json({
      schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "demo", status: "compared",
      label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
        + "not live results and not market performance.",
      window: { from_bar_ms: ts(0), to_bar_ms: ts(TOTAL - 1), paper_ticks: TOTAL },
      replay: { pack_sha256: PACK, data_manifest_sha256: DATA },
      research_run: null, counts: { match: TOTAL }, bar_count: TOTAL, model_differences: [],
      bars: Array.from({ length: TOTAL }, (_, index) => row(index)).slice(start, start + limit),
      comparison: {
        version: "1",
        ...(run === undefined ? {} : { run_sha256: run }),
        first_divergence: null, first_unknown: null,
        rules: { timeframe: "1h", entry: null, exit: null, risk: { stop: null }, indicators: {} },
        attribution: { coverage: { status: "observed", unobserved_rows: 0, missing_both: 0, first_missing_both_ms: null } },
        page: {
          start, limit,
          previous: start ? Math.max(0, start - limit) : null,
          next: start + limit < TOTAL ? start + limit : null,
        },
        refusals: refusals(query),
      },
    });
  }));
}

const panel = <ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="demo" />;
// A reload forgets which link the page already followed, so the saved link opens again.
const reload = () => window.dispatchEvent(new PopStateEvent("popstate"));

async function compare() {
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  return screen.findByRole("heading", { name: "Bar 0 · Same decision" });
}

it("checks the run across pages even when the pack, dataset, window and bars match", async () => {
  serve(RUN);
  render(panel);
  await compare();
  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));
  await screen.findByRole("heading", { name: "Bar 25 · Same decision" });
  serve(RESTARTED);
  fireEvent.click(screen.getByRole("button", { name: "Earlier bars" }));
  expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
  expect(screen.queryByRole("heading", { name: /^Bar / })).toBeNull();
});

it("opens a saved evidence link only for the run it was made for", async () => {
  serve(RUN);
  const first = render(panel);
  await compare();
  const href = screen.getByRole("link", { name: "Journal" }).getAttribute("href")!;
  expect(href).toBe("#paper-coinbase-ETH-USD-0-" + ts(0) + "-" + PACK + "-" + DATA + "-" + RUN + "-Journal");
  first.unmount();
  window.history.replaceState(null, "", href);
  reload();
  const same = render(panel);
  expect(await screen.findByRole("heading", { name: "Bar 0 · Same decision" })).toBeDefined();
  same.unmount();
  reload();
  serve(RESTARTED);
  render(panel);
  expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
  expect(screen.queryByRole("heading", { name: /^Bar / })).toBeNull();
});

it("reads a link saved before answers named their run as changed", async () => {
  window.history.replaceState(null, "", "#paper-coinbase-ETH-USD-0-" + ts(0) + "-" + PACK + "-" + DATA + "-Journal");
  serve(RUN);
  render(panel);
  expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
});

it("reads a block list from another run as changed", async () => {
  serve(RUN);
  render(panel);
  await compare();
  const blocks = screen.getByText(/^Blocked entries and exits/).closest("details")!;
  fireEvent.click(within(blocks).getByText(/^Blocked entries and exits/));
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
  expect(blocks.open).toBe(true);
  serve(RESTARTED);
  fireEvent.change(within(blocks).getByLabelText("Source"), { target: { value: "replay" } });
  expect((await within(blocks).findByRole("alert")).textContent).toBe(CHANGED);
});

it.each([["an array", [RUN]], ["upper case", RUN.toUpperCase()], ["too short", RUN.slice(1)]])(
  "refuses a run digest that is %s",
  async (_name, run) => {
    serve(run);
    render(panel);
    fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Cannot verify this comparison. Refresh the run and try again.");
  },
);
