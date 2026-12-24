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
const largeFile = () => new File([" ".repeat(2*1024*1024), '{"observations":[]}'], "observations.json");
const replayed = (count: number) => Response.json({
  source:"recorded", provider:"kalshi", market_id:"KX",
  label:"Replay of recorded data", observation_count:count, gaps_over_60s:0, account:{cash:"2",fees:"0",realized_pnl:"0"},
  events:Array.from({length:count},(_,i)=>({at_ms:i,status:"waiting",reason:"reason_"+i})),
  evidence:{
    format:"krellbot.prediction-evidence.v1", kind:"exact", pack_sha256:saved.pack_revision, recording_sha256:"2".repeat(64),
    scenario_sha256:"3".repeat(64), effective_pack_sha256:saved.pack_revision, ordered_decisions_sha256:"5".repeat(64),
    cash_sha256:"6".repeat(64), metadata_sha256:"7".repeat(64), scenario:{changes:{}}, metadata:{},
  },
});
const STOPPING = "The workstation is stopping. Start it again to replay the recording.";
// A long import answers 200 first and sends whitespace while it runs, so a late refusal ends a 200 body.
const lateRefusal = () => new Response("   " + JSON.stringify({error:{code:"workstation_stopping",message:STOPPING,status:503}}),
  {status:200,headers:{"Content-Type":"application/json"}});

it("sends a large file in slices without loading it as text, pages the result and preserves comparison", async () => {
  const file = largeFile();
  const slices = vi.spyOn(file,"slice");
  const calls: [string,RequestInit][] = [];
  vi.stubGlobal("fetch", vi.fn(async (path:string,init:RequestInit) => {
    calls.push([path,init]);
    if (calls.length > 1) return Response.json({error:{message:"Comparison unavailable."}},{status:400});
    return replayed(10000);
  }));
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[file]}});
  expect(screen.getByText(/about half an hour\. Keep this page open/)).toBeDefined();
  fireEvent.click(await screen.findByRole("button",{name:"Replay recording"}));
  await screen.findByText("Exact saved pack");
  expect(screen.getByText(/observations\.json · 2\.00 MiB · recorded · Kalshi · KX/)).toBeDefined();
  const list = () => screen.getAllByRole("listitem");
  expect(list()).toHaveLength(100);
  // Numbers match the 1-based decision numbers that a rerun uses.
  expect(list()[0].closest("ol")?.start).toBe(1);
  expect(screen.getByText("Decisions 1–100 of 10,000")).toBeDefined();
  const previous = screen.getByRole("button",{name:"Previous decisions"}) as HTMLButtonElement;
  const next = screen.getByRole("button",{name:"Next decisions"}) as HTMLButtonElement;
  expect(previous.disabled).toBe(true);
  fireEvent.click(next);
  expect(list()[0].textContent).toMatch(/reason 100$/);
  expect(list()[0].closest("ol")?.start).toBe(101);
  expect(document.activeElement?.textContent).toBe("Decisions 101–200 of 10,000");
  fireEvent.click(previous);
  expect(list()[0].textContent).toMatch(/reason 0$/);
  for (let page = 1; page < 100; page++) fireEvent.click(next);
  expect(next.disabled).toBe(true);
  expect(document.activeElement?.textContent).toBe("Decisions 9,901–10,000 of 10,000");
  expect(list()).toHaveLength(100);
  expect(list()[99].textContent).toMatch(/reason 9999$/);
  fireEvent.click(screen.getByRole("button",{name:"Why different?"}));
  await screen.findByText("Comparison unavailable.");
  expect(slices.mock.calls.length).toBeGreaterThan(2);
  for (const [path,init] of calls) {
    expect(path).toBe("/api/v1/prediction-replay/import");
    expect(init.body).toBeInstanceOf(Blob);
    const blob = init.body as Blob;
    const text = await new Promise<string>(resolve => {
      const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.readAsText(blob);
    });
    expect(JSON.parse(text.split("\n")[0]).strategy).toEqual(saved);
    expect(text.length-text.indexOf("\n")-1).toBe(file.size);
  }
  fireEvent.click(screen.getByRole("button",{name:"Clear recording"}));
  expect(screen.queryByRole("button",{name:"Replay recording"})).toBeNull();
});

it("starts a new replay at the first page of decisions", async () => {
  const counts = [250, 300];
  vi.stubGlobal("fetch", vi.fn(async () => replayed(counts.shift()!)));
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[largeFile()]}});
  fireEvent.click(await screen.findByRole("button",{name:"Replay recording"}));
  await screen.findByText("Decisions 1–100 of 250");
  fireEvent.click(screen.getByRole("button",{name:"Next decisions"}));
  expect(screen.getByText("Decisions 101–200 of 250")).toBeDefined();
  fireEvent.click(screen.getByRole("button",{name:"Replay recording"}));
  await screen.findByText("Decisions 1–100 of 300");
  expect(screen.getAllByRole("listitem")[0].textContent).toMatch(/reason 0$/);
});

it("shows a refusal that ends a 200 response as an error, in the replay and in the comparison", async () => {
  const responses = [lateRefusal, () => replayed(3), lateRefusal];
  vi.stubGlobal("fetch", vi.fn(async () => responses.shift()!()));
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[largeFile()]}});
  fireEvent.click(await screen.findByRole("button",{name:"Replay recording"}));
  expect((await screen.findByRole("alert")).textContent).toBe(STOPPING);
  expect(screen.queryByText("Exact saved pack")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"Replay recording"}));
  await screen.findByText("Exact saved pack");
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"Why different?"}));
  expect((await screen.findByRole("alert")).textContent).toBe(STOPPING);
  expect(responses).toHaveLength(0);
});
