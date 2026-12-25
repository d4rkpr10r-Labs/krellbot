// The viewer is in Auckland, so a time in UTC never reads like this browser's own.
process.env.TZ = "Pacific/Auckland";

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ReplayComparePanel } from "./ReplayComparePanel";

const market = { venue: "coinbase", pair: "ETH-USD", pack: "sample" };
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
  window.dispatchEvent(new PopStateEvent("popstate"));
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const TOTAL = 40;
const FIRST = 2;
const ts = (index: number) => T0 + index * HOUR;
const PAUSED = "New buys were paused (Pause new buys, or the hold after Close position).";
const LOSS = "The daily loss limit held new entries.";
const STOP_BAR = "The replay takes no new entry on the bar its stop fills.";
const UNKNOWN = "This version of Krellbot does not know this code, so it cannot say which rule held the decision.";
const classOf = (index: number) =>
  index === 30 || index === 35 ? "decision_differs" : index >= 2 && index <= 23 ? "signal_gated" : "match";

type Hold = { index: number; source: string; signal: string; code: string; rule: string; text: string };
// Paper's new buys were paused on bars 2 to 23. On bar 30 each run held its entry by its own rule. On bar 35 paper
// held an exit by a code from another version of Krellbot.
const HOLDS: Hold[] = [
  ...Array.from({ length: 22 }, (_, offset) =>
    ({ index: offset + 2, source: "paper", signal: "entry", code: "entries_paused", rule: "entries_paused", text: PAUSED })),
  { index: 30, source: "paper", signal: "entry", code: "daily_loss_limit", rule: "daily_loss", text: LOSS },
  { index: 30, source: "replay", signal: "entry", code: "stop_bar", rule: "stop_bar", text: STOP_BAR },
  { index: 35, source: "paper", signal: "exit", code: "unknown", rule: "intent_refused", text: UNKNOWN },
];

type Options = { holds?: Hold[]; journal?: { lines: number; files: number }; manifest?: string; listed?: boolean };

/** `comparison.refusals` as the engine serves it for the read's `refusal_*` fields: 20 blocks a page. */
function refusals(query: URLSearchParams, holds: Hold[], journal: { lines: number; files: number }) {
  const filter = { source: query.get("refusal_source"), signal: query.get("refusal_signal"), code: query.get("refusal_code") };
  const matching = holds.filter(hold => (filter.source ?? hold.source) === hold.source &&
    (filter.signal ?? hold.signal) === hold.signal && (filter.code ?? hold.code) === hold.code);
  const start = Math.min(matching.length, Number(query.get("refusal_start") ?? 0));
  const count = (key: "source" | "signal" | "code", values: string[]) =>
    Object.fromEntries(values.map(value => [value, holds.filter(hold => hold[key] === value).length]));
  return {
    version: "1",
    total: holds.length,
    bars: new Set(holds.map(hold => hold.index)).size,
    facets: {
      source: count("source", ["paper", "replay"]),
      signal: count("signal", ["entry", "exit"]),
      code: count("code", [...new Set(holds.map(hold => hold.code))].sort()),
    },
    filter,
    matching: matching.length,
    page: { start, limit: 20, previous: start ? Math.max(0, start - 20) : null, next: start + 20 < matching.length ? start + 20 : null },
    items: matching.slice(start, start + 20).map(hold => ({ ...hold, bar_ts: ts(hold.index), class: classOf(hold.index) })),
    journal,
  };
}

function row(index: number) {
  const cls = classOf(index);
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
    markers: [],
  };
}

/** A paged answer of `GET /api/v1/paper/replay-compare`, with the blocks of the whole interval. */
function answer(url: string, { holds = HOLDS, journal = { lines: 0, files: 0 }, manifest, listed = true }: Options = {}) {
  const query = new URL(url, "http://localhost").searchParams;
  const limit = Number(query.get("limit"));
  const start = query.get("start") === "first"
    ? Math.min(TOTAL - limit, Math.max(0, FIRST - Math.floor(limit / 2)))
    : Math.min(TOTAL, Number(query.get("start")));
  return Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample", status: "compared",
    label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
      + "not live results and not market performance.",
    window: { from_bar_ms: ts(0), to_bar_ms: ts(TOTAL - 1), paper_ticks: TOTAL },
    replay: { pack_sha256: "a".repeat(64), data_manifest_sha256: manifest ?? "b".repeat(64) },
    research_run: null,
    counts: { match: 16, signal_gated: 22, decision_differs: 2 },
    bar_count: TOTAL,
    model_differences: [],
    bars: Array.from({ length: TOTAL }, (_, index) => row(index)).slice(start, start + limit),
    comparison: {
      version: "1",
      first_divergence: { index: FIRST, bar_ts: ts(FIRST), class: "signal_gated", reason_code: "signal_gated" },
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
      ...(listed ? { refusals: refusals(query, holds, journal) } : {}),
    },
  });
}

