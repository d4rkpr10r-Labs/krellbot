import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StudyPanel } from "./StudyPanel";

vi.mock("../../session",()=>({getCsrf:()=>"guard"}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const hash="a".repeat(64);
const draft={status:"draft",count:1,study_sha256:hash,inputs:[hash]};
function select(label:string){
  fireEvent.change(screen.getByLabelText(label),{target:{files:[new File(["{}"],"fixture.json")]}});
}
function setup(response:unknown){
  const calls:string[]=[];
  vi.stubGlobal("fetch",vi.fn(async (url:string,init:RequestInit)=>{
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("guard");
    expect(init.body).toBeInstanceOf(Blob);
    calls.push(url);
    return Response.json(url.endsWith("inspect")?draft:response);
  }));
  render(<StudyPanel />);
  fireEvent.click(screen.getByText("Frozen BTC studies"));
  select("Study evidence JSON");
  expect(calls).toEqual([]);
  fireEvent.click(screen.getByText("Inspect study draft"));
  return calls;
}

it("requires fresh inputs and explicit verification after inspection",async()=>{
  const calls=setup({status:"mismatch",reason:"fill",index:0,step:1,alternative:"spot"});
  await screen.findByText("Unverified draft · 1 decision");
  expect(screen.getByText("Verify full study").hasAttribute("disabled")).toBe(true);
  select("Local study cases JSON");
  fireEvent.click(screen.getByText("Verify full study"));
  await screen.findByText(/Mismatch · fill · decision 1 · spot · step 2/);
  expect(calls).toEqual(["inspect","verify"].map(s=>"/api/v1/prediction-study/"+s));
  select("Study evidence JSON");
  expect(screen.queryByText(/Mismatch/)).toBeNull();
  expect(screen.queryByText("Verify full study")).toBeNull();
});

it.each([{status:"verified",study_sha256:"b".repeat(64),fills:0,skips:1},
  {status:"verified",study_sha256:hash,fills:-1,skips:0}])("invalid results cannot claim agreement",async bad=>{
  setup(bad);
  await screen.findByText("Unverified draft · 1 decision");
  select("Local study cases JSON");
  fireEvent.click(screen.getByText("Verify full study"));
  await screen.findByRole("alert");
  expect(screen.queryByText(/Verified full study/)).toBeNull();
});

it("creating a new draft drops the previous imported file",async()=>{
  setup({...draft,document:JSON.stringify({format:"krellbot.btc-study-transfer.v1",study_sha256:hash,
    transfer_sha256:hash,decisions:[{}]})});
  await screen.findByText("Unverified draft · 1 decision");
  select("Local study cases JSON");
  fireEvent.click(screen.getByText("Create study draft"));
  await screen.findByText("Created locally · 1 decision");
  expect(screen.getByText("Inspect study draft").hasAttribute("disabled")).toBe(true);
  expect((screen.getByLabelText("Study evidence JSON") as HTMLInputElement).files?.length).toBe(0);
});

it.each(["pack_sha256","ledger_sha256","sequence_sha256","decision_sha256","study_sha256"])(
  "names the mismatched digest %s",async reason=>{
    setup({status:"mismatch",reason,index:null,step:null,alternative:null});
    await screen.findByText("Unverified draft · 1 decision");
    select("Local study cases JSON");
    fireEvent.click(screen.getByText("Verify full study"));
    await screen.findByText("Mismatch · "+reason.replaceAll("_"," "));
  });
