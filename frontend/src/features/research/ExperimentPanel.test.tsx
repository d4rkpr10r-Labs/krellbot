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