const said = () => screen.getByRole("status").textContent;
const fields = (url: string) => Object.fromEntries(new URL(url, "http://localhost").searchParams);

/** Opens Why different?, then the list of blocks under the bars. */
async function openBlocks(read: (url: string, init?: RequestInit) => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(read));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 2 · A gate held the signal" });
  const blocks = screen.getByText(/^Blocked entries and exits/).closest("details")!;
  fireEvent.click(within(blocks).getByText(/^Blocked entries and exits/));
  // The details element says it opened in a task of its own, as a browser does.
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
  expect(blocks.open).toBe(true);
  return blocks;
}

const reads = () => vi.mocked(fetch).mock.calls.map(([url]) => String(url));

it("lists every block of the interval with its rule, input bar and UTC time, from the comparison's own read", async () => {
  const blocks = await openBlocks(async url => answer(url));

  expect(reads()).toHaveLength(1);
  expect(within(blocks).getByText("Blocked entries and exits · 25")).toBeDefined();
  expect(blocks.textContent).toContain("25 blocks on 24 bars, across all 40 compared bars. List times are UTC; "
    + "the markers and bars above use this browser's time zone.");
  expect(within(blocks).getByText("Showing blocks 1–20 of 25.")).toBeDefined();
  const items = within(blocks).getAllByRole("listitem");
  expect(items).toHaveLength(20);
  within(items[0]).getByText("Paper · Entry · entries paused");
  within(items[0]).getByText(PAUSED);
  // Bar 2's candle opened at 1:00 AM UTC on March 2, which is 2:00 PM in Auckland.
  const time = plainTime(ts(2), { timeZone: "UTC" });
  expect(time.text).toMatch(/^Mar 2, (2026, )?1:00 AM$/);
  expect(plainTime(ts(2)).text).toMatch(/^Mar 2, (2026, )?2:00 PM$/);
  expect(within(items[0]).getByText(/^Bar 2 · /).textContent)
    .toBe("Bar 2 · Candle opened " + time.text + " UTC · Counted as: A gate held the signal");
  expect(items[0].querySelector("time")?.getAttribute("dateTime")).toBe(new Date(ts(2)).toISOString());
  expect(within(items[0]).getByRole("button", { name: "Open bar 2 · Paper entry" }).textContent).toBe("Open bar 2");
  // Every filter is labelled and counts what it would show.
  expect(within(within(blocks).getByLabelText("Source")).getAllByRole("option").map(node => node.textContent))
    .toEqual(["Paper and replay", "Paper (24)", "Replay (1)"]);
  expect(within(within(blocks).getByLabelText("Decision")).getAllByRole("option").map(node => node.textContent))
    .toEqual(["Entries and exits", "Entries (24)", "Exits (1)"]);
  expect(within(within(blocks).getByLabelText("Reason")).getAllByRole("option").map(node => node.textContent))
    .toEqual(["All reasons", "Daily loss limit (1)", "Entries paused (22)", "Stop bar (1)", "Unknown code (1)"]);
});

it("filters by source, decision and reason, reading only the list again and saying what it shows", async () => {
  const blocks = await openBlocks(async url => answer(url));
  const reason = within(blocks).getByLabelText("Reason");
  act(() => reason.focus());

  fireEvent.change(reason, { target: { value: "unknown" } });
  within(blocks).getByText("Reading the blocks…");
  // The bars stay as they were: only the list is read again.
  screen.getByRole("heading", { name: "Bar 2 · A gate held the signal" });
  const item = await within(blocks).findByRole("listitem");
  within(item).getByText("Paper · Exit · unknown code");
  within(item).getByText(UNKNOWN);
  expect(fields(reads().at(-1)!)).toEqual({
    venue: "coinbase", pair: "ETH-USD", start: "0", limit: "1", refusal_code: "unknown",
  });
  await waitFor(() => expect(said()).toBe("Showing blocks 1–1 of 1 matching, of 25."));
  expect(document.activeElement).toBe(reason);

  fireEvent.change(within(blocks).getByLabelText("Source"), { target: { value: "replay" } });
  await within(blocks).findByText("No blocks match these filters.");
  expect(fields(reads().at(-1)!)).toMatchObject({ refusal_source: "replay", refusal_code: "unknown" });

  fireEvent.change(reason, { target: { value: "" } });
  fireEvent.change(within(blocks).getByLabelText("Decision"), { target: { value: "entry" } });
  const held = await within(blocks).findByRole("listitem");
  within(held).getByText("Replay · Entry · stop bar");
  within(held).getByText("Bar 30 · Candle opened", { exact: false });
  expect(fields(reads().at(-1)!)).toEqual({
    venue: "coinbase", pair: "ETH-USD", start: "0", limit: "1", refusal_source: "replay", refusal_signal: "entry",
  });
});

