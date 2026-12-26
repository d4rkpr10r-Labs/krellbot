// The viewer is in Auckland, so a time in UTC never reads like this browser's own.
process.env.TZ = "Pacific/Auckland";

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ReplayComparePanel } from "./ReplayComparePanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
  window.dispatchEvent(new PopStateEvent("popstate"));
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const BARS = 40;
const PACK = "a".repeat(64);
const DATA = "b".repeat(64);
const RUN = "c".repeat(64);
const ts = (index: number) => T0 + index * HOUR;
const MESSAGE = "No dataset covers every bar this paper run was due to evaluate. Import or fetch this market's "
  + "candles from the first of those bars to its last evaluated bar.";
const NOTICE = "Unavailable · " + MESSAGE;
const LABEL = "This run's own paper records, simulated on this machine: not live results and not market performance.";
const CHANGED = "The paper journal changed. Close and reopen Why different? to read it again.";
const CANNOT = "Cannot verify this list. Refresh the run and try again.";
const PAUSED = "New buys were paused (Pause new buys, or the hold after Close position).";
const PENDING = "An earlier exit's outcome was not settled, so exits were held.";

type Hold = { bar: number; signal: string; code: string; rule: string; text: string };
// New buys were paused on bars 0 to 24; on bar 35 an earlier exit had not settled.
const HOLDS: Hold[] = [
  ...Array.from({ length: 25 }, (_, bar) =>
    ({ bar, signal: "entry", code: "entries_paused", rule: "entries_paused", text: PAUSED })),
  { bar: 35, signal: "exit", code: "exits_pending", rule: "exit_pending", text: PENDING },
];

type Options = {
  holds?: Hold[]; run?: string; ticks?: number; code?: string; unknown?: number; lines?: number;
  list?: (list: Record<string, unknown>) => unknown; withheld?: string;
};

/** `journal_refusals` as the engine serves it for the read's `refusal_*` fields: 20 blocks a page, paper's alone. */
function journal(query: URLSearchParams, { holds = HOLDS, run = RUN, unknown = 2, lines = 0 }: Options) {
  const filter = { source: query.get("refusal_source"), signal: query.get("refusal_signal"), code: query.get("refusal_code") };
  const matching = holds.filter(hold => (filter.source ?? "paper") === "paper" &&
    (filter.signal ?? hold.signal) === hold.signal && (filter.code ?? hold.code) === hold.code);
  const start = Math.min(matching.length, Number(query.get("refusal_start") ?? 0));
  const count = (key: "signal" | "code", values: string[]) =>
    Object.fromEntries(values.map(value => [value, holds.filter(hold => hold[key] === value).length]));
  return {
    version: "1", label: LABEL, run_sha256: run, bar_count: BARS, unknown,
    total: holds.length, bars: new Set(holds.map(hold => hold.bar)).size,
    facets: {
      source: { paper: holds.length, replay: 0 },
      signal: count("signal", ["entry", "exit"]),
      code: count("code", [...new Set(holds.map(hold => hold.code))].sort()),
    },
    filter, matching: matching.length,
    page: { start, limit: 20, previous: start ? Math.max(0, start - 20) : null, next: start + 20 < matching.length ? start + 20 : null },
    items: matching.slice(start, start + 20).map(({ bar, ...hold }) => ({ bar_ts: ts(bar), source: "paper", ...hold })),
    journal: { lines, files: 0 },
  };
}

const base = {
  schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample",
  label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
    + "not live results and not market performance.",
  research_run: null, model_differences: [],
};

/** A paged answer for a run no dataset covers: the missing-data notice and the journal's own blocks. */
function unavailable(url: string, options: Options = {}) {
  const query = new URL(url, "http://localhost").searchParams;
  const list = journal(query, options);
  return Response.json({
    ...base, status: "unavailable",
    unavailable: { code: options.code ?? "no_covering_dataset", message: MESSAGE, refusal_code: null },
    window: { from_bar_ms: ts(0), to_bar_ms: ts(BARS - 1), paper_ticks: options.ticks ?? BARS },
    dataset: null, replay: null, counts: null, bar_count: null, bars: [], bars_omitted: null,
    ...(options.withheld ? { journal_withheld: options.withheld }
      : { journal_refusals: options.list ? options.list(list) : list }),
  });
}

