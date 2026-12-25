import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionReplay } from "./PredictionReplay";
import type { PredictionPack } from "./PredictionPack";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const pack: PredictionPack = {
  schema_version:2, asset_class:"event_contract", id:"demo", minimum_edge:"0.02", leg_policy:"best_edge",
  market:{provider:"kalshi",market_id:"KX"},
  forecast:{probability_yes:"0.84",source:"station",input_version:"2",as_of_ms:1,expires_at_ms:1000000},
  risk:{per_order_contracts:"2",per_market_capital:"10",per_run_capital:"14",max_loss:"4",max_open_markets:1},
};
const saved = {pack,pack_revision:"1".repeat(64)};
const recording = {format:"krellbot.prediction-recording.v1", ...pack.market, source:"Fixture",
  observations:[{captured_at_ms:1000},{captured_at_ms:2000}]};

it("keeps queue changes opt in and binds Why different to the same execution assumptions", async () => {
  const requests: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_: string, init: RequestInit) => {
    requests.push(init);
    const body = JSON.parse(String(init.body));
    if (body.comparison) return Response.json({error:{message:"No comparison available"}}, {status:400});
    return Response.json({
      label:"Replay of recorded data", observation_count:2, gaps_over_60s:0, account:{cash:"2",fees:"0",realized_pnl:"0"}, events:[],
      evidence:{
        format:"krellbot.prediction-evidence.v1", kind:"exact", pack_sha256:saved.pack_revision,
        recording_sha256:"2".repeat(64), scenario_sha256:"3".repeat(64), effective_pack_sha256:saved.pack_revision,
        ordered_decisions_sha256:"5".repeat(64), cash_sha256:"6".repeat(64), metadata_sha256:"7".repeat(64),
        scenario:{changes:{},execution:body.execution},metadata:{},
      },
    });
  }));
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[{size:200,text:async () => JSON.stringify(recording)}]}});
  const submit = await screen.findByRole("button", {name:"Replay recording"});
  const enable = screen.getByLabelText("Simulate queue and latency");
  expect((enable as HTMLInputElement).checked).toBe(false);
  fireEvent.click(submit);
  expect(await screen.findByText("Exact saved pack")).toBeDefined();
  expect(JSON.parse(String(requests[0].body))).toEqual({recording,strategy:saved});
  fireEvent.click(enable);
  expect(screen.queryByText("Exact saved pack")).toBeNull();
  fireEvent.change(screen.getByLabelText("Contracts ahead"), {target:{value:"9.25"}});
  fireEvent.change(screen.getByLabelText("Order latency (ms)"), {target:{value:"250"}});
  fireEvent.click(submit);
  expect(await screen.findByText(/9.25 contracts ahead · 250 ms latency/)).toBeDefined();
  fireEvent.click(screen.getByRole("button",{name:"Why different?"}));
  expect(await screen.findByText("No comparison available")).toBeDefined();
  for (const request of requests.slice(1)) {
    expect(JSON.parse(String(request.body))).toMatchObject({strategy:saved,execution:{queue_ahead:"9.25",latency_ms:250}});
  }
  fireEvent.click(enable);
  expect(screen.queryByLabelText("Contracts ahead")).toBeNull();
});

it("accepts only the queue sizes the replay API accepts and says the real queue is unknown", async () => {
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[{size:200,text:async () => JSON.stringify(recording)}]}});
  await screen.findByRole("button", {name:"Replay recording"});
  fireEvent.click(screen.getByLabelText("Simulate queue and latency"));
  expect(screen.getByText(/The real queue position and latency are unknown/)).toBeDefined();
  const ahead = screen.getByLabelText("Contracts ahead") as HTMLInputElement;
  const refused = (value: string) => {
    fireEvent.change(ahead, {target:{value}});
    return ahead.validity.patternMismatch;
  };
  for (const value of ["0", "0.00", "9.25", "999999.99", "1000000", "1000000.0", "1000000.00"]) expect(refused(value)).toBe(false);
  for (const value of ["1000000.5", "1000000.01", "1000001", "-1", "01", "1.234", "1e3"]) expect(refused(value)).toBe(true);
});

it("says the assumptions bound each decision, not the whole run", async () => {
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[{size:200,text:async () => JSON.stringify(recording)}]}});
  await screen.findByRole("button", {name:"Replay recording"});
  fireEvent.click(screen.getByLabelText("Simulate queue and latency"));
  expect(screen.getByText(/each decision, not the whole run/)).toBeDefined();
});

it("suppresses incomplete queue evidence and its export", async () => {
  const {ReplayHashes} = await import("./ReplayEvidence");
  render(<ReplayHashes evidence={{
    format:"krellbot.prediction-evidence.v1", kind:"exact", pack_sha256:"1".repeat(64),
    recording_sha256:"2".repeat(64), scenario_sha256:"3".repeat(64), effective_pack_sha256:"1".repeat(64),
    ordered_decisions_sha256:"5".repeat(64), cash_sha256:"6".repeat(64), metadata_sha256:"7".repeat(64),
    scenario:{changes:{}, execution:{queue_ahead:"1", latency_ms:-1}},metadata:{},
  }} />);
  expect(screen.queryByText("Export replay evidence")).toBeNull();
  expect(screen.getByText(/evidence unavailable/)).toBeDefined();
});
