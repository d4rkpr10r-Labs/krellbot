import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ExperimentPanel } from "./ExperimentPanel";
vi.mock("../../session", () => ({getCsrf: () => "csrf"}));
afterEach(() => {cleanup(); vi.unstubAllGlobals();});

const hash = "a".repeat(64);
const draft = { status:"draft", kind:"spot", count:50, embedded:true, sequence_sha256:hash, ledger_sha256:hash, input_sha256:hash, pack_sha256:hash };
const success = {status:"verified", count:50, sequence_sha256:hash, ledger_sha256:hash};
function setup(verification:unknown) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, init:RequestInit) => {
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    calls.push(url);
    if (url.endsWith("/export")) return Response.json({document:"example",draft});
    if (url.endsWith("/inspect")) return Response.json(draft);
    expect(JSON.parse(String(init.body))).toEqual({document:"example"});
    return Response.json(verification);
  }));
  render(<ExperimentPanel/>);
  fireEvent.click(screen.getByText("Portable experiments"));
  return calls;
}

it("makes a synthetic draft and verifies only after an explicit click", async () => {
  const calls = setup(success);
  fireEvent.click(screen.getByRole("button",{name:"Create experiment"}));
  await screen.findByRole("button",{name:"Download experiment"});
  expect(calls).toEqual(["/api/v1/experiments/export"]);
  fireEvent.click(screen.getByRole("button",{name:"Verify experiment"}));
  await screen.findByText(/Verified 50 steps/);
  expect(calls[1]).toBe("/api/v1/experiments/verify");
});

it("imports an inert draft and reports the first disagreement", async () => {
  const calls = setup({status:"mismatch",reason:"cash",index:1,expected:{cash:"9"},actual:{cash:"8"}});
  fireEvent.change(screen.getByLabelText("Experiment file"),{target:{files:[new File(["example"], "private.json")]}});
  fireEvent.click(screen.getByRole("button",{name:"Inspect draft"}));
  const verify = await screen.findByRole("button",{name:"Verify experiment"});
  expect(calls).toEqual(["/api/v1/experiments/inspect"]);
  fireEvent.click(verify);
  await screen.findByText(/First difference at step 2/);
  expect(document.body.textContent).toContain('"cash": "8"');
  expect(document.body.textContent).not.toContain("private.json");
});

it("keeps a malformed verification response unknown", async () => {
  setup({status:"verified",count:50});
  fireEvent.click(screen.getByRole("button",{name:"Create experiment"}));
  fireEvent.click(await screen.findByRole("button",{name:"Verify experiment"}));
  expect((await screen.findByRole("alert")).textContent).toContain("Unverifiable");
  expect(screen.queryByText(/Verified 50 steps/)).toBeNull();
});

it("clears a created draft when its spot assumptions change", async () => {
  setup(success);
  fireEvent.change(screen.getByLabelText("Experiment source"), {target:{value:"spot"}});
  for (const label of ["Original pack", "Original data"]) {
    fireEvent.change(screen.getByLabelText(label), {target:{files:[new File(["{}"], "input.json")]}});
  }
  fireEvent.click(screen.getByRole("button",{name:"Create experiment"}));
  await screen.findByRole("button",{name:"Download experiment"});
  fireEvent.change(screen.getByLabelText("Starting cash"), {target:{value:"42"}});
  expect(screen.queryByRole("button",{name:"Download experiment"})).toBeNull();
  expect(screen.queryByRole("button",{name:"Verify experiment"})).toBeNull();
});

it("never reuses visually empty attachment controls across source changes", async () => {
  const calls = setup(success);
  const mode = screen.getByLabelText("Experiment source");
  fireEvent.change(mode, {target:{value:"spot"}});
  for (const label of ["Original pack", "Original data"]) {
    fireEvent.change(screen.getByLabelText(label), {target:{files:[new File(["{}"], "local.json")]}});
  }
  fireEvent.change(mode, {target:{value:"sample"}});
  fireEvent.change(mode, {target:{value:"spot"}});
  fireEvent.click(screen.getByRole("button",{name:"Create experiment"}));
  await screen.findByRole("alert");
  expect(calls).toEqual([]);
});