/** A comparison's `comparison.refusals` for the read's `refusal_*` fields: one replay block, on bar 1. */
function blocks(query: URLSearchParams) {
  const filter = { source: query.get("refusal_source"), signal: query.get("refusal_signal"), code: query.get("refusal_code") };
  const items = [{ index: 1, bar_ts: ts(1), class: "match", source: "replay", ...HOLDS[25] }].filter(item =>
    (filter.source ?? item.source) === item.source && (filter.signal ?? item.signal) === item.signal &&
    (filter.code ?? item.code) === item.code).map(({ bar: _bar, ...item }) => item);
  return {
    version: "1", total: 1, bars: 1,
    facets: { source: { paper: 0, replay: 1 }, signal: { entry: 0, exit: 1 }, code: { exits_pending: 1 } },
    filter, matching: items.length, page: { start: 0, limit: 20, previous: null, next: null }, items,
    journal: { lines: 0, files: 0 },
  };
}

/** A paged comparison of the same run once its candles arrived: two bars, the first page holding one. */
function compared(url: string) {
  const query = new URL(url, "http://localhost").searchParams;
  const start = query.get("start") === "1" ? 1 : 0;
  const row = (index: number) => ({
    bar_ts: ts(index), class: "match", side: null, reason_code: "same_decision", reason: "Reason " + index, gate: null,
    paper: {
      signal: "flat", position: "flat", action: "none", stops: [], fill: null, modeled_px: null,
      reconcile_blocked: false, journal_ms: ts(index) + HOUR, stop_change: null,
    },
    replay: { signal: "flat", position: "flat", action: "none", held_by: null, stop: null, fill: null },
    fill_comparisons: [], attribution: { data: "paired", decision: "same" },
    input: { open: "1", high: "2", low: "0.5", close: "1.5", volume: "3" }, markers: [],
  });
  return Response.json({
    ...base, status: "compared",
    window: { from_bar_ms: ts(0), to_bar_ms: ts(1), paper_ticks: 2 },
    replay: { pack_sha256: PACK, data_manifest_sha256: DATA },
    counts: { match: 2 }, bar_count: 2, bars: [row(start)],
    comparison: {
      version: "1", run_sha256: RUN, first_divergence: null, first_unknown: null,
      rules: { timeframe: "1h", entry: null, exit: null, risk: { stop: null }, indicators: {} },
      attribution: { coverage: { status: "observed", unobserved_rows: 0, missing_both: 0, first_missing_both_ms: null } },
      page: { start, limit: 1, previous: start ? 0 : null, next: start ? null : 1 },
      refusals: blocks(query),
    },
  });
}

const said = () => screen.getByRole("status").textContent;
const fields = (url: string) => Object.fromEntries(new URL(url, "http://localhost").searchParams);
const reads = () => vi.mocked(fetch).mock.calls.map(([url]) => String(url));

function serve(read: (url: string) => Response | Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => read(url)));
}

async function open() {
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="sample" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  return screen.findByRole("region", { name: "Paper journal blocks" });
}

