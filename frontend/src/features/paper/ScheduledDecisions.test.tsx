// The viewer is in Auckland, so a time in UTC never reads like this browser's own.
process.env.TZ = "Pacific/Auckland";

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

const market = { venue: "kraken", pair: "SUIUSD", pack: "scheduled-sui" };
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const MESSAGE = "A replay comparison is not available for a scheduled (recurring-buy) plan.";
const LABEL = "This run's own paper records, simulated on this machine: not live results and not market performance.";
const FROZEN = "New buys were frozen (the kill switch, or a loss limit that engages it), so the plan bought nothing.";
const MISMATCH = "The waiting limit buy on record is not the one the plan places, so it was cancelled.";
const NO_RECEIPT = "This tick recorded no schedule receipt, so what the plan did on this bar is unknown.";
const PROFIT = "A profit target was reached, so the plan sold part or all of what the run held.";
const CHANGED = "The evidence changed. Close and reopen the comparison.";
const CANNOT_VERIFY = "Cannot verify this comparison. Refresh the run and try again.";

type Row = { outcome: string; code: string; text: string };
// Thirty bars: buys, a profit sale on bar 25, a freeze from bar 26, a limit the plan did not place on bar 28 and an
// unreadable bar 29.
const ROWS: Row[] = Array.from({ length: 30 }, (_, index) =>
  index >= 26 && index < 28 ? { outcome: "blocked", code: "frozen", text: FROZEN }
    : index === 28 ? { outcome: "blocked", code: "limit_mismatch", text: MISMATCH }
      : index === 29 ? { outcome: "unknown", code: "unknown", text: NO_RECEIPT }
        : index === 25 ? { outcome: "sold", code: "take_profit", text: PROFIT }
          : { outcome: "bought", code: "filled", text: "The scheduled buy filled." });

function bar(index: number) {
  const row = ROWS[index];
  const known = row.code !== "unknown";
  const bought = row.outcome === "bought";
  return {
    index, bar_ts: T0 + index * HOUR, ...row,
    bought: known ? (bought ? "2.490" : "0") : null, sold: known ? (row.outcome === "sold" ? "1.5" : "0") : null,
    stop_sold: known ? "0" : null, spent: known ? (bought ? "24.99000" : "0") : null, allocated: known ? "50" : null,
    cap: known ? "60" : null, missed_slots: known ? (index === 27 ? 2 : 0) : null,
    limit_expires_ms: index === 28 ? T0 + 30 * HOUR : null,
  };
}

/** The engine's `scheduled` for a read's `refusal_code` and `start`: 25 bars a page, centred on the first block. */
function schedule(query: URLSearchParams, evidence: string) {
  const code = query.get("refusal_code");
  const matching = ROWS.map((_, index) => index).filter(index => (code ?? ROWS[index].code) === ROWS[index].code);
  const focus = matching.findIndex(index => ROWS[index].outcome === "blocked");
  const asked = query.get("start");
  const start = asked !== "first" ? Math.min(matching.length, Number(asked))
    : focus >= 0 ? Math.min(Math.max(0, matching.length - 25), Math.max(0, focus - 12)) : Math.max(0, matching.length - 25);
  const codes: Record<string, number> = {};
  for (const row of ROWS) codes[row.code] = (codes[row.code] ?? 0) + 1;
  return {
    version: "1", label: LABEL, evidence, bar_count: ROWS.length,
    counts: { bought: 25, sold: 1, waited: 0, blocked: 3, unknown: 1 }, codes, filter: { code }, matching: matching.length,
    first_blocked: focus >= 0 ? { index: matching[focus], bar_ts: T0 + matching[focus] * HOUR, code: ROWS[matching[focus]].code } : null,
    page: { start, limit: 25, previous: start ? Math.max(0, start - 25) : null, next: start + 25 < matching.length ? start + 25 : null },
    bars: matching.slice(start, start + 25).map(bar),
    journal: { lines: 1, files: 0 },
  };
}

type Change = (answer: any) => void;

