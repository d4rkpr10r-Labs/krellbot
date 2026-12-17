import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { PredictionPack } from "./PredictionPack";
import { PredictionReplay } from "./PredictionReplay";

const pack: PredictionPack = {
  schema_version: 2, asset_class: "event_contract", id: "test-price",
  market: { provider: "kalshi", market_id: "TEST" },
  forecast: { probability_yes: "0.71", source: "Fixture", input_version: "manual-v1", as_of_ms: 900, expires_at_ms: 3000 },
  minimum_edge: "0.0300", leg_policy: "best_edge",
  entry: { kind: "threshold", leg: "yes", max_price: "0.50" },
  risk: { per_order_contracts: "2.5", per_market_capital: "12", per_run_capital: "12", max_loss: "12", max_open_markets: 1 },
};
const recording = {
  format: "krellbot.prediction-recording.v1", provider: "kalshi", market_id: "TEST", source: "Fixture",
  observations: [{ captured_at_ms: 1000 }, { captured_at_ms: 2000 }],
};

function upload(label: string, value: unknown) {
  const text = JSON.stringify(value);
  const file = Object.assign(new File([text], "file.json"), { text: async () => text });
  fireEvent.change(screen.getByLabelText(label), { target: { files: [file] } });
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("compares a builder pack and file on one recording, with a synchronized decision scrubber", async () => {
  const requests: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path, opts) => {
    if (path !== "/api/v1/prediction-replay") throw new Error("Replay only");
    const body = JSON.parse(opts.body);
    requests.push(body);
    const id = body.strategy.pack.id;
    return Response.json({
      label: "Replay of recorded data", observation_count: 2, gaps_over_60s: 0, pack_id: id,
      account: { funding: "12", cash: "12", fees: "0", realized_pnl: "0", positions: [] },
      events: recording.observations.map(({ captured_at_ms }, i) => ({
        at_ms: captured_at_ms, status: "no_trade", reason: "ask_above_threshold", cash: "12",
        quotes: { yes_asks: i ? "0.52" : "0.53", yes_bids: "0.40", no_asks: "0.6" },
      })),
      sha256: "recording-digest", strategy_sha256: id, net_pnl: "0",
    });
  }));
  render(<PredictionReplay provider="kalshi" market_id="TEST" replayPack={pack} />);
  expect(screen.getByText("Record and replay observations")).toBe(document.activeElement);
  upload("Import recording", recording);
  fireEvent.click(await screen.findByRole("button", {name: "Replay recording"}));
  const slider = await screen.findByRole("slider");
  fireEvent.change(slider, { target: { value: "2" } });
  expect(screen.getByText("Ask 0.52")).toBeDefined();
  fireEvent.change(screen.getByLabelText("Recorded price path"), { target: { value: "no" } });
  expect(screen.getByText("Ask 0.6")).toBeDefined();
  fireEvent.click(screen.getByRole("button", {name: "Pin as baseline"}));
  const other = { ...pack, id: "other", minimum_edge: "0.04" };
  upload("Replay pack file", other);
  await screen.findByText(/other · Kalshi/);
  fireEvent.click(screen.getByRole("button", {name: "Replay recording"}));
  const table = await screen.findByRole("table", { name: /Same recording/ });
  expect(within(table).getByText(/Baseline · test-price/)).toBeDefined();
  expect(within(table).getByText(/Replay · other/)).toBeDefined();
  expect(requests).toEqual([{ recording, strategy: { pack } }, { recording, strategy: { pack: other } }]);
  fireEvent.click(screen.getByRole("button", {name: "Clear recording"}));
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText("Clear baseline")).toBeNull();
});

it("rejects packs for other contracts or later forecasts before starting the replay", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<PredictionReplay provider="kalshi" market_id="TEST" />);
  fireEvent.click(screen.getByText("Record and replay observations"));
  upload("Import recording", recording);
  fireEvent.change(await screen.findByLabelText("Replay strategy"), { target: { value: "pack" } });
  upload("Replay pack file", { ...pack, market: { provider: "kalshi", market_id: "OTHER" } });
  await screen.findByText(/match the recorded provider/);
  upload("Replay pack file", { ...pack, forecast: { ...pack.forecast, as_of_ms: 1001 } });
  await screen.findByText(/available and unexpired/);
  expect((screen.getByRole("button", {name: "Replay recording"}) as HTMLButtonElement).disabled).toBe(true);
  expect(fetch).not.toHaveBeenCalled();
});
