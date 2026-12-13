import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

vi.mock("../../session", () => ({getCsrf: () => "wallet-csrf"}));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const address = "0x" + "a".repeat(40);
const history = "b".repeat(64);
const hash = "c".repeat(64);
const observed = Date.now() - 5000;
const leg = {sha256:hash, asset:"789", side:"BUY", timestamp:Math.floor(observed/1000)-5, first_seen_ms:observed,
  transactionHash:"0x"+hash, conditionId:"0x"+history, price:"0.62",size:"5"};

async function open(wrong = false, premature = false) {
  const calls: {action:string; address:string}[] = [];
  vi.stubGlobal("fetch",vi.fn(async (path:string, init:RequestInit) => {
    if (!path.includes("prediction-wallets")) return Response.json({items:[], markets:[]});
    expect(path).not.toContain(address);
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    if(init?.body){
      expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("wallet-csrf");
      calls.push(body);
    }
    if(path.endsWith("/copy")) return Response.json({basis:"paper_copy_v1",cash_currency:"pUSD",cash:"100",
      fees:"0",position:null, ...body, history_sha256: wrong ? hash : history,recording_sha256:hash,result_sha256:hash,
      receipts:[{trade_sha256:hash,status:"skipped",reason:"no_history",side:"BUY",leg:null,source_ms:leg.timestamp*1000,
        eligible_ms:observed+1000,book_ms:null,filled:"0",fee:"0",source_price:"0.62",source_quantity:"5",
        ...(premature && {eligible_ms:observed-2000,book_ms:observed-1500,status:"filled",reason:null,leg:"yes",
          filled:"5",fee:"0.05",fills:[{quantity:"5",price:"0.62",fee:"0.05"}]})}]});
    const refreshed = !body.action || body.action==="refresh";
    return Response.json({version:1,wallets:body.action==="remove" ? [] : [{address,history_sha256:history,
      last_read_ms:refreshed ? observed : null,received:refreshed ? 1 : 0,trades:refreshed ? [leg] : []}]});
  }));
  render(<MarketsView />);
  expect(calls).toHaveLength(0);
  fireEvent.click(await screen.findByRole("button",{name:"Open wallet research"}));
  const panel = within(await screen.findByRole("region",{name:"Wallet research"}));
  await panel.findByText(address);
  return {panel,calls};
}

it("tracks locally and contacts the public reader only after explicit refresh",async()=>{
  const {panel,calls}=await open();
  expect(panel.getByText(/sends this public address to Polymarket/)).toBeDefined();
  fireEvent.click(panel.getByRole("button",{name:"Remove history"}));
  expect(calls).toHaveLength(0);
  fireEvent.click(panel.getByRole("button",{name:"Confirm removal"}));
  await panel.findByText(/No tracked wallets/);
  const field=panel.getByLabelText("Public proxy address");
  fireEvent.change(field,{target:{value:"0x"+"a".repeat(64)}});
  expect(panel.getByRole("button",{name:"Track locally"}).hasAttribute("disabled")).toBe(true);
  fireEvent.change(field,{target:{value:address}});
  fireEvent.click(panel.getByRole("button",{name:"Track locally"}));
  await panel.findByText(/No public read yet/);
  fireEvent.click(panel.getByRole("button",{name:"Refresh public trades"}));
  await panel.findByText(/1 trade retained/);
  expect(calls.map(v=>v.action)).toEqual(["remove","track","refresh"]);
});

for(const wrong of [false,true]){
  it("binds skip receipts to the displayed wallet history, mismatch "+wrong,async()=>{
    const {panel,calls}=await open(wrong);
    fireEvent.change(panel.getByLabelText("Numeric market ID"),{target:{value:"123"}});
    fireEvent.click(panel.getByRole("button",{name:"Run paper copy"}));
    expect(calls).toEqual([{address,history_sha256:history,market_id:"123",timing:"observed",
      limit_cents:1,fraction_percent:100,capital:100,delay_seconds:1}]);
    if(wrong){
      await panel.findByText(/Experiment unavailable/);
      expect(panel.queryByText(/No earlier recording/)).toBeNull();
    } else {
      await panel.findByText(/No earlier recording/);
      expect(panel.getByText(new RegExp(new Date(observed+1000).toISOString()))).toBeDefined();
      fireEvent.change(panel.getByLabelText("Numeric market ID"),{target:{value:"124"}});
      expect(panel.queryByText(/No earlier recording/)).toBeNull();
    }
  });
}

it("refuses an otherwise matching fill before first local visibility",async()=>{
  const {panel}=await open(false,true);
  fireEvent.change(panel.getByLabelText("Numeric market ID"),{target:{value:"123"}});
  fireEvent.click(panel.getByRole("button",{name:"Run paper copy"}));
  await panel.findByText(/Experiment unavailable/);
  expect(panel.queryByRole("region",{name:"Paper copy results"})).toBeNull();
});
