import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StudyPanel } from "./StudyPanel";

vi.mock("../../session",()=>({getCsrf:()=>"guard"}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const hash="a".repeat(64);
const other="b".repeat(64);

function row(){
  const step={status:"waiting",at_ms:1000,intent:"buy_yes",limit:"0.51",requested:"2",quantity:"0",cash:"10",
    fees:"0",payout:"0",reason_sha256:hash,stop:null,fills:[]};
  const path={pack_sha256:hash,ledger_sha256:hash,sequence_sha256:hash,skip:null,
    costs:{fill_model:"prediction-paper-ioc-v1",execution:null,fee_model:"kalshi-fees-2026-11-30"},
    sequence:[step,{...step,at_ms:2000}]};
  return {input_sha256:hash,decision_sha256:hash,effect:"helped",executions:{
    market:structuredClone(path),spot:path,removed:structuredClone(path),
  }};
}

async function rerun(draft:ReturnType<typeof row>,status="mismatch",reason="step"){
  const first={status:"draft",count:1,study_sha256:hash,inputs:[hash]};
  const pair={status,reason,index:0,alternative:"spot",step:reason==="step"?0:null,actual:row(),draft};
  vi.stubGlobal("fetch",vi.fn(async (url:string)=>Response.json(url.endsWith("inspect")?first:pair)));
  render(<StudyPanel />);
  fireEvent.click(screen.getByText("Frozen BTC studies"));
  for(const label of ["Study evidence JSON","Local study cases JSON"]){
    fireEvent.change(screen.getByLabelText(label),{target:{files:[new File(["{}"],"fixture.json")]}});
  }
  fireEvent.click(screen.getByText("Inspect study draft"));
  fireEvent.click(await screen.findByText("Replay selected decision"));
}

it.each([
  ["at_ms",1010,"Observation (ms UTC)","1010","1000"],
  ["intent","buy_no","Intent","buy no","buy yes"],
  ["limit","0.55","Limit price","0.55","0.51"],
  ["requested","1","Requested contracts","1","2"],
  ["quantity","1.00","Position","1.00","0"],
  ["reason_sha256",other,"Reason SHA-256",other,hash],
] as const)("shows both values when only %s changed despite equal balances",async (key,value,name,left,right)=>{
  const draft=row();
  Object.assign(draft.executions.spot.sequence[0],{[key]:value});
  await rerun(draft);
  const changed=within(await screen.findByRole("region",{name:"First changed field"}));
  expect(changed.getByText("Spot blend · step 1 · "+name)).toBeDefined();
  expect(changed.getByText("Draft · "+left)).toBeDefined();
  expect(changed.getByText("Local replay · "+right)).toBeDefined();
  expect(screen.queryByText("Decision 1 reproduced")).toBeNull();
});

it("identifies a fee model change even when the cash ledger matches",async ()=>{
  const draft=row();
  draft.executions.spot.costs.fee_model="unknown";
  await rerun(draft,"mismatch","costs");
  const changed=within(await screen.findByRole("region",{name:"First changed field"}));
  expect(changed.getByText("Spot blend · Fee model")).toBeDefined();
  expect(changed.getByText("Draft · unknown")).toBeDefined();
  expect(changed.getByText("Local replay · kalshi-fees-2026-11-30")).toBeDefined();
});

it("a returned success flag and copied hash cannot overrule different frozen sequences",async ()=>{
  const draft=row();
  draft.executions.spot.sequence[1].requested="99";
  await rerun(draft,"decision_reproduced");
  await screen.findByRole("alert");
  expect(screen.queryByText("Decision 1 reproduced")).toBeNull();
});

it("never prints unvalidated evidence as a difference",async ()=>{
  const draft=row();
  draft.executions.spot.sequence[0].reason_sha256="/private/draft";
  await rerun(draft);
  await screen.findByRole("alert");
  expect(screen.queryByText(/private/)).toBeNull();
});

it("a matching pair can still reproduce the selected decision",async ()=>{
  await rerun(row(),"decision_reproduced");
  await screen.findByText("Decision 1 reproduced");
  expect(screen.queryByRole("region",{name:"First changed field"})).toBeNull();
});
