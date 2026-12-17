import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PairStudy } from "./PairStudy";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function study(change: Record<string, unknown> = {}) {
  const sha = "e".repeat(64);
  const kalshi = {side:"yes", status:"filled", filled:"5", fee:"0.08", debit:"2.53", currency:"USD"};
  const polymarket = {side:"no", status:"no_depth", filled:"0", fee:null, debit:null};
  const item = {kalshi:"KX-1", polymarket:"123", shared_words:["btc"], orientation:"same",
    review_sha256:sha, review:"approve", equivalent:false, blocked:[], opposing_asks:false,
    quotes:{kalshi:{yes:{currency:"USD",ask:"0.49",size:"5",fee:"0.08",cost:"2.53"},no:null},
      polymarket:{yes:null,no:null}}};
  vi.stubGlobal("fetch", vi.fn(async (path:string) => Response.json(path.endsWith("candidates")
    ? {candidates:[item]}
    : {review_sha256:sha, result_sha256:"a".repeat(64), matched:"0", requested:"5", basis:"unmatched",
      unmatched:{kalshi:"5", polymarket:"0"}, legs:{kalshi, polymarket}, ...change})));
  render(<PairStudy/>);
  fireEvent.click(screen.getByRole("button",{name:"Compare two venues"}));
  fireEvent.click(screen.getByRole("button",{name:"Try synthetic example"}));
  fireEvent.click(await screen.findByRole("button",{name:/Review KX-1/}));
}

it("separates the settlement review from sparse books and keeps a one-leg study visible", async () => {
  await study();
  expect(screen.getByText(/No opposing asks/)).toBeTruthy();
  expect(screen.queryByRole("button",{name:"Approve exact terms"})).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"Simulate pair"}));
  expect((await screen.findByRole("region",{name:"Paired simulation"})).textContent).toContain("5 unmatched");
});

it.each([
  {matched:"5",basis:"recorded_depth"},
  {unmatched:{kalshi:"0",polymarket:"0"}},
  {basis:"recorded_depth"},
  {matched:"-1"},
])("suppresses contradictory paired evidence %j", async (edit) => {
  await study(edit);
  fireEvent.click(screen.getByRole("button",{name:"Simulate pair"}));
  await screen.findByRole("alert");
  expect(screen.queryByRole("region",{name:"Paired simulation"})).toBeNull();
});
