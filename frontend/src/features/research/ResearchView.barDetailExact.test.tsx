/**
 * Research's selected bar rounds its close and stop price only past 8
 * places, reads dust as "under 0.00000001", and keeps the trace's exact
 * value in a `title` (M39.41). Synthetic trace, not market data.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResearchView, type ResearchClient, type StoredResult } from "./ResearchView";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function bar(barTs: number, close: number, reason: "warmup" | "flat" | "entry", stop: number | null = null) {
  return {
    bar_ts: barTs,
    warmup: reason === "warmup",
    input: { ts_ms: barTs, open: close, high: close, low: close, close, volume: 1 },
    conditions: [],
    target: { long: reason === "entry", stop_price: stop, reason },
  };
}

const STORED: StoredResult = {
  legacy_receipt: { pack_sha256: "abc", fee_bps: 10, slippage_bps: 5, metrics: { trade_count: 0 } },
  trace: [bar(1000, 1, "warmup"), bar(2000, 1, "flat"), bar(3000, 0.123456789, "entry", 1e-9), bar(4000, 1, "flat")],
};

function client(): ResearchClient {
  return {
    submitRun: vi.fn(),
    cancelJob: vi.fn(),
    getJob: vi.fn(),
    getResultDownload: vi.fn(),
    getResult: vi.fn().mockResolvedValue(STORED),
    getFills: vi.fn().mockResolvedValue({ fills: {} }),
  };
}

describe("the selected bar's close and stop price", () => {
  it("round only past 8 places, read dust as under 0.00000001 and keep the exact trace value in the title", async () => {
    render(<ResearchView client={client()} openedJob={{ id: "job-dust" }} />);
    const scroll = await screen.findByTestId("research-trace-scroll");
    fireEvent.click(within(scroll).getByRole("button", { name: "3000" }));
    const detail = await screen.findByTestId("research-bar-detail");

    const close = detail.querySelector(".kbot-research__bar-close") as HTMLElement;
    expect(close.textContent).toBe("close: 0.12345679");
    expect(close.getAttribute("title")).toBe("0.123456789");

    const stop = within(detail).getByTestId("research-bar-stop");
    expect(stop.textContent).toBe("Stop price: under 0.00000001 (set from this bar's close)");
    expect(stop.getAttribute("title")).toBe("Stop price: 1e-9 (set from this bar's close)");
  });
});
