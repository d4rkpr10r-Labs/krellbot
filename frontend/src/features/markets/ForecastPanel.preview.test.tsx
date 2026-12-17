import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ForecastPanel } from "./ForecastPanel";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const boundary = {cutoff_ms:Date.UTC(2026,2,5,11),embargo_ms:0};
const dense = { n:100, paired:80, unmatched:20, clusters:30, sparse:false };
const sparse = { n:100, paired:79, unmatched:21, clusters:30, sparse:true };
const plan = {...boundary,train:dense,test:sparse,purged:3,preview_token:"c".repeat(64)};
const settled = {provider:"kalshi",market_id:"KX-1",horizon:"resolution",outcome:"settled"};

async function preview(reply:unknown = plan, fails = false) {
  const posts:unknown[] = [];
  let locked = false;
  vi.stubGlobal("fetch",vi.fn(async (url:string, init:RequestInit)=>{
    if(url.endsWith("/split")) {
      const headers = new Headers(init.headers);
      expect(headers.get("X-Krellbot-CSRF")).toBe("csrf");
      const action = headers.get("X-Krellbot-Split-Action");
      posts.push([action, JSON.parse(String(init.body))]);
      if(action === "preview") return Response.json(reply);
      if(action !== "confirm" || fails) return Response.json({}, {status:409});
      locked = true;
      return Response.json({state:"locked",sha256:"f".repeat(64)});
    }
    if(url.endsWith("/scores")) return Response.json(locked ?
      {state:"locked",...boundary,sha256:"f".repeat(64),test_count:100,purged:3,train:{...dense,coverage_only:true}} :
      {state:"unlocked"});
    return Response.json({forecasts:[settled,{...settled,market_id:"KX-2"}]});
  }));
  render(<ForecastPanel />);
  fireEvent.click(screen.getByRole("button",{name:"Forecast evaluation"}));
  fireEvent.change(await screen.findByLabelText("Cutoff (UTC)"),{target:{value:"2026-03-05T11:00"}});
  fireEvent.click(screen.getByRole("button",{name:"Lock forecast split"}));
  return posts;
}

it("requires a second choice for low paired coverage before a permanent lock", async ()=>{
  const posts = await preview();
  const counts = await screen.findByRole("region",{name:"Coverage before lock"});
  expect(counts.textContent).toContain("79 of 100");
  expect(counts.textContent).toContain("30 paired event groups");
  expect(counts.textContent).not.toMatch(/Brier|lower error|calibration|KX-1|0\.21/);
  expect(posts).toEqual([["preview",boundary]]);
  const confirm = screen.getByRole("button",{name:"Confirm permanent lock"}) as HTMLButtonElement;
  expect(confirm.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox",{name:/remain counts only/}));
  fireEvent.click(confirm);
  await screen.findByRole("button",{name:"Reveal test scores"});
  expect(posts).toEqual([["preview",boundary],["confirm",{...boundary,preview_token:plan.preview_token,acknowledge_sparse:true}]]);
});

it("requires confirmation even when both partitions clear all floors",async()=>{
  const posts = await preview({...plan,test:dense});
  const confirm = await screen.findByRole("button",{name:"Confirm permanent lock"});
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(posts).toHaveLength(1);
  fireEvent.click(confirm);
  await screen.findByRole("button",{name:"Reveal test scores"});
  expect(posts[1]).toEqual(["confirm",{...boundary,preview_token:plan.preview_token,acknowledge_sparse:false}]);
});

it("invalidates consent after boundary changes and stale review errors",async()=>{
  const posts = await preview(plan,true);
  fireEvent.click(await screen.findByRole("checkbox",{name:/remain counts only/}));
  fireEvent.change(screen.getByLabelText(/Embargo before/),{target:{value:"15"}});
  expect(screen.queryByRole("button",{name:"Confirm permanent lock"})).toBeNull();
  fireEvent.change(screen.getByLabelText(/Embargo before/),{target:{value:"0"}});
  fireEvent.click(screen.getByRole("button",{name:"Lock forecast split"}));
  const check = await screen.findByRole("checkbox",{name:/remain counts only/}) as HTMLInputElement;
  expect(check.checked).toBe(false);
  fireEvent.click(check);
  fireEvent.click(screen.getByRole("button",{name:"Confirm permanent lock"}));
  await screen.findByRole("alert");
  expect(screen.queryByRole("button",{name:"Confirm permanent lock"})).toBeNull();
  expect(posts).toHaveLength(3);
});

it.each([{}, {...plan,cutoff_ms:123}, {...plan,test:{...sparse,sparse:false}},
  {...plan,train:{...dense,target_yes:"1"}}, {...plan,preview_token:null}])("never locks on absent or invalid preview evidence",async reply=>{
  const posts = await preview(reply);
  await screen.findByRole("alert");
  expect(screen.queryByRole("button",{name:"Confirm permanent lock"})).toBeNull();
  expect(posts).toEqual([["preview",boundary]]);
});

it("lets the operator see when matching a stored book becomes impossible", async()=>{
  await preview();
  fireEvent.click(screen.getByText("Estimate from past outcomes"));
  expect(screen.getByLabelText("Data through (UTC)").getAttribute("step")).toBe("1");
  expect(screen.getByText(/market and book.*60 seconds/)).toBeDefined();
});