it("lists the blocks the paper journal recorded under the missing-data notice, and compares nothing", async () => {
  serve(url => unavailable(url));
  const region = await open();
  // The notice stays as it was, and the panel says it.
  expect(screen.getByText(NOTICE, { selector: "p[tabindex]" })).toBeDefined();
  await waitFor(() => expect(said()).toBe(NOTICE));
  within(region).getByRole("heading", { name: "Blocked entries and exits in the paper journal" });
  within(region).getByText(LABEL);
  within(region).getByText(/^No replay ran, so nothing here is compared\./);
  expect(region.textContent).toContain("2 bars are unknown: another run may have recorded them, or their records "
    + "cannot be read. Blocks on them are not listed.");
  expect(region.textContent).toContain("26 blocks on 26 bars, of the 40 bars this run recorded since it was armed. "
    + "Times are UTC.");
  within(region).getByText("Showing blocks 1–20 of 26.");
  const items = within(within(region).getByRole("list", { name: "Blocks on this page" })).getAllByRole("listitem");
  expect(items).toHaveLength(20);
  within(items[0]).getByText("Paper · Entry · entries paused");
  within(items[0]).getByText(PAUSED);
  const time = plainTime(ts(0), { timeZone: "UTC" });
  expect(items[0].querySelector(".kbot-refusals__meta")?.textContent).toBe("Candle opened " + time.text + " UTC");
  expect(items[0].querySelector("time")?.getAttribute("dateTime")).toBe(new Date(ts(0)).toISOString());
  // Paper's own records only: no source to choose, no bar counted or opened, nothing matched or different.
  expect(within(region).queryByLabelText("Source")).toBeNull();
  expect(within(within(region).getByLabelText("Decision")).getAllByRole("option").map(node => node.textContent))
    .toEqual(["Entries and exits", "Entries (25)", "Exits (1)"]);
  expect(within(within(region).getByLabelText("Reason")).getAllByRole("option").map(node => node.textContent))
    .toEqual(["All reasons", "Entries paused (25)", "Exits pending (1)"]);
  expect(screen.queryByRole("button", { name: /Open bar/ })).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByRole("region", { name: "Paper and replay" })).toBeNull();
  expect(region.textContent).not.toMatch(/Counted as|Bar \d|match|Same decision|differ/);
  expect(reads()).toHaveLength(1);
  expect(fields(reads()[0])).toEqual({ venue: "coinbase", pair: "ETH-USD", start: "first", limit: "25" });
});

it("filters and pages the journal's blocks, one small read each, saying the range or moving focus", async () => {
  serve(url => unavailable(url));
  const region = await open();
  const decision = within(region).getByLabelText("Decision");
  act(() => decision.focus());
  fireEvent.change(decision, { target: { value: "exit" } });
  within(region).getByText("Reading the blocks…");
  const item = await within(region).findByRole("listitem");
  within(item).getByText("Paper · Exit · exits pending");
  within(item).getByText(PENDING);
  expect(fields(reads().at(-1)!)).toEqual({
    venue: "coinbase", pair: "ETH-USD", start: "0", limit: "1", refusal_signal: "exit",
  });
  await waitFor(() => expect(said()).toBe("Showing blocks 1–1 of 1 matching, of 26."));
  expect(document.activeElement).toBe(decision);

  fireEvent.change(decision, { target: { value: "" } });
  await within(region).findByText("Showing blocks 1–20 of 26.");
  fireEvent.click(within(region).getByRole("button", { name: "Later blocks" }));
  const line = await within(region).findByText("Showing blocks 21–26 of 26.");
  expect(document.activeElement).toBe(line);
  expect(fields(reads().at(-1)!)).toMatchObject({ start: "0", limit: "1", refusal_start: "20" });
});

it.each([
  ["its candles arrived", (url: string) => compared(url)],
  ["a new tick arrived", (url: string) => unavailable(url, { ticks: BARS + 1 })],
  ["the strategy started again", (url: string) => unavailable(url, { run: "d".repeat(64) })],
  ["a block's evidence changed", (url: string) => unavailable(url, { holds: HOLDS.slice(1) })],
  ["one more bar became unknown", (url: string) => unavailable(url, { unknown: 3 })],
  // The same number of blocks on the same bars, one of them held for another reason.
  ["a block's reason changed", (url: string) => unavailable(url, {
    holds: [{ ...HOLDS[0], code: "daily_loss_limit", rule: "daily_loss_limit", text: "Daily loss." }, ...HOLDS.slice(1)],
  })],
])("never shows a later read of the list once %s", async (_name, later) => {
  serve(url => unavailable(url));
  const region = await open();
  serve(later);
  fireEvent.change(within(region).getByLabelText("Reason"), { target: { value: "exits_pending" } });
  expect((await within(region).findByRole("alert")).textContent).toBe(CHANGED);
  expect(within(region).queryByRole("listitem")).toBeNull();
});

