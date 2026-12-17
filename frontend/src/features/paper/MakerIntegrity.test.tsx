import { createHash, webcrypto } from "node:crypto";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MakerReplay } from "./MakerReplay";

vi.mock("../../session", () => ({ getCsrf: () => "offline" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// Independent server fixture. Sort fields by using a JSON replacer list.
function hash(value: unknown) {
  const keys = new Set<string>();
  JSON.stringify(value, (key, child) => { keys.add(key); return child; });
  return createHash("sha256").update(JSON.stringify(value, [...keys].sort())).digest("hex");
}

function replay(change: string) {
  vi.stubGlobal("crypto", webcrypto);
  vi.stubGlobal("fetch", async (_url:string, init:RequestInit) => {
    const plan = JSON.parse(String(init.body));
    const events = [{order:1,sequence:4,side:"buy",price:"99",remaining:"1",status:"open",reason:"join"},
      {order:1,sequence:5,side:"buy",price:"99",remaining:"0",status:"filled",reason:"cross"}];
    const fills = [{sequence:5,order:1,side:"buy",quantity:"1",price:"99",fee:"1.188",cash:"899.812"}];
    const ledger = [4,5].map(sequence => ({sequence, frozen:false, cash:sequence===4?"1000":"899.812",
      inventory:sequence===4?"0":"1",reserved_cash:sequence===4?"100.188":"0",reserved_units:"0"}));
    const data = {plan, mode:"paper_replay", model:"maker_cross_v1", queue:"unknown", fee_bps:120,
      fill_model:{id:"depth_constrained",size:"observed_depth_only"}, cash:"899.812", inventory:"1",
      pnl_at_bid:"-1.188", events, fills, ledger, books_sha256:hash([]), ordered_events_sha256:hash(events),
      ordered_fill_sha256:hash(fills), ledger_sha256:hash(ledger)};
    const original = hash(data);
    if (change==="fills") fills[0].fee="0";
    if (change==="ledger") ledger[1].cash="999";
    if (change==="events") events.reverse();
    if (change==="total") data.cash="999";
    // Even a recalculated envelope cannot substitute for the inner digests.
    return Response.json({...data,receipt_sha256:change==="total"?original:hash(data)});
  });
  render(<MakerReplay item={{venue:"coinbase",pair:"ETH-USD",recent:[{sequence:4},{sequence:5}]}}/>);
  fireEvent.click(screen.getByText("Replay two-sided quotes"));
  fireEvent.click(screen.getByRole("button",{name:"Replay quotes"}));
}

it("offers the matching offline receipt", async () => {
  replay("none");
  expect(await screen.findByRole("button",{name:"Download replay"})).toBeTruthy();
});

it.each(["fills","ledger","events","total"])("blocks export for changed %s",async change => {
  replay(change);
  expect((await screen.findByRole("alert")).textContent).toMatch(/unverified/i);
  expect(screen.queryByRole("button",{name:"Download replay"})).toBeNull();
});
