// The viewer is in Auckland, so a time in UTC never reads like this browser's own.
process.env.TZ = "Pacific/Auckland";

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReplayComparePanel } from "./ReplayComparePanel";

const market = { venue: "kraken", pair: "SUIUSD", pack: "scheduled-sui" };
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const MESSAGE = "A replay comparison is not available for a scheduled (recurring-buy) plan.";
const LABEL = "This run's own paper records, simulated on this machine: not live results and not market performance.";
const FROZEN = "New buys were frozen (the kill switch, or a loss limit that engages it), so the plan bought nothing.";
const MISMATCH = "The waiting limit buy on record is not the one the plan places, so it was cancelled.";
const NO_RECEIPT = "This tick recorded no schedule receipt, so what the plan did on this bar is unknown.";

type Row = { outcome: string; code: string; text: string };
// Thirty bars: buys, then a freeze from bar 26, a limit the plan did not place on bar 28 and an unreadable bar 29.
const ROWS: Row[] = Array.from({ length: 30 }, (_, index) =>
  index >= 26 && index < 28 ? { outcome: "blocked", code: "frozen", text: FROZEN }
    : index === 28 ? { outcome: "blocked", code: "limit_mismatch", text: MISMATCH }
      : index === 29 ? { outcome: "unknown", code: "unknown", text: NO_RECEIPT }
        : { outcome: "bought", code: "filled", text: "The scheduled buy filled." });

function bar(index: number) {
  const row = ROWS[index];
  const known = row.code !== "unknown";
  const bought = row.outcome === "bought";
  return {
    index, bar_ts: T0 + index * HOUR, ...row,
    bought: known ? (bought ? "2.490" : "0") : null, sold: known ? "0" : null, stop_sold: known ? "0" : null,
    spent: known ? (bought ? "24.99000" : "0") : null, allocated: known ? "50" : null, cap: known ? "60" : null,
    missed_slots: known ? (index === 27 ? 2 : 0) : null, limit_expires_ms: null,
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
    counts: { bought: 26, sold: 0, waited: 0, blocked: 3, unknown: 1 }, codes, filter: { code }, matching: matching.length,
    first_blocked: focus >= 0 ? { index: matching[focus], bar_ts: T0 + matching[focus] * HOUR, code: ROWS[matching[focus]].code } : null,
    page: { start, limit: 25, previous: start ? Math.max(0, start - 25) : null, next: start + 25 < matching.length ? start + 25 : null },
    bars: matching.slice(start, start + 25).map(bar),
    journal: { lines: 1, files: 0 },
  };
}

function serve({ changed = false, malformed = false } = {}) {
  const fetch = vi.fn(async (input: string) => {
    const query = new URLSearchParams(input.split("?")[1]);
    const first = fetch.mock.calls.length === 1;
    const scheduled = schedule(query, (changed && !first ? "b" : "a").repeat(64));
    if (malformed) scheduled.bars[0].outcome = "filled";
    return Response.json({
      schema_version: "1", mode: "paper", venue: market.venue, pair: market.pair, pack_id: market.pack,
      label: "Paper evidence beside a backtest replay.", status: "unavailable",
      unavailable: { code: "scheduled_plan", message: MESSAGE, refusal_code: null },
      window: { from_bar_ms: T0, to_bar_ms: T0 + 29 * HOUR, paper_ticks: 30 }, replay: null, bars: [], scheduled,
    });
  });
  vi.stubGlobal("fetch", fetch);
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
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
  expect(screen.getByText(/30 bars evaluated since this run was armed: 26 bought, 0 sold, 0 waited, 3 blocked, 1 unknown\./))
    .toBeTruthy();
  expect(screen.getByText(/Part of the journal could not be read \(1 line\)/)).toBeTruthy();
  // The first page is centred on the first block: bars 5 to 29.
  expect(view().getByText("Showing bars 6–30 of 30.")).toBeTruthy();
  const items = within(list()).getAllByRole("listitem");
  expect(items[0].textContent).toContain("Bar 5 · Bought · Filled");
  const frozen = items[21];
  expect(frozen.getAttribute("data-outcome")).toBe("blocked");
  expect(frozen.textContent).toContain("Bar 26 · Blocked · Frozen");
  expect(frozen.textContent).toContain(FROZEN);
  expect(frozen.textContent).toContain("Plan budget used 50 of 60");
  expect(items[22].textContent).toContain("Scheduled buys missed before this bar 2");
  // A code with no words of its own on this screen still shows the rule the engine gives it.
  expect(items[23].textContent).toContain("Bar 28 · Blocked · Limit mismatch");
  expect(items[23].textContent).toContain(MISMATCH);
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
  fireEvent.click(screen.getByRole("button", { name: "First block" }));
  expect(await view().findByText("Showing bars 6–30 of 30.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "First block" })).toBeNull();
});

it("never shows another page or reason read from changed evidence", async () => {
  serve({ changed: true });
  fireEvent.click(await screen.findByRole("button", { name: "Earlier bars" }));
  expect((await screen.findByRole("alert")).textContent).toBe("The evidence changed. Close and reopen the comparison.");
  expect(screen.queryByText(/Showing bars 1–25/)).toBeNull();
});

it("shows no bars from an answer this screen cannot read", async () => {
  serve({ malformed: true });
  expect((await screen.findByRole("alert")).textContent).toBe("Cannot verify this comparison. Refresh the run and try again.");
  expect(view().getByText(MESSAGE)).toBeTruthy();
  expect(screen.queryByText(/Bar 26/)).toBeNull();
});
