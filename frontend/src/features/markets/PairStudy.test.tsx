import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function setup(blocked = false, equivalent:unknown=true, basis:unknown="unmatched") {
  const sha256 = "e".repeat(64);
  const quote = { currency: "USD", ask: "0.49", size: "5", fee: "0.08", cost: "2.53" };
  const item = { kalshi:"KX-1", polymarket:"123", shared_words:["btc"], orientation:blocked?"inverted":"same",
    review_sha256:sha256, review:"unreviewed", equivalent:false, blocked:blocked?["orientation"]:[],
    quotes:{kalshi:{yes:quote,no:null},polymarket:null} };
  const leg = { side:"yes", status:"filled", filled:"5",fee:"0.08",debit:"2.53", currency:"USD" };
  const calls:{path:string,body:string}[] = [];
  const request=vi.fn(async (path:string,init:RequestInit)=>{
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    calls.push({path, body:String(init.body)});
    if (path.endsWith("candidates")) return Response.json({pairs_considered:1,candidates:[item]});
    if (path.endsWith("rule-review")) return Response.json({sha256,equivalent,decision:"approve",blocked:[]});
    return Response.json({review_sha256:sha256, result_sha256:"a".repeat(64), matched:"0",
      basis,unmatched:{kalshi:"5",polymarket:"0"},legs:{kalshi:leg,
      polymarket:{side:"no",status:"no_depth",filled:"0",fee:null,debit:null}}});
  });
  vi.stubGlobal("fetch",request);
  render(<PairStudy/>);
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Compare two venues"}));
  fireEvent.click(screen.getByRole("button",{name:"Try synthetic example"}));
  return {sha256,calls};
}

it("requires explicit review before simulation and exposes unmatched size and unknown fees",async()=>{
  const {sha256,calls}=setup();
  fireEvent.click(await screen.findByRole("button",{name:/Review KX-1/}));
  expect(calls).toHaveLength(1);
  expect(document.body.textContent).toContain("0.08");
  expect(document.body.textContent).toContain("Unknown");
  expect(screen.queryByRole("button",{name:"Simulate pair"})).toBeNull();
  expect((screen.getByRole("button",{name:"Approve exact terms"}) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox",{name:/checked both/}));
  fireEvent.click(screen.getByRole("button",{name:"Approve exact terms"}));
  fireEvent.click(await screen.findByRole("button",{name:"Simulate pair"}));
  expect((await screen.findByRole("region",{name:"Paired simulation"})).textContent).toContain("5 unmatched");
  expect(calls.map(c=>c.path.split("/").pop())).toEqual(["candidates","rule-review","paired-simulation"]);
  const toggle=screen.getByRole("button",{name:"Compare two venues"});
  fireEvent.click(toggle);
  fireEvent.click(toggle);
  expect(screen.queryByRole("region",{name:"Paired simulation"})).toBeNull();
  expect(JSON.parse(calls[1].body)).toMatchObject({decision:"approve",sha256});
});

it("refuses an inverted pair and clears old evidence on a failed file read",async()=>{
  setup(true);
  fireEvent.click(await screen.findByRole("button",{name:/Review KX-1/}));
  expect(document.body.textContent).toContain("inverted");
  expect(screen.queryByRole("button",{name:"Approve exact terms"})).toBeNull();
  const file = new File(["invalid"],"bad.json");
  fireEvent.change(screen.getByLabelText("Contract snapshots"),{target:{files:[file]}});
  await screen.findByRole("alert");
  expect(screen.queryByRole("button",{name:/Review KX-1/})).toBeNull();
});

it.each(["approval","basis"])("refuses malformed %s and does not show a study",async field=>{
  setup(false,field==="approval"?"false":true,null);
  fireEvent.click(await screen.findByRole("button",{name:/Review KX-1/}));
  fireEvent.click(screen.getByRole("checkbox",{name:/checked both/}));
  fireEvent.click(screen.getByRole("button",{name:"Approve exact terms"}));
  if(field==="basis") fireEvent.click(await screen.findByRole("button",{name:"Simulate pair"}));
  await screen.findByRole("alert");
  if(field==="approval") expect(screen.queryByRole("button",{name:"Simulate pair"})).toBeNull();
  expect(screen.queryByRole("region",{name:"Paired simulation"})).toBeNull();
});
