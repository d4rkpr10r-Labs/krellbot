import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { clearCsrf, redeemBootstrap } from "../../session";
import { PredictionReplay } from "./PredictionReplay";

afterEach(() => {
  cleanup();
  clearCsrf();
  vi.unstubAllGlobals();
});

it("captures dated observations, submits the dated strategy with CSRF and shows the simulated outcome", async () => {
  let captures = 0;
  const posts: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit) => {
    if (path.endsWith("/session/bootstrap")) return Response.json({ csrf_token: "fixture-csrf" });
    if (path === "/api/v1/markets/prediction/12/observation?provider=polymarket") {
      captures++;
      return Response.json({
        format: "krellbot.prediction-recording.v1", provider: "polymarket",
        market_id: "12", source: "Fixture", observations: [{ captured_at_ms: 1000 * captures }],
      });
    }
    if (path !== "/api/v1/prediction-replay") throw new Error("Unexpected route");
    posts.push(options);
    return Response.json({
      label: "Replay of recorded data", observation_count: 2, gaps_over_60s: 0,
      account: { cash: "99.50", fees: "0.01", realized_pnl: "0" }, pending_at_end: false,
      events: [{ at_ms: 1000, status: "waiting", reason: "awaiting_post_intent_book" }],
      fill_model: "fill fixture", fee_model: "fee fixture", sha256: "recording digest", strategy_sha256: "strategy digest",
    });
  }));
  await redeemBootstrap("fixture");
  render(<PredictionReplay provider="polymarket" market_id="12" />);
  fireEvent.click(screen.getByText("Record and replay observations"));
  expect(screen.queryByRole("button", { name: "Replay recording" })).toBeNull();
  const capture = screen.getByRole("button", { name: "Capture observation" });
  fireEvent.click(capture);
  await screen.findByText(/Captured source Fixture .* 1 observation/);
  fireEvent.click(capture);
  await screen.findByText(/Captured source Fixture .* 2 observations/);
  for (const [label, value] of [
    ["YES probability", "0.75"], ["Forecast source", "Fixture forecast"],
    ["Forecast observed", "1970-01-01T00:00:00"], ["Forecast expires", "1970-01-01T01:00:00"],
  ]) fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Replay recording" }));
  await screen.findByRole("heading", { name: "Replay of recorded data" });
  expect(screen.getByText("99.50")).toBeDefined();
  expect(screen.getByText(/awaiting post intent book/)).toBeDefined();
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({
    method: "POST", credentials: "same-origin", redirect: "error",
    headers: { "X-Krellbot-CSRF": "fixture-csrf" },
  });
  const body = JSON.parse(String(posts[0].body));
  expect(body.strategy).toMatchObject({
    source: "Fixture forecast", probability_yes: "0.75",
    as_of_ms: new Date("1970-01-01T00:00:00").getTime(), expires_at_ms: new Date("1970-01-01T01:00:00").getTime(),
  });
  expect(body.recording.observations.map((r: { captured_at_ms: number }) => r.captured_at_ms)).toEqual([1000, 2000]);
  fireEvent.change(screen.getByLabelText("YES probability"), { target: { value: "0.5" } });
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Replay of recorded data" })).toBeNull());
});

it("refuses a repeated observation from an offline fixture", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({
    format: "krellbot.prediction-recording.v1", provider: "kalshi", market_id: "TEST", source: "Fixture",
    observations: [{ captured_at_ms: 42 }],
  })));
  render(<PredictionReplay provider="kalshi" market_id="TEST" />);
  fireEvent.click(screen.getByText("Record and replay observations"));
  fireEvent.click(screen.getByRole("button", { name: "Capture observation" }));
  await screen.findByText(/Captured source Fixture .* 1 observation/);
  fireEvent.click(screen.getByRole("button", { name: "Capture observation" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Wait for a newer observation");
  expect(screen.queryByRole("button", { name: "Replay recording" })).toBeNull();
});
