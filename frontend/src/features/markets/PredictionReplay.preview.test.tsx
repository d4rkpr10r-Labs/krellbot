import { Profiler } from "react";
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
const checked=(bytes:number,patch?:object)=>Response.json({...pack.market,source:"Fixture",sha256:hash,bytes,
  observation_count:2,first_ms:1000,last_ms:70000,book_count:1,gaps_over_60s:1,...patch});

const read=(body:unknown)=>typeof body==="string"?Promise.resolve(body):new Promise<string>(resolve=>{
  const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.readAsText(body as Blob);
});

async function open(large:boolean,patch?:object){
  const raw=(large?" ".repeat(2*1024*1024):"")+JSON.stringify(tape);
  const file=large?new File([raw],"archive.json"):{size:raw.length,text:async()=>raw};
  const post=vi.fn(async(path:string,_:RequestInit)=>path.endsWith("/preview")
    ? checked(file.size,patch) : Response.json({error:{message:"End replay"}},{status:400}));
  vi.stubGlobal("fetch",post);
  render(<PredictionReplay {...pack.market} saved={saved}/>);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[file]}});
  const button=()=>screen.getByRole("button",{name:"Preview recording"}) as HTMLButtonElement;
  // A large file is not read in the browser, so it can be checked the instant it is chosen.
  if(large) expect(button().disabled).toBe(false);
  await screen.findByRole("button",{name:"Replay recording"});
  expect(post).not.toHaveBeenCalled();
  await waitFor(()=>expect(button().disabled).toBe(false));
  fireEvent.click(button());
  expect(post).toHaveBeenCalledTimes(1);
  return {raw,post};
}

it.each([false,true])("previews original bytes and binds the replay digest and queue, large %s",async large=>{
  const {raw,post}=await open(large);
  await screen.findByText(hash);
  const section=within(screen.getByRole("region",{name:"Recording preview"}));
  section.getByText(new RegExp(`^Checked by the workstation · ${raw.length} bytes · 1 gap over 60 seconds$`));
  section.getByText(/1 of 2 observations has an order book/);
  section.getByText(/1970-01-01T00:00:01.000Z to 1970-01-01T00:01:10.000Z/);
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

it("names the workstation's refusal instead of blaming the file",async()=>{
  const busy="Another recording import is still running.";
  vi.stubGlobal("fetch",vi.fn(async()=>Response.json({error:{code:"import_busy",message:busy}},{status:409})));
  render(<PredictionReplay {...pack.market} saved={saved}/>);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[new File([" ".repeat(2*1024*1024)],"a.json")]}});
  fireEvent.click(screen.getByRole("button",{name:"Preview recording"}));
  expect((await screen.findByRole("alert")).textContent).toBe(busy);
});

it("loads a small file that starts with a byte order mark and checks it without the mark",async()=>{
  const text=JSON.stringify(tape);
  const bytes=new Uint8Array([0xef,0xbb,0xbf,...new TextEncoder().encode(text)]);
  const post=vi.fn(async(_:string,_init:RequestInit)=>checked(text.length));
  vi.stubGlobal("fetch",post);
  render(<PredictionReplay {...pack.market} saved={saved}/>);
  fireEvent.change(screen.getByLabelText("Import recording"),
    {target:{files:[{size:bytes.length,arrayBuffer:async()=>bytes.buffer}]}});
  fireEvent.click(await screen.findByRole("button",{name:"Preview recording"}));
  await screen.findByText(hash);
  expect(post.mock.calls[0][1].body).toBe(text);
  expect(screen.queryByRole("alert")).toBeNull();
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

/** A browser may paint any commit, so focus must be on the summary in the commit that first shows it. */
it("moves focus from the pressed button to the checked summary, but never from elsewhere",async()=>{
  const file=new File([" ".repeat(2*1024*1024)],"a.json");
  const post=vi.fn(async()=>checked(file.size));
  vi.stubGlobal("fetch",post);
  const commits:{shown:boolean;focused:boolean}[]=[];
  render(<><button type="button">Elsewhere</button>
    <Profiler id="replay" onRender={()=>{
      const region=screen.queryByRole("region",{name:"Recording preview"});
      commits.push({shown:region!==null,focused:region!==null&&document.activeElement===region});
    }}><PredictionReplay {...pack.market} saved={saved}/></Profiler></>);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[file]}});
  const button=screen.getByRole("button",{name:"Preview recording"});
  button.focus();
  fireEvent.click(button);
  await screen.findByText(hash);
  expect(commits.find(commit=>commit.shown)).toEqual({shown:true,focused:true});
  const again=screen.getByRole("button",{name:"Preview recording"}) as HTMLButtonElement;
  await waitFor(()=>expect(again.disabled).toBe(false));
  fireEvent.click(again);
  // The earlier summary is withdrawn while the file is checked again.
  expect(post).toHaveBeenCalledTimes(2);
  expect(screen.queryByText(hash)).toBeNull();
  screen.getByRole("button",{name:"Elsewhere"}).focus();
  await screen.findByText(hash);
  expect(document.activeElement?.textContent).toBe("Elsewhere");
});

it("abandons a check that is still running when its screen closes",async()=>{
  let signal:AbortSignal|undefined;
  vi.stubGlobal("fetch",vi.fn((_:string,init:RequestInit)=>{signal=init.signal??undefined;return new Promise<Response>(()=>{});}));
  const {unmount}=render(<PredictionReplay {...pack.market} saved={saved}/>);
  fireEvent.change(screen.getByLabelText("Import recording"),{target:{files:[new File([" ".repeat(2*1024*1024)],"a.json")]}});
  fireEvent.click(screen.getByRole("button",{name:"Preview recording"}));
  // While it runs, no other file can be chosen or cleared, so its answer can only be for this file.
  expect((screen.getByLabelText("Import recording") as HTMLInputElement).disabled).toBe(true);
  expect((screen.getByRole("button",{name:"Clear recording"}) as HTMLButtonElement).disabled).toBe(true);
  expect(signal?.aborted).toBe(false);
  unmount();
  expect(signal?.aborted).toBe(true);
});