it.each(["create", "inspect"])("uses local CSV for %s, verify and diagnosis without filenames", async action => {
  const local = {...draft, embedded:false};
  const calls: {url:string; body:unknown}[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, init:RequestInit) => {
    calls.push({url,body:JSON.parse(String(init.body))});
    if (url.endsWith("/inspect")) return Response.json(local);
    if (url.endsWith("/export")) return Response.json({document:"portable",draft:local});
    if (url.endsWith("/diagnose")) return Response.json({}, {status:400});
    return Response.json(success);
  }));
  render(<ExperimentPanel/>);
  fireEvent.click(screen.getByText("Portable experiments"));
  const attach = (label:string, text:string) => {
    fireEvent.change(screen.getByLabelText(label), {target:{files:[new File([text], "private-file")]}});
  };
  const change = (label:string, value:string) => fireEvent.change(screen.getByLabelText(label), {target:{value}});
  if (action === "inspect") {
    attach("Experiment file", "portable");
    fireEvent.click(screen.getByRole("button",{name:"Inspect draft"}));
    await screen.findByRole("button",{name:"Verify experiment"});
  } else change("Experiment source", "spot");
  change("Spot data format", "csv");
  change("CSV venue", "kraken");
  change("CSV pair", "SUIUSD");
  const csv = "ts_ms,open,high,low,close,volume\r\n0,2,3,1,2,10\r\n";
  attach("Original pack", "{}");
  attach("Original data", csv);
  const pair = {pack:"{}",data:csv,csv_market:{venue:"kraken",pair:"SUIUSD"}};
  if (action === "create") {
    fireEvent.click(screen.getByRole("button",{name:"Create experiment"}));
    await screen.findByRole("button",{name:"Download experiment"});
    expect(calls[0].body).toMatchObject(pair);
  } else expect(calls[0].body).toEqual({document:"portable"});
  fireEvent.click(screen.getByRole("button",{name:"Verify experiment"}));
  await screen.findByText(/Verified 50 steps/);
  expect(calls[1].body).toEqual({document:"portable", ...pair});
  fireEvent.click(screen.getByRole("button",{name:"Check for future reads"}));
  await screen.findByRole("alert");
  expect(calls[2].body).toEqual({document:"portable", ...pair});
  expect(JSON.stringify(calls)).not.toContain("private-file");
  change("CSV pair", "ETHUSD");
  expect(screen.queryByRole("button",{name:"Download experiment"})).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  change("Spot data format", "json");
  expect((screen.getByLabelText("Original data") as HTMLInputElement).files?.length).toBe(0);
  change("Experiment source", "event");
  expect(screen.queryByLabelText("Spot data format")).toBeNull();
});

it("clears previous files and creation settings when an external spot draft opens", async () => {
  const fetchDraft = vi.fn(async () => Response.json({...draft, embedded:false}));
  vi.stubGlobal("fetch", fetchDraft);
  render(<ExperimentPanel/>);
  fireEvent.click(screen.getByText("Portable experiments"));
  fireEvent.change(screen.getByLabelText("Experiment source"), {target:{value:"spot"}});
  fireEvent.change(screen.getByLabelText("Fee (bps)"), {target:{value:"99"}});
  for (const label of ["Original pack", "Original data", "Experiment file"]) {
    fireEvent.change(screen.getByLabelText(label), {target:{files:[new File(["{}"], "local.json")]}});
  }
  fireEvent.click(screen.getByRole("button",{name:"Inspect draft"}));
  const verify = await screen.findByRole("button",{name:"Verify experiment"});
  expect(screen.queryByLabelText("Fee (bps)")).toBeNull();
  fireEvent.click(verify);
  await screen.findByRole("alert");
  expect(fetchDraft).toHaveBeenCalledTimes(1);
});
