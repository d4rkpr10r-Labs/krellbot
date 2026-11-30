// Pin the zone so the fill-time column is deterministic on any host.
process.env.TZ = "UTC";

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { LastRunsPanel } from "./LastRunsPanel";
import type { PaperClient, PaperHistory, PaperRunFills, PaperRunsClient } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

// Fixture numbers only, not market performance.
const ENTRY_TS = Date.UTC(2026, 2, 2, 5, 0, 0);
const STOP_TS = Date.UTC(2026, 2, 2, 10, 0, 0);

const HISTORY: PaperHistory = {
  schema_version: "1",
  runs: [
    {
      venue: "coinbase",
      pair: "ETH-USD",
      pack_id: "j10-eth-breakout",
      first_ts_ms: ENTRY_TS,
      last_ts_ms: STOP_TS,
      ticks_total: 11,
      last_refusal_code: null,
      mode: "paper",
      status: "active",
      summary: "11 ticks, 2 fills, no refusal, active",
      recent_fills: [
        { coid: "entry-ETH-USD-1", side: "buy", ts_ms: ENTRY_TS },
        { coid: "stop-ETH-USD-1", side: "sell", ts_ms: STOP_TS },
      ],
    },
  ],
};

const FILLS: PaperRunFills = {
  schema_version: "1",
  venue: "coinbase",
  pair: "ETH-USD",
  base: "ETH",
  quote: "USD",
  fills: [
    { coid: "entry-ETH-USD-1", side: "buy", kind: "market", qty: "0.10696", price: "3402.81", fee: "4.36", trigger: null, ts_ms: ENTRY_TS },
    { coid: "stop-ETH-USD-1", side: "sell", kind: "stop", qty: "0.10696", price: "3059.98", fee: "3.92", trigger: null, ts_ms: STOP_TS },
  ],
};

type Client = PaperClient & PaperRunsClient;

function clientWith(listRunFills: PaperRunsClient["listRunFills"], history: PaperHistory = HISTORY): Client {
  return {
    getStatus: vi.fn(),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    // A fresh body per read, as the wire gives one.
    listRuns: vi.fn().mockImplementation(async () => structuredClone(history)),
    listRunFills,
  } as unknown as Client;
}

async function openEthRun(client: Client): Promise<HTMLElement> {
  render(<LastRunsPanel client={client} />);
  await waitFor(() => expect(screen.getByTestId("paper-last-runs-table")).toBeDefined());
  fireEvent.click(screen.getByTestId("paper-last-runs-row-coinbase-ETH-USD"));
  return screen.getByTestId("paper-last-runs-fills-table");
}

function rows(table: HTMLElement): Array<Record<string, string>> {
  const heads = Array.from(table.querySelectorAll("thead th")).map((th) => th.textContent ?? "");
  return Array.from(table.querySelectorAll("tbody tr")).map((tr) => {
    const cells = Array.from(tr.querySelectorAll("td")).map((td) => td.textContent ?? "");
    return Object.fromEntries(heads.map((head, i) => [head, cells[i] ?? ""]));
  });
}

