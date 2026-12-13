import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { clearCsrf, redeemBootstrap } from "../../session";
import type { PredictionPack } from "./PredictionPack";
import { PredictionReplay } from "./PredictionReplay";

afterEach(() => { cleanup(); clearCsrf(); vi.unstubAllGlobals(); });

const pack: PredictionPack = {
  schema_version: 2, asset_class: "event_contract", id: "demo", minimum_edge: "0.02", leg_policy: "best_edge",
  market: { provider: "kalshi", market_id: "KX" },
  forecast: { probability_yes: "0.84", source: "station", input_version: "2", as_of_ms: 1, expires_at_ms: 1000000 },
  risk: { per_order_contracts: "2", per_market_capital: "10", per_run_capital: "14", max_loss: "4", max_open_markets: 1 },
};
const evidence = {
  format: "krellbot.prediction-evidence.v1", kind: "exact", pack_sha256: "1".repeat(64),
  recording_sha256: "2".repeat(64), scenario_sha256: "3".repeat(64),
  effective_pack_sha256: "1".repeat(64), ordered_decisions_sha256: "5".repeat(64),
  cash_sha256: "6".repeat(64), metadata_sha256: "7".repeat(64),
  scenario: {changes: {}}, metadata: {},
};

it("compares the completed saved replay and reruns its first dispute locally", async () => {
  const saved = {pack, pack_revision: evidence.pack_sha256};
  const recording = {format: "krellbot.prediction-recording.v1", ...pack.market, source: "Fixture",
    observations: [{captured_at_ms: 1000}, {captured_at_ms: 2000}]};
  const calls: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit) => {
    if (path.endsWith("/session/bootstrap")) return Response.json({csrf_token: "fixture-csrf"});
    if (path !== "/api/v1/prediction-replay") throw new Error("Unexpected route");
    calls.push(options);
    if (calls.length === 1) return Response.json({
      label: "Replay of recorded data", observation_count: 2, gaps_over_60s: 0,
      account: {cash:"2", fees:"0", realized_pnl:"0"}, events: [], evidence,
    });
    if (calls.length === 2) return Response.json({
      version:1, run_id:"demo", total:2, same:1, paper_count:1, replay_count:2,
      counts:{data:0, timing:0, gate:0, fill:0, cost:0, settlement:0, unmatched:1},
      first_difference: {index:1, categories:["unmatched"], paper:null, replay:{
        ...pack.market, event:"KX", at_ms:2000, status:"waiting", reason:"awaiting_post_intent_book", pack_revision:saved.pack_revision,
      }},
    });
    return Response.json({
      index:1, scenario_sha256:evidence.scenario_sha256,
      event:{at_ms:2000,status:"waiting",reason:"awaiting_post_intent_book"},
      balance:{cash:"2",fees:"0",realized_pnl:"0"},
    });
  }));
  await redeemBootstrap("test");
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"), {target:{files:[{size:200, text:async () => JSON.stringify(recording)}]}});
  fireEvent.click(await screen.findByRole("button", {name:"Replay recording"}));
  fireEvent.click(await screen.findByRole("button", {name:"Why different?"}));
  expect(await screen.findByText("First difference at index 1")).toBeDefined();
  expect(screen.getByText(/Paper evidence unavailable/)).toBeDefined();
  expect(screen.getByText("Unmatched").parentElement?.textContent).toContain("1 / 2");
  fireEvent.click(screen.getByRole("button", {name:"Rerun decision 1"}));
  expect(await screen.findByText(/Local rerun at index 1/)).toBeDefined();
  for (const [i, call] of calls.slice(1).entries()) {
    expect(call).toMatchObject({method:"POST",headers:{"X-Krellbot-CSRF":"fixture-csrf"}});
    expect(JSON.parse(String(call.body))).toEqual({recording, strategy:saved, recording_sha256:evidence.recording_sha256,
      comparison:{scenario_sha256:evidence.scenario_sha256, ...(i === 1 && {rerun_index:1})}});
  }
  fireEvent.click(screen.getByLabelText("Try a variant"));
  expect(screen.queryByText("First difference at index 1")).toBeNull();
});

it("refuses inconsistent coverage, malformed decisions and incomplete reruns", async () => {
  const {EventDifference} = await import("./EventDifference");
  const saved = {pack, pack_revision:evidence.pack_sha256};
  const report = {
    version:1, run_id:"demo", total:2, same:2, paper_count:0, replay_count:2,
    counts:{data:0, timing:0, gate:0, fill:0, cost:0, settlement:0, unmatched:2}, first_difference:null,
  };
  const responses = [
    report,
    {...report, same:0, first_difference:{index:0, categories:["unmatched"], paper:null, replay:{status:42}}},
    {...report, paper_count:2, counts:{...report.counts, unmatched:0}},
    {index:0, scenario_sha256:evidence.scenario_sha256, event:{reason:"waiting"}, balance:{}},
  ];
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(responses.shift())));
  render(<EventDifference evidence={{...evidence, kind:"exact", format:"krellbot.prediction-evidence.v1"}}
    strategy={saved} recording="{}" />);
  for (const _ of [0,1]) {
    fireEvent.click(screen.getByRole("button", {name:"Why different?"}));
    expect(await screen.findByText("Comparison evidence unavailable.")).toBeDefined();
    expect(screen.queryByText("All recorded decisions agree")).toBeNull();
  }
  fireEvent.click(screen.getByRole("button", {name:"Why different?"}));
  fireEvent.click(await screen.findByRole("button", {name:"Rerun decision 0"}));
  expect(await screen.findByText("Rerun evidence unavailable.")).toBeDefined();
});