it("never shows a late answer after the filter changed again", async () => {
  const pending: Array<{ signal: AbortSignal; resolve: () => void }> = [];
  const blocks = await openBlocks((url, init) => {
    if (!url.includes("refusal_")) return Promise.resolve(answer(url));
    return new Promise<Response>(resolve => pending.push({ signal: init!.signal!, resolve: () => resolve(answer(url)) }));
  });
  const reason = within(blocks).getByLabelText("Reason");

  fireEvent.change(reason, { target: { value: "stop_bar" } });
  fireEvent.change(reason, { target: { value: "daily_loss_limit" } });
  expect(pending).toHaveLength(2);
  expect(pending[0].signal.aborted).toBe(true);
  await act(async () => pending[1].resolve());
  await within(blocks).findByText("Paper · Entry · daily loss limit");
  await act(async () => pending[0].resolve());

  expect(within(blocks).queryByText("Replay · Entry · stop bar")).toBeNull();
  expect(within(blocks).getAllByRole("listitem")).toHaveLength(1);
});

it("pages through the blocks and moves focus to the page it shows", async () => {
  const blocks = await openBlocks(async url => answer(url));

  fireEvent.click(within(blocks).getByRole("button", { name: "Later blocks" }));
  const line = await within(blocks).findByText("Showing blocks 21–25 of 25.");
  expect(document.activeElement).toBe(line);
  expect(fields(reads().at(-1)!)).toMatchObject({ limit: "1", refusal_start: "20" });
  expect(within(blocks).getAllByRole("listitem").map(node => within(node).getByRole("button").textContent))
    .toEqual(["Open bar 22", "Open bar 23", "Open bar 30", "Open bar 30", "Open bar 35"]);
  expect(within(blocks).queryByRole("button", { name: "Later blocks" })).toBeNull();

  // The first page is the comparison's own: shown again without another read.
  const count = reads().length;
  fireEvent.click(within(blocks).getByRole("button", { name: "Earlier blocks" }));
  expect(document.activeElement).toBe(within(blocks).getByText("Showing blocks 1–20 of 25."));
  expect(reads()).toHaveLength(count);
});

it("starts the list again from its first block when a filter changes on a later page", async () => {
  const blocks = await openBlocks(async url => answer(url));
  fireEvent.click(within(blocks).getByRole("button", { name: "Later blocks" }));
  await within(blocks).findByText("Showing blocks 21–25 of 25.");

  fireEvent.change(within(blocks).getByLabelText("Source"), { target: { value: "paper" } });

  await within(blocks).findByText("Showing blocks 1–20 of 24 matching, of 25.");
  expect(fields(reads().at(-1)!)).toEqual({
    venue: "coinbase", pair: "ETH-USD", start: "0", limit: "1", refusal_source: "paper",
  });
});

it("keeps a chosen reason a later read no longer counts, at zero", async () => {
  let holds = HOLDS;
  const blocks = await openBlocks(async url => answer(url, { holds }));
  fireEvent.change(within(blocks).getByLabelText("Reason"), { target: { value: "stop_bar" } });
  await within(blocks).findByText("Replay · Entry · stop bar");

  // The bars' next page reads the list again with its filter, and the stop bar's block is gone from the evidence.
  holds = HOLDS.filter(hold => hold.code !== "stop_bar");
  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));
  await screen.findByRole("heading", { name: "Bar 25 · Same decision" });

  const kept = screen.getByText(/^Blocked entries and exits/).closest("details")!;
  const reason = within(kept).getByLabelText("Reason") as HTMLSelectElement;
  expect(reason.value).toBe("stop_bar");
  expect(within(reason).getAllByRole("option").map(node => node.textContent))
    .toEqual(["All reasons", "Daily loss limit (1)", "Entries paused (22)", "Unknown code (1)", "Stop bar (0)"]);
  within(kept).getByText("No blocks match these filters.");
});

