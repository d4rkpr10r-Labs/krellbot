import {cleanup, fireEvent, render, screen} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {PredictionReplay} from "./PredictionReplay";
import type {PredictionPack} from "./PredictionPack";

vi.mock("../../session", () => ({getCsrf: () => "fixture"}));
afterEach(() => {cleanup(); vi.unstubAllGlobals();});

const key = {provider:"polymarket" as const, market_id:"123"};
const pack:PredictionPack = {
  schema_version:2, asset_class:"event_contract", id:"weather", leg_policy:"best_edge", market:key,
  minimum_edge:"0.02", forecast:{as_of_ms:1, expires_at_ms:99999, probability_yes:"0.1", input_version:"manual", source:"test"},
  risk:{max_open_markets:1, per_order_contracts:"2", per_market_capital:"10", per_run_capital:"10", max_loss:"10"},
};

async function coverage(latest:Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({items:[{...key, latest}]})));
  render(<PredictionReplay {...key} saved={{pack, pack_revision:"c".repeat(64)}}/>);
  fireEvent.click(await screen.findByText("Watched recording"));
  fireEvent.click(await screen.findByRole("button", {name:"Check local coverage"}));
}

const row = {sequence:4, observed_ms:16000, next_due_ms:31000};

it.each([null, "missed_interval"])("never shows a latest capture it could not verify as captured (gap %s)", async gap => {
  await coverage({...row, gap, verified:false});
  expect(await screen.findByText("Latest sequence 4 · the recorded evidence could not be verified · "
    + "1970-01-01T00:00:16.000Z · next due 1970-01-01T00:00:31.000Z")).toBeDefined();
  expect(screen.queryByText(/· captured/)).toBeNull();
});

it.each([[null, "captured"], ["missed_interval", "captured late, after a missed interval"], ["read_failed", "the read failed"]])(
  "keeps the words for a verified or failed latest capture (gap %s)", async (gap, words) => {
    await coverage({...row, gap, verified:gap!=="read_failed"});
    expect(await screen.findByText("Latest sequence 4 · "+words+" · 1970-01-01T00:00:16.000Z · next due 1970-01-01T00:00:31.000Z"))
      .toBeDefined();
  });

it.each([{gap:null, verified:"yes"}, {gap:null, verified:null}, {gap:"read_failed", verified:true}])(
  "reads a verdict that cannot be true as unknown (%o)", async answer => {
    await coverage({...row, ...answer});
    expect((await screen.findByRole("alert")).textContent).toMatch(/what happened is unknown/);
    expect(screen.queryByText(/^Latest sequence/)).toBeNull();
  });
