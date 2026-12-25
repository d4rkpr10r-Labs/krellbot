import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { KalshiHistory } from "./KalshiHistory";
import { PredictionReplay } from "./PredictionReplay";
import { RecordingCoverage } from "./PriceWindow";

vi.mock("../../session", () => ({ getCsrf: () => "local-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("previews aligned prices and size before importing the exact observed SHA-256", async () => {
  const capture = { first_ms: 1700000000000, last_ms: 1700000120000, sources: ["live"], complete: true, gaps: [] };
  const preview = {
    market_id: "TEST", sha256: "e".repeat(64), bytes: 1985, trade_count: 2, candle_count: 1,
    aligned_trades: 1, unmatched_trades: 1, outside_trades: 0, origin: "Fixture", realism: "prices_only",
    period_minutes: 60, gap_count: 0, coverage: { trades: capture, candles: capture },
    start_ts: 0, end_ts: 0,
  };
  const request = vi.fn(async (url: string, options: RequestInit) => {
    if (options.method !== "POST") {
      const query = new URL(url, "http://localhost").searchParams;
      preview.start_ts = Number(query.get("start_ts"));
      preview.end_ts = Number(query.get("end_ts"));
    }
    return Response.json(preview);
  });
  vi.stubGlobal("fetch", request);
  render(<KalshiHistory market="TEST" />);
  fireEvent.click(screen.getByText("Historical trades and candles"));
  fireEvent.change(screen.getByLabelText("Historical data"), { target: { value: "window" } });
  fireEvent.click(screen.getByRole("button", { name: "Preview data window" }));
  await screen.findByText(/1985 bytes/);
  screen.getByText(/1 unmatched/);
  screen.getByText(/Prices only/);
  expect(request).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Import this window" }));
  const download = await screen.findByRole("link", { name: "Download imported window" });
  expect(download.getAttribute("href")).toContain("TEST/history-window/" + preview.sha256);
  const [url, options] = request.mock.calls[1];
  expect(url).toBe("/api/v1/markets/prediction/TEST/history-window");
  expect(JSON.parse(String(options.body))).toEqual({sha256: preview.sha256});
  expect(options.headers).toMatchObject({"X-Krellbot-CSRF": "local-token"});
  fireEvent.change(screen.getByLabelText("Kalshi ticker"), { target: { value: "CHANGED" } });
  expect(screen.queryByText(/1985 bytes/)).toBeNull();
});

it.each(["kalshi", "polymarket"] as const)("reports recording bytes and visible gaps for %s before replay", async provider => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  render(<PredictionReplay provider={provider} market_id="TEST" />);
  const text = JSON.stringify({
    format: "krellbot.prediction-recording.v1", provider, market_id: "TEST", source: "Fixture",
    observations: [{ captured_at_ms: 1234 }, { captured_at_ms: 123456 }],
  });
  fireEvent.change(screen.getByLabelText("Import recording"), { target: {files: [{size: text.length, text: async () => text}]} });
  await screen.findByText(new RegExp(text.length + " bytes"));
  screen.getByText(/1 gap over 60 seconds/);
  screen.getByText(/0 of 2 observations have an order book/);
  expect(request).not.toHaveBeenCalled();
});

function windowSummary(url: string) {
  const query = new URL(url, "http://localhost").searchParams;
  const coverage = { first_ms: null, last_ms: null, sources: ["historical"], complete: true, gaps: [] };
  return {
    market_id: "TEST", sha256: "a".repeat(64), bytes: 512, trade_count: 0, candle_count: 0,
    aligned_trades: 0, unmatched_trades: 0, outside_trades: 0, origin: "Public", realism: "prices_only",
    period_minutes: Number(query.get("period_minutes")), gap_count: 0, uncovered_ms: [],
    coverage: { trades: coverage, candles: coverage },
    start_ts: Number(query.get("start_ts")), end_ts: Number(query.get("end_ts")),
  };
}

