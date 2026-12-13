import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { JointPaper } from "./JointPaper";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const hash = "a".repeat(64);
const preview = {
  status:"inspected", revision_id:hash, id:"joint", market_id:"KXBTC", provider:"kalshi", prior_yes:"0.50",
  minimum_edge:"0.02", max_loss:"4.2", rules_sha256:hash, decision_ms:1000, as_of_ms:900, cutoff_ms:2000,
  reference:"Synthetic index", venue:"kraken", pair:"BTCUSD", timeframe:"1h", comparison:"above", strike_usd:"100",
};
const skipped = {
  format:"krellbot.joint-paper.v1", pack_sha256:hash, receipt_sha256:hash, recording_sha256:hash, spot_sha256:hash,
  study_sha256:hash, contract_sha256:hash, probability_yes:null, paper:{skip:"no_available_close", sequence:[]},
};
function change(label:string, text:string) {
  fireEvent.change(screen.getByLabelText(label), {target:{files:[{size:text.length,arrayBuffer:async()=>new TextEncoder().encode(text).buffer}]}});
}
function setup(receipt:unknown=skipped) {
  const calls:string[]=[];
  vi.stubGlobal("fetch", vi.fn(async (path:string,init:RequestInit)=>{
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    expect(init.method).toBe("POST");
    calls.push(path);
    const payload = String(init.body);
    if (path.endsWith("/inspect")) {
      expect(payload).toContain('"id":"old","id":"new"');
      return Response.json(preview);
    }
    expect(JSON.parse(payload).revision_id).toBe(hash);
    if (path.endsWith("/import")) return Response.json({status:"saved", revision_id:hash, state:"draft"});
    return Response.json(receipt);
  }));
  render(<JointPaper />);
  fireEvent.click(screen.getByText("Joint BTC paper experiment"));
  change("Joint pack JSON",'{"id":"old","id":"new"}');
  expect(calls).toEqual([]);
  fireEvent.click(screen.getByText("Inspect joint pack"));
  return calls;
}

it("requires review and explicit import, retains skips and forgets changed files", async () => {
  const calls=setup();
  await screen.findByText(/Synthetic index/);
  expect(screen.queryByText("Replay joint decision")).toBeNull();
  fireEvent.click(screen.getByText("Save as draft"));
  await screen.findByLabelText("Spot and event inputs JSON");
  change("Spot and event inputs JSON","{}");
  fireEvent.click(screen.getByText("Replay joint decision"));
  await screen.findByText(/no available close/i);
  expect(calls).toEqual(["inspect","import","replay"].map(s=>"/api/v1/prediction-joint/"+s));
  change("Spot and event inputs JSON",'{"different":true}');
  expect(screen.queryByText(/no available close/i)).toBeNull();
  change("Joint pack JSON","{}");
  expect(screen.queryByText("Replay joint decision")).toBeNull();
  expect(screen.queryByText(/Synthetic index/)).toBeNull();
});

it.each([{...skipped,pack_sha256:"c".repeat(64)}, {...skipped,paper:{skip:null, sequence:[]}}])(
  "withholds malformed or mismatched replay evidence",async bad=>{
    setup(bad);
    fireEvent.click(await screen.findByText("Save as draft"));
    await screen.findByLabelText("Spot and event inputs JSON");
    change("Spot and event inputs JSON","{}");
    fireEvent.click(screen.getByText("Replay joint decision"));
    await waitFor(()=>expect(screen.getByRole("alert")).toBeDefined());
    expect(screen.queryByText(/no available close/i)).toBeNull();
  },
);

it("rejects invalid UTF-8 before sending an altered reference to inspection", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<JointPaper />);
  fireEvent.click(screen.getByText("Joint BTC paper experiment"));
  const file = {size:1, text:async()=>"�", arrayBuffer:async()=>new Uint8Array([255]).buffer};
  fireEvent.change(screen.getByLabelText("Joint pack JSON"),{target:{files:[file]}});
  fireEvent.click(screen.getByText("Inspect joint pack"));
  await screen.findByRole("alert");
  expect(fetch).not.toHaveBeenCalled();
});

it("binds the original local input to the saved revision and receipt, then clears the study with them",async()=>{
  setup();
  fireEvent.click(await screen.findByText("Save as draft"));
  await screen.findByLabelText("Spot and event inputs JSON");
  change("Spot and event inputs JSON","{}");
  fireEvent.click(screen.getByText("Replay joint decision"));
  await screen.findByText(/no available close/i);
  fireEvent.click(screen.getByText("Study this joint decision"));
  const sent:string[]=[];
  vi.stubGlobal("fetch",vi.fn(async(path:string,init:RequestInit)=>{
    expect(path).toBe("/api/v1/prediction-study/export");
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    const raw=await new Promise<string>(resolve=>{
      const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.readAsText(init.body as Blob);
    });
    sent.push(raw);
    const study_sha256="b".repeat(64);
    return Response.json({status:"draft",count:1,study_sha256,inputs:[hash],
      document:JSON.stringify({format:"krellbot.btc-study-transfer.v1",study_sha256,transfer_sha256:hash,decisions:[{}]})});
  }));
  fireEvent.click(screen.getByRole("button",{name:"Create study draft"}));
  await screen.findByRole("alert");
  expect(sent).toHaveLength(1);
  expect(JSON.parse(sent[0].split("\n")[0])).toEqual({draft_size:0,joint:{revision_id:hash,receipt_sha256:hash}});
  expect(screen.queryByText("Download study")).toBeNull();
  change("Spot and event inputs JSON",'{"different":true}');
  expect(screen.queryByText("Study this joint decision")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});
