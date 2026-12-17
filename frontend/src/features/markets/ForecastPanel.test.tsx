import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";
vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const scores = {
  n: 3, paired: 2, unmatched: 1, clusters: 2, brier:"0.0433", paired_brier:"0.065", midpoint_brier:"0.25", difference:"0.185",
  interval:["-0.15","0.21"],
  deciles:Array.from({length:10},(_,i)=>i===3?{ n:3, forecast:"0.35",observed:"0.3" }:{n:0,forecast:null,observed:null}),
  spreads: [{n:2,brier:"0.065",midpoint_brier:"0.25"},...Array(2).fill({n:0,brier:null,midpoint_brier:null})],
  pnl:"9000.1234",
};
function setup(bad=false, clusters=2) {
  const posts:unknown[]=[];
  const sha256="e".repeat(64);
  let state="locked";
  const request=vi.fn(async (url:string,init:RequestInit)=>{
    if(init.method==="POST") {
      expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
      posts.push(JSON.parse(String(init.body)));
      state="revealed";
      return Response.json({});
    }
    if(url.endsWith("/scores"))return Response.json({state,sha256,
      train:bad?{}:{...scores,clusters},test:scores,purged:4,test_count:3,cutoff_ms:1700000000000,embargo_ms:0});
    return Response.json({forecasts:[{provider:"kalshi",market_id:"KX-1",horizon:"resolution",outcome:"pending"}]});
  });
  vi.stubGlobal("fetch",request);
  render(<ForecastPanel />);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Forecast evaluation"}));
  return {posts,sha256};
}

it("compares the paired sample, keeps P&L separate and requires deliberate test reveal", async ()=>{
  const {posts,sha256}=setup();
  const train=await screen.findByRole("region",{name:"Training forecasts"});
  expect(train.textContent).toContain("2 of 3");
  expect(train.textContent).toContain("2 event groups");
  expect(train.textContent).toContain("0.065");
  expect(train.textContent).toContain("0.25");
  expect(train.textContent).toContain("−0.15 to 0.21");
  expect(document.body.textContent).not.toContain("9000.1234");
  const calibration=within(train).getByRole("table",{name:"Calibration"});
  expect(within(calibration).getAllByRole("row")).toHaveLength(11);
  expect(calibration.textContent).toContain("35%");
  expect(calibration.textContent).toContain("Unknown");
  expect(screen.queryByText("Test forecasts")).toBeNull();
  const reveal=screen.getByRole("button",{name:"Reveal test scores"}) as HTMLButtonElement;
  expect(reveal.disabled).toBe(true);
  expect(posts).toEqual([]);
  fireEvent.click(screen.getByRole("checkbox",{name:/finished fitting/i}));
  fireEvent.click(reveal);
  await screen.findByRole("region",{name:"Test forecasts"});
  expect(posts).toEqual([{reveal:sha256}]);
});

it("shows unavailable for damaged score evidence without an action",async ()=>{
  setup(true);
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  expect(screen.queryByRole("button",{name:"Reveal test scores"})).toBeNull();
});

it("checks only a named outcome and sends an explicit UTC lock boundary", async () => {
  const posts: unknown[] = [];
  const base = "/api/v1/prediction-forecasts";
  const row = {provider:"kalshi",market_id:"KX-1",horizon:"resolution",outcome:"pending"};
  vi.stubGlobal("fetch", vi.fn(async (url:string, init:RequestInit) => {
    if(init.method==="POST") {
      expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
      posts.push([url, JSON.parse(String(init.body))]);
      return Response.json({});
    }
    return Response.json(url.endsWith("/scores") ? {state:"unlocked"} :
      {forecasts:[row,{...row,market_id:"KX-2",outcome:"settled"}]});
  }));
  render(<ForecastPanel />);
  fireEvent.click(screen.getByRole("button",{name:"Forecast evaluation"}));
  fireEvent.click(await screen.findByText("Local declarations (2)"));
  fireEvent.click(screen.getByRole("button",{name:/Check outcome for KX-1/}));
  fireEvent.change(await screen.findByLabelText("Cutoff (UTC)"),{target:{value:"2026-03-05T11:00"}});
  fireEvent.change(screen.getByLabelText(/Embargo before/),{target:{value:"15"}});
  fireEvent.click(screen.getByRole("button",{name:"Lock forecast split"}));
  await screen.findByLabelText("Cutoff (UTC)");
  expect(posts).toEqual([
    [base+"/observe", {provider:"kalshi",market_id:"KX-1"}],
    [base+"/split", {cutoff_ms:Date.UTC(2026,2,5,11),embargo_ms:900000}],
  ]);
});

it("refuses a confidence interval with a single event group",async ()=>{
  setup(false, 1);
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  expect(screen.queryByRole("button",{name:"Reveal test scores"})).toBeNull();
});

it("requests coverage-gated reports and shows no skill metrics for sparse events", async () => {
  const request = vi.fn(async (url:string) => Response.json(url.endsWith("/assessment/scores")
    ? {state:"locked", sha256:"e".repeat(64), test_count:3, purged:4, cutoff_ms:1000, embargo_ms:0,
        train:{...scores, coverage_only:true, comparison:"lower_error"}}
    : {forecasts:[]}));
  vi.stubGlobal("fetch",request);
  render(<ForecastPanel />);
  fireEvent.click(screen.getByRole("button",{name:"Forecast evaluation"}));
  const region=await screen.findByRole("region",{name:"Training forecasts"});
  expect(region.textContent).toContain("Coverage only");
  expect(region.textContent).toContain("2 of 3");
  expect(region.textContent).not.toMatch(/Brier|0\.065|0\.185|skill|advantage|lower error|interval/i);
  expect(screen.queryByRole("table")).toBeNull();
});

it("rejects a claimed improvement on insufficient or inconclusive held-out evidence", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url:string) => Response.json(url.endsWith("/scores")
    ? {state:"revealed", sha256:"e".repeat(64), test_count:3, purged:4, cutoff_ms:1000, embargo_ms:0,
        train:scores, test:{...scores, comparison:"lower_error"}} : {forecasts:[]})));
  render(<ForecastPanel />);
  fireEvent.click(screen.getByRole("button",{name:"Forecast evaluation"}));
  expect((await screen.findByRole("alert")).textContent).toContain("unavailable");
  expect(document.body.textContent).not.toContain("had lower error");
});

it("explains how to establish a Polymarket identity before a final public read", async () => {
  const request = vi.fn(async (url:string) => Response.json(url.endsWith("/scores") ? {state:"unlocked"} :
    {forecasts:[{provider:"polymarket",market_id:"123",horizon:"resolution",outcome:"pending"}]}));
  vi.stubGlobal("fetch",request);
  render(<ForecastPanel />);
  fireEvent.click(screen.getByRole("button",{name:"Forecast evaluation"}));
  fireEvent.click(await screen.findByText("Local declarations (1)"));
  expect(screen.getByText(/condition and both outcome tokens/i).textContent).toMatch(/while.*open/i);
  expect(request.mock.calls.every(([url]) => !url.endsWith("/observe"))).toBe(true);
});
