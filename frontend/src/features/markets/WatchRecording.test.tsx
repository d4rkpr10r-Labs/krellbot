import {cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {PredictionReplay} from "./PredictionReplay";
import {Watchlist, useWatchlist} from "./Watchlist";
import type {PredictionPack} from "./PredictionPack";

vi.mock("../../session", () => ({getCsrf: () => "fixture"}));
afterEach(() => {cleanup(); vi.unstubAllGlobals();});

const key = {provider:"polymarket" as const, market_id:"123"};
const pack:PredictionPack = {
  schema_version:2, asset_class:"event_contract", id:"weather", leg_policy:"best_edge", market:key,
  minimum_edge:"0.02", forecast:{as_of_ms:1, expires_at_ms:99999, probability_yes:"0.1", input_version:"manual", source:"test"},
  risk:{max_open_markets:1, per_order_contracts:"2", per_market_capital:"10", per_run_capital:"10", max_loss:"10"},
};
// SHA-256 of the four reviewed bytes "1234".
const sha256 = "03ac674216f3e15c761ee1a5e255f067953623c8b388b4459e13f978d7c846f4";
const meta = {
  ...key, first_sequence:3, last_sequence:4, latest_sequence:4, boundary:"capture_gap",
  first_ms:1000, last_ms:16000, source:"Fixture", book_count:2, observation_count:2, gaps_over_60s:0,
  sha256, bytes:4, native_sha256:"b".repeat(64), rules_sha256:"a".repeat(64),
};
const click = (name:string) => fireEvent.click(screen.getByRole("button", {name}));
function Listing() {
  return <Watchlist watch={useWatchlist()} url={()=>"#"}/>;
}
function replay() {
  render(<PredictionReplay {...key} saved={{pack, pack_revision:"c".repeat(64)}}/>);
  fireEvent.click(screen.getByText("Watched recording"));
}

it("only captures the selected provider on request and shows the local sequence after a failure", async () => {
  const calls:RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, options:RequestInit) => {
    calls.push(options);
    if (url.endsWith("/prediction-watchlist")) return Response.json({items:[{...key,title:"Question",saved_at_ms:1}],
      coverage:{kalshi:0,polymarket:1}});
    expect(url).toBe("/api/v1/prediction-watchlist/capture");
    if (options.method==="POST") return Response.json({attempts:{polymarket:1},captured:0,gaps:1,backlog:{polymarket:0}});
    return Response.json({items:[{...key,latest:{sequence:4,observed_ms:16000,next_due_ms:31000,gap:"read_failed"}}]});
  }));
  render(<Listing/>);
  click("Open watchlist");
  fireEvent.click(await screen.findByText("Watched recording"));
  expect(calls).toHaveLength(1);
  expect(screen.queryByRole("button",{name:"Capture due Kalshi watches"})).toBeNull();
  click("Capture due Polymarket watches");
  await screen.findByText(/1 attempted · 0 captured · gaps 1 · 0 still due/);
  expect(calls[1].headers).toMatchObject({"X-Krellbot-CSRF":"fixture"});
  expect(JSON.parse(String(calls[1].body))).toEqual({polymarket:5});
  click("Check local coverage");
  await screen.findByText(/Sequence 4 · read failed/);
  expect(calls).toHaveLength(3);
});

it.each([{native_sha256:null},{rules_sha256:true},{book_count:3},{first_sequence:2},{latest_sequence:2},
  {market_id:"124"},{boundary:"unknown"},{boundary:["capture_gap"]},{bytes:0},{gaps_over_60s:1}])("refuses malformed coverage %j", async invalid => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({...meta,...invalid})));
  replay();
  click("Review range");
  await screen.findByRole("alert");
  expect(screen.queryByRole("button",{name:"Use in replay"})).toBeNull();
});

it("pins the reviewed range, refuses a changed download and sends the checked digest to replay", async () => {
  const calls:Record<string,unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, options:RequestInit) => {
    expect(options.headers).toMatchObject({"X-Krellbot-CSRF":"fixture"});
    if (url.endsWith("/import")) return Response.json({error:{message:"Test replay reached"}},{status:400});
    expect(url).toBe("/api/v1/prediction-watchlist/recording");
    const body=JSON.parse(String(options.body));
    calls.push(body);
    if(!body.sha256) return Response.json(meta);
    return new Response("1234",{headers:{"X-Recording-SHA256":calls.length===2?"0".repeat(64):sha256}});
  }));
  replay();
  click("Review range");
  await screen.findByText(meta.native_sha256);
  click("Use in replay");
  await screen.findByRole("alert");
  expect(screen.queryByRole("button",{name:"Replay recording"})).toBeNull();
  click("Use in replay");
  await waitFor(()=>expect(screen.getByLabelText(/Expected recording SHA/)).toHaveProperty("value",sha256));
  expect(calls[0]).toEqual(key);
  expect(calls[2]).toEqual({...key,first_sequence:3,last_sequence:4,sha256});
  click("Replay recording");
  await screen.findByText("Test replay reached");
});

it("never silently substitutes another explicit sequence range and invalidates edited coverage", async () => {
  const fetcher = vi.fn(async () => Response.json(meta));
  vi.stubGlobal("fetch",fetcher);
  replay();
  click("Review range");
  await screen.findByText(meta.native_sha256);
  fireEvent.change(screen.getByLabelText("First sequence"),{target:{value:"1"}});
  expect(screen.queryByRole("button",{name:"Use in replay"})).toBeNull();
  click("Review range");
  await screen.findByRole("alert");
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText("Last sequence"),{target:{value:"2"}});
  click("Review range");
  await screen.findByRole("alert");
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("button",{name:"Download recording"})).toBeNull();
});

it.each(["Download recording", "Use in replay"])("refuses same-size altered bytes before %s", async action => {
  const createObjectURL = vi.fn(() => "blob:unexpected");
  vi.stubGlobal("URL", class extends URL { static createObjectURL = createObjectURL; });
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(meta))
    .mockResolvedValueOnce(new Response("1235", {headers:{"X-Recording-SHA256":sha256}}));
  vi.stubGlobal("fetch",fetcher);
  replay();
  click("Review range");
  await screen.findByText(meta.native_sha256);
  click(action);
  expect((await screen.findByRole("alert")).textContent).toContain("Could not verify this recording");
  expect(createObjectURL).not.toHaveBeenCalled();
  expect(screen.queryByRole("button",{name:"Replay recording"})).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(2);
});