it("names codes kept as journal keys in plain words, and gives two blocks on one bar two names", async () => {
  const held = (index: number, source: string, signal: string, code: string) =>
    ({ index, source, signal, code, rule: code, text: "Held." });
  const blocks = await openBlocks(async url => answer(url, { holds: [
    held(3, "paper", "exit", "exits_held_by"), held(4, "paper", "entry", "entries_blocked"),
    held(5, "paper", "entry", "reconcile_blocked"), held(30, "paper", "entry", "daily_loss_limit"),
    held(30, "replay", "entry", "stop_bar"),
  ] }));

  expect(within(blocks).getAllByRole("listitem").map(node => node.querySelector("strong")?.textContent)).toEqual([
    "Paper · Exit · unlinked sale", "Paper · Entry · license gate", "Paper · Entry · unresolved orders",
    "Paper · Entry · daily loss limit", "Replay · Entry · stop bar",
  ]);
  expect(within(within(blocks).getByLabelText("Reason")).getAllByRole("option").map(node => node.textContent))
    .toEqual(["All reasons", "Daily loss limit (1)", "License gate (1)", "Unlinked sale (1)", "Unresolved orders (1)",
      "Stop bar (1)"]);
  expect(within(blocks).getAllByRole("button", { name: /^Open bar 30/ }).map(node => node.getAttribute("aria-label")))
    .toEqual(["Open bar 30 · Paper entry", "Open bar 30 · Replay entry"]);
});

it("opens a block's bar on this page, or a page that starts at it, and keeps the list until Why different? closes", async () => {
  const blocks = await openBlocks(async url => answer(url));

  // Bar 5 is on this page: selected without a read, and focus follows to its evidence.
  fireEvent.click(within(blocks).getByRole("button", { name: "Open bar 5 · Paper entry" }));
  expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Bar 5 · A gate held the signal" }));
  expect(reads()).toHaveLength(1);

  // Bar 30 is not: its page opens with the list's filter, which the new page's own read carries.
  fireEvent.change(within(blocks).getByLabelText("Reason"), { target: { value: "daily_loss_limit" } });
  fireEvent.click(await within(blocks).findByRole("button", { name: "Open bar 30 · Paper entry" }));
  const opened = await screen.findByRole("heading", { name: "Bar 30 · Decisions differ" });
  expect(document.activeElement).toBe(opened);
  expect(fields(reads().at(-1)!)).toEqual({
    venue: "coinbase", pair: "ETH-USD", start: "30", limit: "25", refusal_code: "daily_loss_limit",
  });
  const kept = screen.getByText(/^Blocked entries and exits/).closest("details")!;
  expect(kept.open).toBe(true);
  expect((within(kept).getByLabelText("Reason") as HTMLSelectElement).value).toBe("daily_loss_limit");
  within(within(kept).getByRole("listitem")).getByText("Paper · Entry · daily loss limit");

  // Closing the comparison forgets the list: it opens again whole, and closed.
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 2 · A gate held the signal" });
  expect(reads().at(-1)).not.toContain("refusal_");
  const fresh = screen.getByText(/^Blocked entries and exits/).closest("details")!;
  expect(fresh.open).toBe(false);
  expect((within(fresh).getByLabelText("Reason") as HTMLSelectElement).value).toBe("");
});

it("says when nothing was blocked, and when part of the journal could not be read", async () => {
  const blocks = await openBlocks(async url => answer(url, { holds: [], journal: { lines: 2, files: 1 } }));

  within(blocks).getByText("Blocked entries and exits · 0");
  within(blocks).getByText("No blocks were recorded on the compared bars.");
  expect(blocks.textContent).toContain(
    "Part of the journal could not be read (2 lines and 1 file), so this list may be missing blocks.");
  expect(within(blocks).queryByRole("combobox")).toBeNull();
  expect(within(blocks).queryByRole("list")).toBeNull();
});

it("reads a list on other evidence as changed, and a failed read as unavailable", async () => {
  let manifest: string | undefined;
  let fail = false;
  const blocks = await openBlocks(async url => (fail ? new Response("{}", { status: 500 }) : answer(url, { manifest })));

  manifest = "c".repeat(64);
  fireEvent.change(within(blocks).getByLabelText("Source"), { target: { value: "replay" } });
  expect((await within(blocks).findByRole("alert")).textContent).toBe("The evidence changed. Close and reopen the comparison.");
  expect(within(blocks).queryByRole("listitem")).toBeNull();

  fail = true;
  fireEvent.change(within(blocks).getByLabelText("Source"), { target: { value: "paper" } });
  await waitFor(() => expect(within(blocks).getByRole("alert").textContent)
    .toBe("Blocks unavailable. The data source is unavailable. Try again shortly."));
});

it("shows no list, and reads nothing more, when the comparison carries none", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => answer(url, { listed: false })));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 2 · A gate held the signal" });

  expect(screen.queryByText(/^Blocked entries and exits/)).toBeNull();
  expect(reads()).toHaveLength(1);
});
