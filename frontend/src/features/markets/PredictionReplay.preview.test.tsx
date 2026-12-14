import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionReplay } from "./PredictionReplay";
import type { PredictionPack } from "./PredictionPack";

vi.mock("../../session",()=>({getCsrf:()=>"local-preview"}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const pack:PredictionPack={
  schema_version:2,asset_class:"event_contract",id:"trial",minimum_edge:"0.02",leg_policy:"best_edge",
  market:{provider:"kalshi",market_id:"KX"},
  forecast:{probability_yes:"0.84",source:"station",input_version:"2",as_of_ms:1,expires_at_ms:1000000},
  risk:{per_order_contracts:"2",per_market_capital:"10",per_run_capital:"14",max_loss:"4",max_open_markets:1},
};
const saved={pack,pack_revision:"1".repeat(64)};
const tape={format:"krellbot.prediction-recording.v1",...pack.market,source:"Fixture",
  observations:[{captured_at_ms:1000,book:{}},{captured_at_ms:70000,book:null}]};
const hash="a".repeat(64);

const read=(body:unknown)=>typeof body==="string"?Promise.resolve(body):new Promise<string>(resolve=>{
  const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.readAsText(body as Blob);
});

async function open(large:boolean,patch?:object){
  const raw=(large?" ".repeat(2*1024*1024):"")+JSON.stringify(tape);
  const file=large?new File([raw],"archive.json"):{size:raw.length,text:async()=>raw};
  const post=vi.fn(async(path:string,init:RequestInit)=>{
    if(!path.endsWith("/preview")) return Response.json({error:{message:"End replay"}},{status:400});
    return Response.json({...pack.market,source:"Fixture",sha256:hash,bytes:file.size,observation_count:2,
      first_ms:1000,last_ms:70000,book_count:1,gaps_over_60s:1,...patch});
  });
  vi.stubGlobal("fetch",post);
  render(<PredictionReplay {...pack.market} saved={saved}/>);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[file]}});
  await screen.findByRole("button",{name:"Replay recording"});
  expect(post).not.toHaveBeenCalled();
  const button=screen.getByRole("button",{name:"Preview recording"}) as HTMLButtonElement;
  await waitFor(()=>expect(button.disabled).toBe(false));
  fireEvent.click(button);
  expect(post).toHaveBeenCalledTimes(1);
  return {raw,post};
}

it.each([false,true])("previews original bytes and binds the replay digest and queue, large %s",async large=>{
  const {raw,post}=await open(large);
  await screen.findByText(hash);
  const section=within(screen.getByRole("region",{name:"Recording preview"}));
  section.getByText(/1 gap over 60 seconds/);
  section.getByText(/1 of 2 observations contain a book/);
  section.getByText(/1970-01-01T00:01:10.000Z/);
  const [url,init]=post.mock.calls[0];
  expect(url).toBe("/api/v1/prediction-replay/preview");
  expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("local-preview");
  expect(await read(init.body)).toBe(raw);
  fireEvent.click(screen.getByLabelText("Simulate queue and latency"));
  fireEvent.click(screen.getByRole("button",{name:"Replay recording"}));
  await screen.findByText("End replay");
  const [path,options]=post.mock.calls[1];
  expect(path).toBe("/api/v1/prediction-replay"+(large?"/import":""));
  const payload=await read(options.body);
  expect(payload).toContain(raw);
  expect(JSON.parse(payload.split("\n")[0])).toMatchObject({strategy:saved,recording_sha256:hash,
    execution:{queue_ahead:"0",latency_ms:0}});
  fireEvent.click(screen.getByRole("button",{name:"Clear recording"}));
  expect(screen.queryByText(hash)).toBeNull();
});

it.each([{book_count:3},{market_id:"OTHER"},{sha256:null},{bytes:1},{gaps_over_60s:-1},{last_ms:0}])(
  "never shows the digest of an inconsistent large preview %j",async bad=>{
    await open(true,bad);
    await screen.findByRole("alert");
    expect(screen.queryByText(hash)).toBeNull();
  });

it("a failed replacement cannot replay the previously checked file",async()=>{
  await open(true);
  await screen.findByText(hash);
  const file={size:1,arrayBuffer:async()=>new Uint8Array([255]).buffer};
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[file]}});
  await screen.findByRole("alert");
  expect(screen.queryByText(hash)).toBeNull();
  expect(screen.queryByRole("button",{name:"Replay recording"})).toBeNull();
});

it("withholds replay of a large file after inspecting a single frame",async()=>{
  const {post}=await open(true,{observation_count:1,last_ms:1000,gaps_over_60s:0});
  await screen.findByText(hash);
  screen.getByText(/at least two observations to run a replay/);
  expect(screen.queryByRole("button",{name:"Replay recording"})).toBeNull();
  expect(post).toHaveBeenCalledTimes(1);
});

it("refuses conflicting operator evidence before replay",async()=>{
  const {post}=await open(true);
  await screen.findByText(hash);
  fireEvent.change(screen.getByLabelText(/Expected recording SHA/),{target:{value:"b".repeat(64)}});
  fireEvent.click(screen.getByRole("button",{name:"Replay recording"}));
  await screen.findByText(/Recording SHA-256 does not match/);
  expect(post).toHaveBeenCalledTimes(1);
});
