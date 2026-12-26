/**
 * Recorded depth in a saved result's selected bar (M-03b): offered under the
 * bar's fills when the run recorded a fill there, read for that job and bar
 * only on request, and never carried to another bar. In-memory fakes of the
 * loopback research API; synthetic bars, never market data.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient } from "./ResearchView";
import type { RecordedDepth, RecordedDepthRead } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const INSPECT = "Inspect bar and fills";

const buy = { side: "buy" as const, price: "21.00000000005", qty: "0.002300", fee: "0.0001932000001", is_stop: false };
const trace = [
  { bar_ts: 1000, input: { open: 19, close: 20 }, target: { reason: "entry", long: true, stop_price: 16.75 } },
  { bar_ts: 2000, input: { ts_ms: 2000, open: 21, close: 22 }, target: { reason: "flat" } },
  { bar_ts: 3000, input: { ts_ms: 3000, open: 14.25, close: 15 }, target: { reason: "flat" } },
];

function depth(barTs: number): RecordedDepth {
  return {
    job_id: "saved",
    bar_ts: barTs,
    venue: "coinbase",
    pair: "ETH-USDC",
    fee_bps: 10,
    run_id: "a1".repeat(32),
    receipt_canonical_sha256: "b2".repeat(32),
    order: { side: "buy", quantity: "0.002300", price: "21.00000000005" },
    stop_excluded: false,
    status: "unknown",
    reason: "not_recorded",
    book: null,
    fill: null,
    unused: null,
  };
}

function client(getRecordedDepth?: ResearchClient["getRecordedDepth"]): ResearchClient {
  const result = { legacy_receipt: { venue: "coinbase", pair: "ETH-USDC" }, trace };
  return {
    submitRun: vi.fn(),
    cancelJob: vi.fn(),
    getJob: vi.fn(),
    getResultDownload: vi.fn(),
    getResult: async () => result,
    getFills: vi.fn().mockResolvedValue({ fills: { 2000: [buy], 3000: [buy] } }),
    ...(getRecordedDepth ? { getRecordedDepth } : {}),
  };
}

async function saved(reader: ResearchClient): Promise<void> {
  render(<ResearchView client={reader} openedJob={{ id: "saved" }} />);
  await screen.findByTestId("research-trace-scroll");
}

function select(stamp: string): void {
  fireEvent.click(within(screen.getByTestId("research-trace-scroll")).getAllByRole("button", { name: stamp })[0]);
}

it("offers the check under a bar's fills, reads that job and bar only when asked, and not on a bar without a fill", async () => {
  const read = vi.fn(async (_jobId: string, barTs: number, _signal?: AbortSignal): Promise<RecordedDepthRead> => ({
    status: "loaded",
    depth: depth(barTs),
  }));
  await saved(client(read));
  select("1000");
  await screen.findByText("No fill on this bar.");
  expect(screen.queryByTestId("research-recorded-depth")).toBeNull();

  select("2000");
  await screen.findByTestId("research-bar-fill");
  const detail = within(screen.getByTestId("research-bar-detail"));
  const section = within(detail.getByTestId("research-recorded-depth"));
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(section.getByRole("button", { name: "Check recorded depth" }));
  await act(async () => {});
  expect(read.mock.calls[0].slice(0, 2)).toEqual(["saved", 2000]);
  expect(section.getByRole("status").textContent).toBe(
    "Unknown. No book was recorded for this market at or before the bar opened.",
  );
});

it("starts afresh on another bar and never shows the answer of the bar left behind", async () => {
  const answers: Array<(value: RecordedDepthRead) => void> = [];
  const read = vi.fn(
    (_jobId: string, _barTs: number, _signal?: AbortSignal) =>
      new Promise<RecordedDepthRead>((resolve) => {
        answers.push(resolve);
      }),
  );
  await saved(client(read));
  select("2000");
  await screen.findByTestId("research-bar-fill");
  fireEvent.click(screen.getByRole("button", { name: "Check recorded depth" }));
  const signal = read.mock.calls[0][2] as AbortSignal;

  select("3000");
  await act(async () => {});
  expect(signal.aborted).toBe(true);
  await act(async () => answers[0]({ status: "loaded", depth: depth(2000) }));
  const section = within(screen.getByTestId("research-recorded-depth"));
  expect(section.getByRole("button", { name: "Check recorded depth" })).toBeTruthy();
  expect(section.getByRole("status").textContent).toBe("");
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("3000");
});

it("keeps one bar inspection and one depth check, both fresh, when another bar with a fill is picked", async () => {
  const errors = vi.spyOn(console, "error").mockImplementation(() => {});
  const read = vi.fn(async (_jobId: string, barTs: number, _signal?: AbortSignal): Promise<RecordedDepthRead> => ({
    status: "loaded",
    depth: depth(barTs),
  }));
  await saved(client(read));
  select("2000");
  await screen.findByTestId("research-bar-fill");
  const detail = within(screen.getByTestId("research-bar-detail"));
  // Both panels open on the first bar.
  fireEvent.click(detail.getByRole("button", { name: INSPECT }));
  fireEvent.click(detail.getByRole("button", { name: "Check recorded depth" }));
  await act(async () => {});
  expect(detail.getByRole("region", { name: INSPECT })).toBeTruthy();
  expect(within(detail.getByTestId("research-recorded-depth")).getByRole("status").textContent).toBe(
    "Unknown. No book was recorded for this market at or before the bar opened.",
  );

  select("3000");
  await act(async () => {});
  expect(screen.getByTestId("research-bar-detail").getAttribute("data-bar-ts")).toBe("3000");
  // Exactly one of each, and each starts afresh on the new bar.
  const toggles = detail.getAllByRole("button", { name: INSPECT });
  expect(toggles).toHaveLength(1);
  expect(toggles[0].getAttribute("aria-expanded")).toBe("false");
  expect(detail.queryAllByRole("region", { name: INSPECT })).toHaveLength(0);
  const sections = detail.getAllByTestId("research-recorded-depth");
  expect(sections).toHaveLength(1);
  expect(within(sections[0]).getByRole("button", { name: "Check recorded depth" })).toBeTruthy();
  expect(within(sections[0]).getByRole("status").textContent).toBe("");
  expect(read).toHaveBeenCalledTimes(1);
  expect(errors.mock.calls.flat().map(String).join(" ")).not.toMatch(/same key/);
});

it("offers no check when the workstation cannot read recorded depth", async () => {
  await saved(client());
  select("2000");
  await screen.findByTestId("research-bar-fill");
  expect(screen.queryByTestId("research-recorded-depth")).toBeNull();
});