/** Serves the comparison: `first` changes the panel's own read, `later` every read after it. */
function serve({ first, later, link = false }: { first?: Change; later?: Change; link?: boolean } = {}) {
  if (link) {
    // A link to a replay bar's evidence, as an earlier comparison of this market gave one.
    const bar = "3-" + (T0 + 3 * HOUR) + "-" + "c".repeat(64) + "-" + "d".repeat(64) + "-Journal";
    window.history.replaceState(null, "", "/?view=workstation#paper-kraken-SUIUSD-" + bar);
  }
  const fetch = vi.fn(async (input: string) => {
    const query = new URLSearchParams(input.split("?")[1]);
    const answer = {
      schema_version: "1", mode: "paper", venue: market.venue, pair: market.pair, pack_id: market.pack,
      label: "Paper evidence beside a backtest replay.", status: "unavailable",
      unavailable: { code: "scheduled_plan", message: MESSAGE, refusal_code: null },
      window: { from_bar_ms: T0, to_bar_ms: T0 + 29 * HOUR, paper_ticks: 30 }, replay: null, bars: [],
      scheduled: schedule(query, "a".repeat(64)),
    };
    (fetch.mock.calls.length === 1 ? first : later)?.(answer);
    return Response.json(answer);
  });
  vi.stubGlobal("fetch", fetch);
  render(<ReplayComparePanel {...market} />);
  // A link opens the comparison itself.
  if (!link) fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  return fetch;
}

const asked = (fetch: ReturnType<typeof serve>, call: number) =>
  new URLSearchParams(String(fetch.mock.calls[call][0]).split("?")[1]);
const view = () => within(screen.getByRole("region", { name: "Scheduled buys" }));
const list = () => view().getByRole("list", { name: "Bars on this page" });

it("says no replay is compared and lists what the schedule did on each bar, with each block's rule", async () => {
  const fetch = serve();
  expect(await screen.findByRole("heading", { name: "Scheduled buys, bar by bar" })).toBeTruthy();
  expect(view().getByText(MESSAGE)).toBeTruthy();
  expect(view().getByText(LABEL)).toBeTruthy();
  expect(screen.getByText(/30 bars evaluated since this run was armed: 25 bought, 1 sold, 0 waited, 3 blocked, 1 unknown\./))
    .toBeTruthy();
  expect(screen.getByText(/Part of the journal could not be read \(1 line\)/)).toBeTruthy();
  // The first page is centred on the first block: bars 5 to 29.
  expect(view().getByText("Showing bars 6–30 of 30.")).toBeTruthy();
  const items = within(list()).getAllByRole("listitem");
  expect(items[0].textContent).toContain("Bar 5 · Bought · Filled");
  expect(items[0].textContent).toContain("Bought 2.490 · Spent 24.99000 · Plan budget used 50 of 60");
  expect(items[20].textContent).toContain("Bar 25 · Sold · Take profit");
  expect(items[20].textContent).toContain("Sold 1.5 · Plan budget used");
  expect(items[20].textContent).not.toContain("Spent");
  const frozen = items[21];
  expect(frozen.getAttribute("data-outcome")).toBe("blocked");
  expect(frozen.textContent).toContain("Bar 26 · Blocked · Frozen");
  expect(frozen.textContent).toContain(FROZEN);
  expect(frozen.textContent).toContain("Plan budget used 50 of 60");
  expect(items[22].textContent).toContain("Scheduled buys missed before this bar 2");
  // A code with no words of its own on this screen still shows the rule the engine gives it.
  expect(items[23].textContent).toContain("Bar 28 · Blocked · Limit mismatch");
  expect(items[23].textContent).toContain(MISMATCH);
  expect(items[23].textContent).toContain("Limit buy's last bar");
  expect([...items[23].querySelectorAll("time")].map(time => time.getAttribute("dateTime")))
    .toEqual([new Date(T0 + 28 * HOUR).toISOString(), new Date(T0 + 30 * HOUR).toISOString()]);
  // A record that cannot be read is unknown, never a code, and has no amounts.
  expect(items[24].textContent).toContain("Bar 29 · Unknown · Unknown");
  expect(items[24].textContent).not.toContain("budget");
  expect(within(items[21]).getByText(/UTC$/).getAttribute("dateTime")).toBe(new Date(T0 + 26 * HOUR).toISOString());
  expect(screen.queryByText(/Same decision|First difference|Rerun/)).toBeNull();
  expect(asked(fetch, 0).get("start")).toBe("first");
  expect(asked(fetch, 0).get("refusal_code")).toBeNull();
  await waitFor(() => expect(document.querySelector(".kbot-replay-compare__said")?.textContent).toBe(MESSAGE));
});

