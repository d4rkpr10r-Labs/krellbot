import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { clearCsrf, redeemBootstrap } from "../../session";
import { PredictionReplay } from "./PredictionReplay";
import { ReplayHistory } from "./ReplayHistory";

afterEach(() => { cleanup(); clearCsrf(); vi.unstubAllGlobals(); });

const base = "/api/v1/prediction-replay/history";
const reference = "a".repeat(64);
const title = "Replay " + reference.slice(0,12);
const fixture = {
  reference, provider:"kalshi", market_id:"KXDOME", funding:"20", currency:"USD",
  evidence:{format:"krellbot.prediction-evidence.v1", kind:"exact", pack_sha256:reference,
    scenario_sha256:reference, recording_sha256:reference, effective_pack_sha256:reference,
    metadata_sha256:reference, ordered_decisions_sha256:reference, cash_sha256:reference,
    scenario:{changes:{}}, metadata:{provider:"kalshi", market_id:"KXDOME", observation_count:2}},
  steps:[
    {at_ms:5000, status:"waiting", reason:"awaiting_post_intent_book", cash:"20", intent:"buy_yes",
      limit:"0.45", requested:"2", ask:"0.45", size:"10", cost:null, fee:null, filled:null, position:null},
    {at_ms:6000, status:"filled", reason:"forecast_exceeds_estimated_cost", intent:"buy_yes", limit:"0.45",
      requested:"2", ask:"0.44", size:"9", filled:"2", fee:"0.035", cost:"0.88", cash:"19.085", position:"open"},
  ],
};

async function start(result=fixture) {
  const request = vi.fn(async (path:string, init:RequestInit) => {
    if (path.endsWith("/session/bootstrap")) return Response.json({csrf_token:"fixture"});
    if (init.method!=="POST") return Response.json([reference]);
    return Response.json(result);
  });
  vi.stubGlobal("fetch",request);
  await redeemBootstrap("test");
  request.mockClear();
  render(<ReplayHistory />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Replay history"));
  const open = await screen.findByRole("button",{name:title});
  expect(request).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/KXDOME/)).toBeNull();
  fireEvent.click(open);
  return request;
}

it("keeps runs closed and opens decisions separately after the local rerun", async () => {
  const request = await start();
  const step = await screen.findByText(/^Decision 2 /);
  expect(request).toHaveBeenLastCalledWith(base+"/"+reference,expect.objectContaining({
    method:"POST",headers:{"X-Krellbot-CSRF":"fixture"},
  }));
  expect(step.closest("details")?.open).toBe(false);
  fireEvent.click(step);
  const detail = step.closest("details")!.textContent;
  for (const field of ["Buy YES","0.45","0.44","9","0.035","0.88","19.085","Settlement unknown"]) {
    expect(detail).toContain(field);
  }
  expect(screen.getByText(/^Decision 1 /).closest("details")?.textContent).toContain("Unknown");
});

it("withholds another run's response", async () => {
  await start({...fixture,reference:"b".repeat(64)});
  expect((await screen.findByRole("alert")).textContent).toMatch(/unverified/i);
  expect(screen.queryByText(/KXDOME/)).toBeNull();
});

it("only retains replay inputs with explicit consent and includes the exact file", async () => {
  const request = vi.fn(async (path:string, init:RequestInit) =>
    Response.json(path.endsWith("/session/bootstrap") ? {csrf_token:"fixture"} : {
      reference,events:[],account:{cash:"19.085",fees:"0.035",realized_pnl:"0"},evidence:fixture.evidence,
    }));
  vi.stubGlobal("fetch",request);
  await redeemBootstrap("test");
  render(<PredictionReplay provider="kalshi" market_id="KXDOME" />);
  const raw = JSON.stringify({format:"krellbot.prediction-recording.v1", provider:"kalshi",market_id:"KXDOME",
    source:"Fixture",observations:[{captured_at_ms:5000},{captured_at_ms:6000}]});
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[{size:raw.length,text:async()=>raw}]}});
  const keep = await screen.findByLabelText("Keep this replay in local history");
  expect((keep as HTMLInputElement).checked).toBe(false);
  fireEvent.click(keep);
  fireEvent.submit(keep.closest("form")!);
  expect(await screen.findByText(/Saved in Replay history/)).toBeDefined();
  const [path,options]=request.mock.calls.at(-1)!;
  expect(path).toBe(base);
  expect(options.body).toEqual(expect.stringContaining("\n"+raw));
  expect(options.body).not.toContain("remember");
  expect((keep as HTMLInputElement).checked).toBe(false);
  fireEvent.submit(keep.closest("form")!);
  expect(request.mock.calls.at(-1)?.[0]).toBe("/api/v1/prediction-replay");
  await screen.findByText("Estimated fees");
  fireEvent.click(keep);
  expect((keep as HTMLInputElement).checked).toBe(true);
  fireEvent.change(screen.getByLabelText("Forecast source"),{target:{value:"Another source"}});
  expect((keep as HTMLInputElement).checked).toBe(false);
});
