import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { clearCsrf, redeemBootstrap } from "../../session";
import { PredictionRunsPanel } from "./PaperMarkets";

afterEach(() => {
  cleanup();
  clearCsrf();
  vi.unstubAllGlobals();
});

const pack = {
  schema_version: 2, asset_class: "event_contract", id: "example", minimum_edge: "0.02", leg_policy: "best_edge",
  market: { provider: "kalshi", market_id: "KX" },
  forecast: { probability_yes: "0.9000", source: "Dated forecast", input_version: "station-été-2",
    as_of_ms: 1796256000001, expires_at_ms: 1796256120001 },
  risk: { per_order_contracts: "2", per_market_capital: "10.04", per_run_capital: "19.000", max_loss: "4.20", max_open_markets: 1 },
};
const pack_revision = "a".repeat(64);

it("preloads a stopped run and submits all saved fields without a paper command", async () => {
  const posts: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit) => {
    if (path.endsWith("/session/bootstrap")) return Response.json({ csrf_token: "fixture" });
    if (path.endsWith("/runs")) return Response.json({runs: [{
      run_id: pack.id, ...pack.market, ...pack.forecast, minimum_edge: pack.minimum_edge, capital: "4.2", pack, pack_revision,
      state: "stopped", last_decision: null, account: { cash: "4.2", available: "4.2", reserved: "0",
        fees: "0", realized_pnl: "0", positions: [], orders: [] },
    }]});
    posts.push(options);
    expect(path).toBe("/api/v1/prediction-replay");
    return Response.json({error: {message: "End fixture"}}, {status: 400});
  }));
  await redeemBootstrap("test");
  render(<PredictionRunsPanel initiallyOpen />);
  fireEvent.click(await screen.findByText("Replay this pack"));
  for (const value of ["station-été-2", "0.9000", "10.04", "19.000", "4.20", pack_revision]) {
    expect(await screen.findByText(value)).toBeDefined();
  }
  const recording = {format: "krellbot.prediction-recording.v1", ...pack.market, source: "Fixture",
    observations: [{captured_at_ms: 1796256000002}, {captured_at_ms: 1796256000003}]};
  const file = { size: 600, text: async () => JSON.stringify(recording) };
  fireEvent.change(screen.getByLabelText("Import recording"), {target: { files: [file] }});
  fireEvent.click(await screen.findByRole("button", { name: "Replay recording" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].headers).toMatchObject({"X-Krellbot-CSRF": "fixture"});
  expect(JSON.parse(String(posts[0].body))).toEqual({recording, strategy: {pack, pack_revision}});
  expect(await screen.findByText("End fixture")).toBeDefined();
});
