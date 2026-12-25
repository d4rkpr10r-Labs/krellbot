import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionReplay } from "./PredictionReplay";
import type { PredictionPack } from "./PredictionPack";

const pack: PredictionPack = {
  schema_version: 2, asset_class: "event_contract", id: "demo",
  minimum_edge: "0.02", leg_policy: "best_edge",
  market: { provider: "kalshi", market_id: "KX" },
  forecast: {
    probability_yes: "0.84", source: "station", input_version: "2",
    as_of_ms: 1, expires_at_ms: 1000000,
  },
  risk: {
    per_order_contracts: "2", per_market_capital: "10", per_run_capital: "14",
    max_loss: "4", max_open_markets: 1,
  },
};
const saved = { pack, pack_revision: "1".repeat(64) };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("accepts the first click as soon as a large recording is selected", () => {
  const send = vi.fn(() => new Promise<Response>(() => {}));
  vi.stubGlobal("fetch", send);
  render(<PredictionReplay {...pack.market} saved={saved} />);
  const file = new File([new Uint8Array(2 * 1024 * 1024)], "recording.json");
  fireEvent.change(screen.getByLabelText("Import recording"), { target: { files: [file] } });
  const replay = screen.getByRole<HTMLButtonElement>("button", { name: "Replay recording" });
  expect(replay.disabled).toBe(false);
  fireEvent.click(replay);
  expect(send).toHaveBeenCalledTimes(1);
  expect(replay.disabled).toBe(true);
  fireEvent.click(replay);
  expect(send).toHaveBeenCalledTimes(1);
});
