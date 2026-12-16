import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StrategyReviewCard } from "./StrategyReviewCard";

vi.mock("../../session", () => ({ getCsrf: () => "session-token" }));
const market = { venue: "coinbase", pair: "ETH-USD" };
const snapshot = {
  ...market, review_key: "a".repeat(64), pack_sha256: "b".repeat(64), run_id: "c".repeat(64),
  expected: { from: "2025-12-01", to: "2025-12-31", same_dataset: false, trade_count: 4,
    total_return_pct: 2.34, max_drawdown_pct: 1.5 },
  observed: { match: 20, unknown: 3, decision_differs: 1, bar_missing: 0, signal_gated: 0, signal_without_fill: 0 },
  window: { from_bar_ms: 1, to_bar_ms: 80000000 }, history: [],
};
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("separates expected backtest and observed counts and posts a local decision with CSRF", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(snapshot))
    .mockResolvedValueOnce(Response.json({ ...snapshot, history: [{
      recorded_ms: 90000000, decision: "pause_entries", reason: "Check fees", run_id: snapshot.run_id,
    }] }));
  vi.stubGlobal("fetch", fetcher);
  render(<StrategyReviewCard {...market} />);
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Review strategy" }));
  await screen.findByText(/2025-12-01/);
  screen.getByText(/different dataset/i);
  screen.getByText(/no statistical test applied/i);
  screen.getByText(/Unknown.*3/);
  const pause = screen.getByRole("button", { name: "Record pause entries" });
  expect((pause as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Check fees" } });
  fireEvent.click(pause);
  await screen.findByText(/Check fees/);
  const [path, request] = fetcher.mock.calls[1];
  expect(path).toBe("/api/v1/paper/strategy-review");
  expect(request.headers["X-Krellbot-CSRF"]).toBe("session-token");
  expect(JSON.parse(request.body)).toEqual({
    ...market, decision: "pause_entries", reason: "Check fees", review_key: snapshot.review_key,
  });
  expect(fetcher).toHaveBeenCalledTimes(2);
  screen.getByText(/Pause new buys/);
});

it("never fabricates expectations or reports a stale edit as saved", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ ...snapshot, expected: null, run_id: null }))
    .mockResolvedValueOnce(Response.json({}, { status: 409 }));
  vi.stubGlobal("fetch", fetcher);
  render(<StrategyReviewCard {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Review strategy" }));
  await screen.findByText(/No verified backtest/i);
  fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Look again" } });
  fireEvent.click(screen.getByRole("button", { name: "Record retire" }));
  await screen.findByText(/reload/i);
  expect(screen.queryByText(/saved/i)).toBeNull();
  expect(screen.queryByRole("button", { name: "Record retire" })).toBeNull();
});

it("leaves the paper operation status clear until a review is requested", () => {
  render(<StrategyReviewCard {...market} />);
  expect(screen.queryByRole("status")).toBeNull();
});