it("filters by reason with one read of the same evidence, and pages from the first block", async () => {
  const fetch = serve();
  const reason = await screen.findByRole("combobox", { name: "Reason" });
  expect(within(reason).getByRole("option", { name: "Frozen (2)" })).toBeTruthy();
  expect(within(reason).getByRole("option", { name: "Unknown (1)" })).toBeTruthy();
  fireEvent.change(reason, { target: { value: "frozen" } });
  expect(await view().findByText("Showing bars 1–2 of 2 with this reason, of 30.")).toBeTruthy();
  expect(asked(fetch, 1).get("refusal_code")).toBe("frozen");
  expect(asked(fetch, 1).get("start")).toBe("first");
  expect(within(list()).getAllByRole("listitem").map(item => item.textContent?.slice(0, 6))).toEqual(["Bar 26", "Bar 27"]);
  await waitFor(() => expect(document.querySelector(".kbot-replay-compare__said")?.textContent)
    .toBe("Showing bars 1–2 of 2 with this reason, of 30."));
  fireEvent.change(reason, { target: { value: "" } });
  fireEvent.click(await screen.findByRole("button", { name: "Earlier bars" }));
  const range = await view().findByText("Showing bars 1–25 of 30.");
  expect(document.activeElement).toBe(range);
  expect(asked(fetch, 2).get("start")).toBe("0");
  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));
  expect(await view().findByText("Showing bars 26–30 of 30.")).toBeTruthy();
  expect(asked(fetch, 3).get("start")).toBe("25");
  fireEvent.click(screen.getByRole("button", { name: "First block" }));
  expect(await view().findByText("Showing bars 6–30 of 30.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "First block" })).toBeNull();
});

it.each<[string, Change, string]>([
  ["changed evidence", answer => { answer.scheduled.evidence = "b".repeat(64); }, CHANGED],
  ["a replay", answer => { answer.status = "compared"; }, CHANGED],
  ["another reason it is unavailable", answer => { answer.unavailable.code = "no_ticks_since_arm"; }, CHANGED],
  ["another pack", answer => { answer.pack_id = "another-pack"; }, CHANGED],
  ["another venue", answer => { answer.venue = "coinbase"; }, CHANGED],
  ["another pair", answer => { answer.pair = "ETHUSD"; }, CHANGED],
  ["another schema", answer => { answer.schema_version = "2"; }, CHANGED],
  ["a live answer", answer => { answer.mode = "live"; }, CHANGED],
  ["another reason's list", answer => { answer.scheduled.filter.code = "frozen"; }, CANNOT_VERIFY],
])("never shows another page read from %s", async (_name, later, alert) => {
  serve({ later });
  fireEvent.click(await screen.findByRole("button", { name: "Earlier bars" }));
  expect((await screen.findByRole("alert")).textContent).toBe(alert);
  expect(screen.queryByText(/Showing bars 1–25/)).toBeNull();
});

it.each<[string, Change]>([
  ["a bar's outcome", answer => { answer.scheduled.bars[0].outcome = "filled"; }],
  ["its evidence", answer => { answer.scheduled.evidence = "A".repeat(64); }],
  ["a count", answer => { delete answer.scheduled.counts.unknown; }],
])("shows no bars from an answer when %s cannot be read", async (_name, first) => {
  serve({ first });
  expect((await screen.findByRole("alert")).textContent).toBe(CANNOT_VERIFY);
  expect(view().getByText(MESSAGE)).toBeTruthy();
  expect(screen.queryByText(/Bar 26/)).toBeNull();
});

it("answers a link to a replay bar with why no replay is compared, not a page of the schedule", async () => {
  const fetch = serve({ link: true });
  expect(await screen.findByText("Unavailable · " + MESSAGE)).toBeTruthy();
  expect(screen.queryByRole("region", { name: "Scheduled buys" })).toBeNull();
  expect(asked(fetch, 0).get("start")).toBe("3");
});