it.each([
  ["names a comparison index", (list: Record<string, unknown>) =>
    ({ ...list, items: (list.items as object[]).map((item, index) => ({ ...item, index })) })],
  ["holds a replay block", (list: Record<string, unknown>) =>
    ({ ...list, items: (list.items as object[]).map(item => ({ ...item, source: "replay" })) })],
  ["names no run", (list: Record<string, unknown>) => ({ ...list, run_sha256: undefined })],
])("does not read a list that %s as the journal's", async (_name, change) => {
  serve(url => unavailable(url, { list: change }));
  const region = await open();
  expect(within(region).getByRole("alert").textContent).toBe(CANNOT);
  expect(within(region).queryByRole("listitem")).toBeNull();
  screen.getByText(NOTICE, { selector: "p[tabindex]" });
});

it("says what it read when no block was recorded, and when part of the journal could not be read", async () => {
  serve(url => unavailable(url, { holds: [], unknown: 0, lines: 1 }));
  const region = await open();
  expect(region.textContent).toContain("No blocks were recorded on this run's 40 bars.");
  expect(region.textContent).toContain("Part of the journal could not be read (1 line), so this list may be missing "
    + "blocks.");
  expect(within(region).queryByLabelText("Decision")).toBeNull();
  cleanup();
  serve(url => unavailable(url, { holds: [], unknown: 1 }));
  const again = await open();
  expect(again.textContent).toContain("1 bar is unknown: another run may have recorded it, or its record cannot be "
    + "read. Blocks on it are not listed.");
  expect(again.textContent).toContain("No blocks were recorded on the bars that could be read.");
});

it.each([
  ["holdout_locked", "The paper journal's blocks are not listed: this strategy's locked holdout covers part of this run."],
  ["holdout_unreadable", "The paper journal's blocks are not listed: this strategy's holdout record cannot be read."],
])("says in one sentence why the journal's blocks are hidden (%s)", async (withheld, sentence) => {
  serve(url => unavailable(url, { withheld }));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="sample" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  const notice = await screen.findByText(NOTICE, { selector: "p[tabindex]" });
  expect(notice.nextElementSibling?.textContent).toBe(sentence);
  expect(screen.queryByRole("region", { name: "Paper journal blocks" })).toBeNull();
  expect(screen.queryByText(/Blocked entries and exits/)).toBeNull();
});

it("keeps every other reason's notice as it was, with no journal list", async () => {
  serve(url => unavailable(url, { code: "holdout_locked" }));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="sample" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByText(NOTICE, { selector: "p[tabindex]" });
  expect(screen.queryByRole("region", { name: "Paper journal blocks" })).toBeNull();
  expect(screen.queryByText(/Blocked entries and exits/)).toBeNull();
});

it("never opens a comparison's saved link as the journal's list", async () => {
  window.history.replaceState(null, "", "#paper-coinbase-ETH-USD-0-" + ts(0) + "-" + PACK + "-" + DATA + "-" + RUN
    + "-Journal");
  window.dispatchEvent(new PopStateEvent("popstate"));
  serve(url => unavailable(url));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="sample" />);
  await screen.findByText(NOTICE, { selector: "p[tabindex]" });
  expect(fields(reads()[0])).toMatchObject({ start: "0" });
  expect(screen.queryByRole("region", { name: "Paper journal blocks" })).toBeNull();
});

it("never shows the journal's list in place of a comparison's next page", async () => {
  serve(url => compared(url));
  render(<ReplayComparePanel venue="coinbase" pair="ETH-USD" pack="sample" />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 0 · Same decision" });
  // The candles are gone by the time the next page is read.
  serve(url => unavailable(url));
  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));
  await screen.findByText(NOTICE, { selector: "p[tabindex]" });
  expect(screen.queryByRole("region", { name: "Paper journal blocks" })).toBeNull();
  // Why different? opened again reads the run afresh, and lists what its journal recorded.
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  expect(await screen.findByRole("region", { name: "Paper journal blocks" })).toBeDefined();
});
