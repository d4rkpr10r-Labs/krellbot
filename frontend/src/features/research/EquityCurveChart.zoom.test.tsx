import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import { tradeCsv } from "./TradeCsvExport";
import type { ResearchTrade } from "./client";

afterEach(cleanup);
const rows = [[1000, "100.00", "100", "0"], [2000, "102.5", "99", "0"], [3000, "82", "102", "20"]];
const series = {
  schema_version: "1", basis: "backtest", run_id: "a".repeat(64),
  receipt_canonical_sha256: "b".repeat(64), series_sha256: "c".repeat(64),
  rows, months: [{ month: "1970-01", partial: true, gap: false, return_pct: "-18" }],
};
function mount(response: unknown) {
  const getTimedEquity = vi.fn().mockResolvedValue(response);
  const client: ResearchClient = {
    submitRun: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), getResultDownload: vi.fn(), getTimedEquity,
    getResult: async () => ({
      legacy_receipt: { equity_curve: [0, 2.5, -18] },
      trace: rows.map(([bar_ts]) => ({ bar_ts, input: { close: 100 }, target: { reason: "flat" } })),
    }),
  };
  render(<ResearchView client={client} openedJob={{ id: "run-1" }} />);
  return getTimedEquity;
}

it("zooms the recorded marks, benchmark and drawdown together while retaining the full peak", async () => {
  const load = mount(series);
  const open = await screen.findByRole("button", { name: "Load timed equity" });
  expect(load).not.toHaveBeenCalled();
  fireEvent.click(open);
  const mark = await screen.findByTestId("timed-strategy");
  expect(mark.getAttribute("points")!.split(" ")).toHaveLength(3);
  screen.getByText(/1970-01.*-18.*partial/i);
  fireEvent.change(screen.getByLabelText("Start bar"), { target: { value: "1" } });
  for (const id of ["strategy", "benchmark", "drawdown"]) {
    expect(screen.getByTestId("timed-" + id).getAttribute("points")!.split(" ")).toHaveLength(2);
  }
  fireEvent.change(screen.getByLabelText("Start bar"), { target: { value: "2" } });
  screen.getByText(/Drawdown 20%/);
  expect(load).toHaveBeenCalledExactlyOnceWith("run-1");
});

it.each([null, { ...series, rows: rows.slice(1) }, { ...series, rows: rows.slice().reverse() }])(
  "leaves timed evidence unavailable on absent or mismatched bars", async data => {
    mount(data);
    fireEvent.click(await screen.findByRole("button", { name: "Load timed equity" }));
    await screen.findByText(/Timed equity unavailable/);
    expect(screen.queryByTestId("timed-strategy")).toBeNull();
    expect(screen.getByTestId("research-equity-curve-svg")).toBeDefined();
  },
);

const roundTrip: ResearchTrade = {
  entry_ts_ms: 1000, exit_ts_ms: 1000, bars_held: 0, qty: "1.00000000", entry_price: "100.0123000",
  exit_price: "80.7654321", entry_fee: "0.1", exit_fee: "0.08", fees: "0.18", exit_kind: "stop",
  planned_stop: "90", stop_fill: "80.7654321", net_pnl: "-19.4268679", return_pct: "-19.4245",
  mae_price: "-20", mae_pct: "-20.2", mfe_price: "0", mfe_pct: "0",
};

it("round-trips every decimal, same-bar stop and missing stop data without exporting extra fields", () => {
  const signal = { ...roundTrip, exit_kind: "signal" as const, stop_fill: null, planned_stop: null };
  const csv = tradeCsv([Object.assign({ path: "/private" }, roundTrip), signal])!;
  const [header, ...lines] = csv.trim().split("\r\n");
  const columns = header.split(",");
  const decoded = lines.map(line => Object.fromEntries(line.split(",").map((v, i) => [
    columns[i], i < 3 ? Number(v) : v || null,
  ])));
  expect(decoded).toEqual([roundTrip, signal]);
  expect(tradeCsv([{ ...roundTrip, qty: "=SUM(1,2)" }])).toBeNull();
});
