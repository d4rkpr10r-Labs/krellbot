import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";
import example from "./pairExample.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const mode="native-pair/v2";

function open(scope:string) {
  const calls:RequestInit[]=[];
  const sha = "e".repeat(64);
  const item = {kalshi:"KX-1", polymarket:"123", shared_words:["btc"], orientation:"same",
    review_sha256:sha, review:"unreviewed", equivalent:false, blocked:[], opposing_asks:false,
    review_scope:scope, quotes:{kalshi:null, polymarket:null}};
  vi.stubGlobal("fetch", vi.fn(async (path:string, init:RequestInit) => {
    calls.push(init);
    if (path.endsWith("candidates")) return Response.json({candidates:[item]});
    if (path.endsWith("rule-review")) return Response.json({decision:"approve", sha256:sha,
      equivalent:true, blocked:[], review_scope:mode});
    return Response.json({review_scope:"declarations_only", review_sha256:sha, result_sha256:"b".repeat(64),
      matched:"0", requested:"5", basis:"unmatched", unmatched:{kalshi:"5", polymarket:"0"},
      legs:{kalshi:{side:"yes", status:"filled",filled:"5",fee:"0.08",debit:"2.53",currency:"USD"},
        polymarket:{side:"no", status:"no_depth",filled:"0",fee:null,debit:null}}});
  }));
  render(<PairStudy/>);
  fireEvent.click(screen.getByRole("button",{name:"Compare two venues"}));
  fireEvent.click(screen.getByRole("button",{name:"Try synthetic example"}));
  return calls;
}

it("cannot load a shortlist of legacy declarations as verified native evidence", async () => {
  open("declarations_only");
  await screen.findByRole("alert");
  expect(screen.queryByRole("button",{name:/Review KX-1/})).toBeNull();
});

it("displays the exact native sides and prevents a downgraded simulation", async () => {
  const calls=open(mode);
  fireEvent.click(await screen.findByRole("button",{name:/Review KX-1/}));
  const { condition_id, yes_asset_id, no_asset_id }=example.polymarket[0].frame.instrument;
  for (const value of [example.kalshi[0].frame.market.yes_label,condition_id,yes_asset_id,no_asset_id]) {
    expect(screen.getByText(value,{exact:true})).toBeTruthy();
  }
  fireEvent.click(screen.getByRole("checkbox",{name:/checked both/}));
  fireEvent.click(screen.getByRole("button",{name:"Approve exact terms"}));
  fireEvent.click(await screen.findByRole("button",{name:"Simulate pair"}));
  await screen.findByRole("alert");
  expect(screen.queryByRole("region",{name:"Paired simulation"})).toBeNull();
  for (const call of calls) expect(new Headers(call.headers).get("X-Krellbot-Pair-Review")).toBe(mode);
  expect(JSON.parse(String(calls[1].body)).observations.polymarket).toEqual(example.polymarket[0].frame);
  expect(JSON.parse(String(calls[2].body)).sha256).toBe("e".repeat(64));
});