it("keeps keyboard focus on the download link after an import replaces the button", async () => {
  let preview: ReturnType<typeof windowSummary> | null = null;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (options.method !== "POST") preview = windowSummary(url);
    return Response.json(preview);
  }));
  render(<KalshiHistory market="TEST" />);
  fireEvent.click(screen.getByText("Historical trades and candles"));
  fireEvent.change(screen.getByLabelText("Historical data"), { target: { value: "window" } });
  fireEvent.click(screen.getByRole("button", { name: "Preview data window" }));
  const importing = await screen.findByRole("button", { name: "Import this window" });
  importing.focus();
  fireEvent.click(importing);
  const download = await screen.findByRole("link", { name: "Download imported window" });
  expect(document.activeElement).toBe(download);
});

it("asks for a shorter range when the window is too large to import", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code: "price_window_unavailable" } }, { status: 413 })));
  render(<KalshiHistory market="TEST" />);
  fireEvent.click(screen.getByText("Historical trades and candles"));
  fireEvent.change(screen.getByLabelText("Historical data"), { target: { value: "window" } });
  fireEvent.click(screen.getByRole("button", { name: "Preview data window" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/shorter range or a longer candle interval/);
});

function openWindowPreview() {
  render(<KalshiHistory market="TEST" />);
  fireEvent.click(screen.getByText("Historical trades and candles"));
  fireEvent.change(screen.getByLabelText("Historical data"), { target: { value: "window" } });
  fireEvent.click(screen.getByRole("button", { name: "Preview data window" }));
}

it("re-enables a failed import and returns focus to it, since confirming again is safe", async () => {
  let preview: ReturnType<typeof windowSummary> | null = null;
  let imports = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (options.method !== "POST") preview = windowSummary(url);
    else if (++imports === 1) return Response.json({ error: { code: "price_window_unavailable" } }, { status: 409 });
    return Response.json(preview);
  }));
  openWindowPreview();
  const importing = await screen.findByRole<HTMLButtonElement>("button", { name: "Import this window" });
  importing.focus();
  fireEvent.click(importing);
  expect((await screen.findByRole("alert")).textContent)
    .toBe("Could not confirm the import. Try again, or preview the window again if this keeps happening.");
  const retry = screen.getByRole<HTMLButtonElement>("button", { name: "Import this window" });
  expect(retry.disabled).toBe(false);
  expect(document.activeElement).toBe(retry);
  fireEvent.click(retry);
  await screen.findByRole("link", { name: "Download imported window" });
  expect(imports).toBe(2);
});

it("counts in plain words, singular or plural", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const summary = windowSummary(url);
    return Response.json({
      ...summary, trade_count: 1, candle_count: 1, aligned_trades: 1, outside_trades: 1, gap_count: 1,
      uncovered_ms: [[summary.start_ts * 1000, summary.end_ts * 1000]],
      coverage: { trades: summary.coverage.trades, candles: { ...summary.coverage.candles, complete: false } },
    });
  }));
  openWindowPreview();
  const preview = await screen.findByRole("region", { name: "Data window preview" });
  const text = preview.textContent ?? "";
  expect(text).toContain("512 bytes");
  expect(text).toContain("60-minute candles");
  expect(text).toContain("1 candle · 1 trade · 1 matched to a candle · 0 unmatched");
  expect(text).toContain("1 trade at the start time or after the end time is kept in the file but not counted.");
  expect(text).toContain("1 interval without a candle");
  expect(text).toContain("A trade at a candle's closing time belongs to that candle.");
  expect(text).toContain("Some pages missing");
  expect(text).toContain("All pages read");
  expect(text).not.toMatch(/Pagination|Partial pages|aligned|1 candles|1 trades/);
});

it.each([
  ["a summary missing its coverage", (url: string) => Response.json({ ...windowSummary(url), coverage: null })],
  ["an empty reply", () => Response.json(null)],
  ["a reply that is not JSON", () => new Response("{", { headers: { "Content-Type": "application/json" } })],
])("shows a plain message for %s", async (_, reply) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => reply(url)));
  openWindowPreview();
  expect((await screen.findByRole("alert")).textContent).toBe("Could not verify this window.");
});

it("says whether one observation has an order book", () => {
  render(<RecordingCoverage raw="{}" frames={[{ captured_at_ms: 1, book: {} }]} />);
  screen.getByText(/1 of 1 observation has an order book/);
  screen.getByText(/0 gaps over 60 seconds/);
});
