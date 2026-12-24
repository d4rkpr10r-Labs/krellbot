/**
 * "Committed before freeze" shows the local receipts of the freeze on screen
 * and nothing else. A report for another generation, a report it cannot
 * read, or no report in time all read as unavailable; a valid one says what
 * its counts include.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntryFreezeBanner, EntryFreezeProvider } from "./EntryFreeze";

const FREEZE = "/api/v1/operations/entry-freeze";
const COMMITTED = FREEZE + "/committed";
const UNAVAILABLE = "Receipts unavailable. Review the run history before taking action.";

type Answer = (body: unknown, status?: number) => void;

function reads() {
  const committed: { signal: AbortSignal; answer: Answer }[] = [];
  vi.stubGlobal("fetch", vi.fn((path: string, init: RequestInit) => {
    if (path === FREEZE) return Promise.resolve(Response.json({ engaged: true, generation: 4 }));
    if (path !== COMMITTED) throw new Error("Unexpected route " + path);
    return new Promise<Response>((resolve, reject) => {
      const signal = init.signal as AbortSignal;
      signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      committed.push({ signal, answer: (body, status = 200) => resolve(Response.json(body, { status })) });
    });
  }));
  return committed;
}

async function settle(ms = 0) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

async function openReceipts() {
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><EntryFreezeBanner /></EntryFreezeProvider>);
  await settle();
  const banner = screen.getByTestId("entry-freeze-banner");
  const details = banner.querySelector("details")!;
  details.open = true;
  fireEvent(details, new Event("toggle"));
  await settle();
  return banner;
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it("lists a valid report for this generation and says what the counts include", async () => {
  const committed = reads();
  const banner = await openReceipts();
  expect(within(banner).getByText("Reading local receipts…")).toBeDefined();
  committed[0].answer({ generation: 4, arms: 1, markets: [
    { venue: "kalshi", market: "KXTEST", buy_fills: 1 },
    { venue: "kraken", market: "SUIUSD", buy_fills: 2 },
  ] });
  await settle();
  expect(within(banner).getByText(/^1 paper arm still registered\./).textContent).toBe(
    "1 paper arm still registered. Earlier buys stand. Counts span retained history, including closed positions. " +
    "Spot counts include every buy fill each paper wallet has recorded.",
  );
  expect(within(banner).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    "kalshi · KXTEST · 1 recorded buy fill",
    "kraken · SUIUSD · 2 recorded buy fills",
  ]);
});

it.each([
  ["a report for another generation", { generation: 5, arms: 1, markets: [] }],
  ["a count of arms that is no whole number", { generation: 4, arms: "1", markets: [] }],
  ["markets that are no list", { generation: 4, arms: 1, markets: {} }],
  ["a market row that is missing", { generation: 4, arms: 1, markets: [null] }],
  ["a market row without a venue", { generation: 4, arms: 1, markets: [{ market: "SUIUSD", buy_fills: 1 }] }],
  ["a buy count that is no whole number", { generation: 4, arms: 1, markets: [{ venue: "kraken", market: "SUIUSD", buy_fills: "2" }] }],
  ["a negative buy count", { generation: 4, arms: 1, markets: [{ venue: "kraken", market: "SUIUSD", buy_fills: -1 }] }],
])("shows %s as unavailable", async (_case, body) => {
  const committed = reads();
  const banner = await openReceipts();
  committed[0].answer(body);
  await settle();
  expect(within(banner).getByText(UNAVAILABLE)).toBeDefined();
  expect(within(banner).queryAllByRole("listitem")).toEqual([]);
});

it("shows a refused report as unavailable", async () => {
  const committed = reads();
  const banner = await openReceipts();
  committed[0].answer({ code: "freeze_changed" }, 409);
  await settle();
  expect(within(banner).getByText(UNAVAILABLE)).toBeDefined();
});

it("abandons a report that misses its deadline", async () => {
  const committed = reads();
  const banner = await openReceipts();
  await settle(7_999);
  expect(within(banner).getByText("Reading local receipts…")).toBeDefined();
  await settle(1);
  expect(committed[0].signal.aborted).toBe(true);
  expect(within(banner).getByText(UNAVAILABLE)).toBeDefined();
});
