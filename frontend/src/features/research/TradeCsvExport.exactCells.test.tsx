import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import type { ResearchAnalytics, ResearchTrade } from "./client";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { TRADE_CSV_COLUMNS, tradeCsv, tradeCsvFilename } from "./TradeCsvExport";

/**
 * The round-trip CSV (ADR 0808, PLAN V-08 "Export round-trip"): every cell
 * is the served analytics' text. The first two trips are the analytics
 * route's body for the 24-bar ETH backtest the browser test replays
 * (tests.test_synchronized_modes._with_backtest), copied verbatim: a stop
 * exit, and a signal exit with no stop fill. The third is the same-bar stop
 * of tests/test_backtest_trade_excursions.py. Synthetic backtest figures,
 * never market performance.
 */

afterEach(() => {
  vi.restoreAllMocks();
  cleanup();
});

const TRADES: ResearchTrade[] = [
  {
    entry_ts_ms: 1772427600000, exit_ts_ms: 1772449200000, bars_held: 6, qty: "1.06858924",
    entry_price: "3051.5650200", exit_price: "2652.4031350", entry_fee: "39.1304345463886176",
    exit_fee: "34.0119534024392088", fees: "73.1423879488278264", exit_kind: "stop",
    planned_stop: "2963.885000000000210", stop_fill: "2652.4031350", net_pnl: "-499.6824832779452264",
    return_pct: "-15.14189352407261043018960643", mae_price: "2653.73", mae_pct: "-13.03708154316174459228792707",
    mfe_price: "3608.99", mfe_pct: "18.26685573948543950736465050",
  },
  {
    entry_ts_ms: 1772474400000, exit_ts_ms: 1772481600000, bars_held: 2, qty: "1.61203537",
    entry_price: "1921.7503950", exit_price: "1815.6817050", entry_fee: "37.1751553086176538",
    exit_fee: "35.1233175494628702", fees: "72.2984728580805240", exit_kind: "signal",
    planned_stop: "1634.1020411116630", stop_fill: null, net_pnl: "-243.2849527876458240",
    return_pct: "-7.760026253454503005226198685", mae_price: "1812.96", mae_pct: "-5.661005471004469339526270790",
    mfe_price: "1924.63", mfe_pct: "0.149842820768614958447816500",
  },
  {
    entry_ts_ms: 46800000, exit_ts_ms: 46800000, bars_held: 0, qty: "79.67810196", entry_price: "125.2500",
    exit_price: "112.27500", entry_fee: "9.979682270490", exit_fee: "8.9458588975590", fees: "18.9255411680490",
    exit_kind: "stop", planned_stop: "112.5", stop_fill: "112.27500", net_pnl: "-1052.7489140990490",
    return_pct: "-10.53838377191670604844257539", mae_price: "112.5", mae_pct: "-10.17964071856287425149700599",
    mfe_price: "125", mfe_pct: "-0.1996007984031936127744511000",
  },
];

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "../../../..");

const WHOLE = new Set(["entry_ts_ms", "exit_ts_ms", "bars_held"]);

/** Read the file back as the analytics shapes it: whole numbers, decimal text, empty for null. */
function decode(csv: string): { header: string[]; rows: Array<Record<string, unknown>> } {
  expect(csv.endsWith("\r\n")).toBe(true);
  const [header, ...lines] = csv.slice(0, -2).split("\r\n");
  const names = header.split(",");
  return {
    header: names,
    rows: lines.map((line) =>
      Object.fromEntries(
        line.split(",").map((cell, index) => [names[index], WHOLE.has(names[index]) ? Number(cell) : cell === "" ? null : cell]),
      ),
    ),
  };
}

