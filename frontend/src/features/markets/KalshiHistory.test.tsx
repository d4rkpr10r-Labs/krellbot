import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { KalshiHistory } from "./KalshiHistory";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("loads an exact retired ticker only on request, distinguishing coverage gaps and missing candle prices", async () => {
  const fetch = vi.fn(async () => Response.json({
    provider: "kalshi", market_id: "OLD-WEATHER", origin: "Fixture", resource: "candles", sources: ["historical"],
    start_ts: 1730000000, end_ts: 1730003600, period_minutes: 60, first_ms: 1730003600000, last_ms: 1730003600000,
    complete: false, gaps: [{ start_ts: 1730000000, end_ts: 1730000600, reason: "missing_interval" }],
    limitations: ["Trades do not reconstruct historical depth."],
    rows: [{ at_ms: 1730003600000, open: null, high: "0.54", low: "0.49", close: "0.50", volume: "7.50" }],
  }));
  vi.stubGlobal("fetch", fetch);
  render(<KalshiHistory market="ACTIVE" />);
  fireEvent.click(screen.getByText("Historical trades and candles"));
  fireEvent.change(screen.getByLabelText("Kalshi ticker"), { target: { value: "OLD-WEATHER" } });
  fireEvent.change(screen.getByLabelText("Historical data"), { target: { value: "candles" } });
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Load history" }));
  expect(await screen.findByText(/Fixture · historical · Partial history/)).toBeDefined();
  expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/OLD-WEATHER/history?provider=kalshi&resource=candles&start_ts="), expect.objectContaining({ credentials: "same-origin" }));
  expect(fetch).toHaveBeenCalledWith(expect.stringContaining("&period_minutes=60"), expect.anything());
  expect(screen.getByText("—")).toBeDefined();
  fireEvent.click(screen.getByText("Coverage gaps (1)"));
  expect(screen.getByText(/missing interval/)).toBeDefined();
  expect(screen.getByRole("button", { name: "Download full history JSON" })).toBeDefined();
});

it("shows a range error before requesting data and allows a failed request to be retried", async () => {
  const fetch = vi.fn(async () => Response.json({}, { status: 503 }));
  vi.stubGlobal("fetch", fetch);
  render(<KalshiHistory market="TEST" />);
  fireEvent.click(screen.getByText("Historical trades and candles"));
  const start = screen.getByLabelText("History starts", { exact: false });
  const end = screen.getByLabelText("History ends", { exact: false });
  fireEvent.change(start, { target: { value: "2026-01-01T01:00" } });
  fireEvent.change(end, { target: { value: "2026-01-15T01:00" } });
  fireEvent.click(screen.getByRole("button", { name: "Load history" }));
  expect((await screen.findByRole("alert")).textContent).toContain("seven days");
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.change(end, { target: { value: "2026-01-01T02:00" } });
  fireEvent.click(screen.getByRole("button", { name: "Load history" }));
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  expect(fetch).toHaveBeenCalledWith(expect.not.stringContaining("period_minutes"), expect.anything());
  expect((screen.getByLabelText("Kalshi ticker") as HTMLInputElement).value).toEqual("TEST");
});