describe("LastRunsPanel shows each fill's quantity, price and fee", () => {
  it("reads the selected run's fills and shows side, quantity, price, fee and stop trigger next to each fill", async () => {
    const listRunFills = vi.fn().mockResolvedValue(FILLS);
    const table = await openEthRun(clientWith(listRunFills));

    expect(listRunFills).toHaveBeenCalledWith("coinbase", "ETH-USD");
    await waitFor(() => expect(rows(table)[1].Price).toBe("3059.98 USD"));
    expect(Array.from(table.querySelectorAll("thead th")).map((th) => th.textContent)).toEqual([
      "Time", "Pair", "Side", "Qty", "Price", "Fee", "Stop trigger", "Coid",
    ]);
    expect(rows(table)).toEqual([
      { Time: plainTime(ENTRY_TS).text, Pair: "ETH-USD", Side: "buy", Qty: "0.10696 ETH", Price: "3402.81 USD", Fee: "4.36 USD", "Stop trigger": "—", Coid: "entry-ETH-USD-1" },
      { Time: plainTime(STOP_TS).text, Pair: "ETH-USD", Side: "sell", Qty: "0.10696 ETH", Price: "3059.98 USD", Fee: "3.92 USD", "Stop trigger": "Not recorded", Coid: "stop-ETH-USD-1" },
    ]);
    expect(Array.from(table.querySelectorAll("tbody tr td:first-child time")).map((time) => time.getAttribute("title"))).toEqual([
      "2026-03-02T05:00:00.000Z",
      "2026-03-02T10:00:00.000Z",
    ]);
  });

  it("puts the fills in a named, focusable region a keyboard can scroll, with a table named for the run", async () => {
    const table = await openEthRun(clientWith(vi.fn().mockResolvedValue(FILLS)));

    const region = screen.getByRole("region", { name: "Fills" });
    expect(region).toBe(screen.getByTestId("paper-last-runs-fills-scroll"));
    expect(region.tabIndex).toBe(0);
    expect(within(region).getByRole("table", { name: "Fills for ETH-USD on coinbase" })).toBe(table);
  });

  it("can break a fill's stamp only between its date and its time, keeping the text one plain local time", async () => {
    const table = await openEthRun(clientWith(vi.fn().mockResolvedValue(FILLS)));

    const stamp = table.querySelector("tbody tr td") as HTMLElement;
    const shown = plainTime(ENTRY_TS);
    expect(stamp.textContent).toBe(shown.text);
    expect(stamp.innerHTML).toBe(
      `<time datetime="${shown.iso}" title="${shown.iso}">${shown.date}, <br class="kbot-paper-runs__stamp-break">${shown.clock}</time>`,
    );
  });

  it("shows a stop fill's trigger when the engine sends one, exactly as sent", async () => {
    const withTrigger: PaperRunFills = { ...FILLS, fills: [FILLS.fills[0], { ...FILLS.fills[1], trigger: "3350.550" }] };
    const table = await openEthRun(clientWith(vi.fn().mockResolvedValue(withTrigger)));

    await waitFor(() => expect(rows(table)[1]["Stop trigger"]).toBe("3350.550 USD"));
  });

  it("shows a price as sent, rounds a quantity past 8 places and a fee to cents, never a float-formatted amount", async () => {
    const fine: PaperRunFills = {
      ...FILLS,
      fills: [{ ...FILLS.fills[0], qty: "0.100000000000000001", price: "3402.810", fee: "0.0950" }, FILLS.fills[1]],
    };
    const table = await openEthRun(clientWith(vi.fn().mockResolvedValue(fine)));

    await waitFor(() => expect(rows(table)[0].Qty).toBe("0.1 ETH"));
    expect([rows(table)[0].Price, rows(table)[0].Fee]).toEqual(["3402.810 USD", "0.10 USD"]);
  });

  it("says a fee is unavailable rather than inventing one", async () => {
    const noFee: PaperRunFills = { ...FILLS, fills: FILLS.fills.map((fill) => ({ ...fill, fee: null })) };
    const table = await openEthRun(clientWith(vi.fn().mockResolvedValue(noFee)));

    await waitFor(() => expect(rows(table)[0].Price).toBe("3402.81 USD"));
    expect(rows(table).map((row) => row.Fee)).toEqual(["Unavailable", "Unavailable"]);
  });

  it("keeps the fills listed while prices load, and says so", async () => {
    let resolve: (fills: PaperRunFills) => void = () => undefined;
    const pending = new Promise<PaperRunFills>((done) => { resolve = done; });
    const table = await openEthRun(clientWith(vi.fn().mockReturnValue(pending)));

    expect(rows(table).map((row) => [row.Side, row.Price, row.Coid])).toEqual([
      ["buy", "—", "entry-ETH-USD-1"],
      ["sell", "—", "stop-ETH-USD-1"],
    ]);
    expect(screen.getByTestId("paper-last-runs-fill-prices-state").textContent).toBe("Reading fill prices…");

    resolve(FILLS);
    await waitFor(() => expect(screen.queryByTestId("paper-last-runs-fill-prices-state")).toBeNull());
    expect(rows(table)[1].Price).toBe("3059.98 USD");
  });

  it("says why prices are missing when the read fails, and keeps the fills listed", async () => {
    const table = await openEthRun(clientWith(vi.fn().mockRejectedValue(new Error("fill prices unavailable: invalid_pair"))));

    await waitFor(() =>
      expect(screen.getByTestId("paper-last-runs-fill-prices-state").textContent).toBe(
        "Fill prices unavailable: invalid_pair",
      ),
    );
    expect(screen.getByTestId("paper-last-runs-fill-prices-state").getAttribute("role")).toBe("alert");
    expect(rows(table).map((row) => [row.Side, row.Price, row.Coid])).toEqual([
      ["buy", "—", "entry-ETH-USD-1"],
      ["sell", "—", "stop-ETH-USD-1"],
    ]);
  });

  it("reads the prices again on Refresh, so a new fill gets its amounts", async () => {
    const listRunFills = vi.fn().mockResolvedValue(FILLS);
    const client = clientWith(listRunFills);
    const table = await openEthRun(client);
    await waitFor(() => expect(rows(table)[1].Price).toBe("3059.98 USD"));

    fireEvent.click(screen.getByTestId("paper-last-runs-refresh"));

    await waitFor(() => expect(listRunFills).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(rows(screen.getByTestId("paper-last-runs-fills-table"))[1].Price).toBe("3059.98 USD"));
  });

  it("never shows a late answer for a run that is no longer selected", async () => {
    const two: PaperHistory = {
      schema_version: "1",
      runs: [
        HISTORY.runs[0],
        { ...HISTORY.runs[0], venue: "kraken", pair: "SOLUSD", pack_id: "mode-dca", recent_fills: [{ coid: "entry-SOLUSD-1", side: "buy", ts_ms: ENTRY_TS }] },
      ],
    };
    let resolveEth: (fills: PaperRunFills) => void = () => undefined;
    const sol: PaperRunFills = {
      ...FILLS, venue: "kraken", pair: "SOLUSD", base: "SOL",
      fills: [{ coid: "entry-SOLUSD-1", side: "buy", kind: "market", qty: "3.06676", price: "108.73", fee: "1.33", trigger: null, ts_ms: ENTRY_TS }],
    };
    const listRunFills = vi.fn((venue: string) =>
      venue === "coinbase" ? new Promise<PaperRunFills>((done) => { resolveEth = done; }) : Promise.resolve(sol),
    );
    await openEthRun(clientWith(listRunFills, two));
    fireEvent.click(screen.getByTestId("paper-last-runs-row-kraken-SOLUSD"));
    await waitFor(() => expect(rows(screen.getByTestId("paper-last-runs-fills-table"))[0].Price).toBe("108.73 USD"));

    resolveEth(FILLS);
    await Promise.resolve();

    const detail = screen.getByTestId("paper-last-runs-detail");
    expect(within(detail).queryByText("3402.81 USD")).toBeNull();
    expect(rows(screen.getByTestId("paper-last-runs-fills-table"))[0].Qty).toBe("3.06676 SOL");
  });
});