describe("Round-trip CSV", () => {
  it("writes every served cell exactly, keeps empty stops and a same-bar stop exit, and adds nothing else", () => {
    const { header, rows } = decode(tradeCsv([{ ...TRADES[0], path: "/private" } as ResearchTrade, ...TRADES.slice(1)], "backtest"));
    expect(header).toEqual([...TRADE_CSV_COLUMNS, "basis"]);
    expect(rows).toEqual(TRADES.map((trade) => ({ ...trade, basis: "backtest" })));
    expect(rows[2]).toMatchObject({ entry_ts_ms: 46800000, exit_ts_ms: 46800000, bars_held: 0, exit_kind: "stop" });
  });

  it("writes the columns docs/research-visuals.md lists, in its order", () => {
    const doc = readFileSync(resolve(REPO, "docs/research-visuals.md"), "utf8");
    const listed = doc.split("\nColumns, in order: ", 2)[1].split(".\n", 1)[0];
    expect([...listed.matchAll(/`([a-z_]+)`/g)].map((match) => match[1])).toEqual([...TRADE_CSV_COLUMNS, "basis"]);
    expect(tradeCsv([], "backtest")).toBe(`${[...TRADE_CSV_COLUMNS, "basis"].join(",")}\r\n`);
  });

  it("names the file after its job and the UTC time, so two backtests' files differ", () => {
    const at = new Date(Date.UTC(2026, 11, 25, 9, 5, 7));
    expect(tradeCsvFilename("job-a", at)).toBe("krellbot-backtest-round-trips-job-a-20261225090507.csv");
    expect(tradeCsvFilename("job-b", at)).toBe("krellbot-backtest-round-trips-job-b-20261225090507.csv");
  });

  it("keeps a negative number a number and makes formula-leading text read as text", () => {
    const crafted = { ...TRADES[1], qty: "=1+1", entry_price: "-1+2", exit_kind: "@SUM(A1)" } as unknown as ResearchTrade;
    const [, line] = tradeCsv([crafted], "\tbacktest,1").split("\r\n");
    const cells = line.split(",");
    expect(cells[TRADE_CSV_COLUMNS.indexOf("net_pnl")]).toBe("-243.2849527876458240");
    expect(cells[TRADE_CSV_COLUMNS.indexOf("qty")]).toBe("'=1+1");
    expect(cells[TRADE_CSV_COLUMNS.indexOf("entry_price")]).toBe("'-1+2");
    expect(cells[TRADE_CSV_COLUMNS.indexOf("exit_kind")]).toBe("'@SUM(A1)");
    // A comma quotes the field; the guard comes first, inside the quotes.
    expect(line.endsWith(`,"'\tbacktest,1"`)).toBe(true);
  });

  it("saves the trades-and-risk table's round trips from the result and says what it saved", async () => {
    const analytics: ResearchAnalytics = {
      basis: "backtest",
      tf: "1h",
      trades: TRADES,
      open_trade: null,
      missed_entries: [],
      risk: {
        return_count: 23, bars_per_year: "8766", volatility_pct: null, sharpe: null, sortino: null,
        longest_drawdown: { bars: 0, start_ts_ms: null, end_ts_ms: null, recovered: null },
        trade_count: 3, wins: 0, losses: 3, win_rate_pct: null, profit_factor: null, expectancy: null,
      },
    };
    const client: ResearchClient = {
      submitRun: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(),
      getResult: async () => ({ legacy_receipt: {}, trace: [] }),
      getAnalytics: vi.fn(async () => analytics),
    };
    const saved: Blob[] = [];
    const createObjectURL = vi.fn((blob: Blob) => {
      saved.push(blob);
      return "blob:round-trips";
    });
    const revokeObjectURL = vi.fn();
    const original = { create: URL.createObjectURL, revoke: URL.revokeObjectURL };
    URL.createObjectURL = createObjectURL as unknown as typeof URL.createObjectURL;
    URL.revokeObjectURL = revokeObjectURL as unknown as typeof URL.revokeObjectURL;
    onTestFinished(() => {
      URL.createObjectURL = original.create;
      URL.revokeObjectURL = original.revoke;
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.download).toMatch(/^krellbot-backtest-round-trips-job-trips-\d{14}\.csv$/);
      expect(document.body.contains(this)).toBe(true);
    });

    render(<ResearchView client={client} openedJob={{ id: "job-trips" }} />);
    fireEvent.click(await screen.findByTestId("research-analytics-disclosure-toggle"));
    fireEvent.click(screen.getByRole("button", { name: "Show trades and risk" }));
    fireEvent.click(await screen.findByRole("button", { name: "Export round trips (CSV)" }));

    expect(click).toHaveBeenCalledTimes(1);
    expect(saved).toHaveLength(1);
    expect(saved[0].type).toBe("text/csv;charset=utf-8");
    expect(await saved[0].text()).toBe(tradeCsv(TRADES, "backtest"));
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:round-trips");
    expect(screen.getByTestId("research-analytics-trades-export-status").textContent).toMatch(
      /^Saved 3 backtest round trips to krellbot-backtest-round-trips-job-trips-\d{14}\.csv\.$/,
    );
  });
});
