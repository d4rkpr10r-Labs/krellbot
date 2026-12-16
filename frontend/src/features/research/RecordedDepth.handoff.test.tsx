import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { RecordedDepth } from "./RecordedDepth";
import { DepthFill } from "../paper/DepthFill";

vi.mock("../../session", () => ({ getCsrf: () => "test-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const original = { side:"buy" as const, qty:"5", price:"100", fee:"0.5", is_stop:false };
const stamp = 1789999900000;
const market = { venue:"kraken", pair:"SUIUSD" };
const reference = { job_id:"one", bar_ts:stamp, study_sha256:"a".repeat(64) };
const research = { ...reference, original, receipt_sha256:"b".repeat(64), run_id:"c".repeat(64) };
const snapshot = { ...market, sequence:2, observed_ms:stamp-500, book_sha256:"d".repeat(64) };
const result = {
  ...snapshot, schema_version:"1", gap:null, research, fee_bps:10, fee:"0.2", filled:"2", remaining:"3",
  requested:"5", status:"partial", limit:null, cash_delta:"-200.2", receipt_sha256:"e".repeat(64),
  legs:[{price:"100", quantity:"2", fee:"0.2"}], side:"buy",
  fill_model:{ id:"depth_constrained", size:"observed_depth_only", version:1 },
};

async function run(reply:unknown) {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ ...result, ...research, base:"SUI", quote:"USD", other_legs:0, age_ms:500, unused:"0" }))
    .mockResolvedValueOnce(Response.json(reply));
  vi.stubGlobal("fetch", fetch);
  render(<RecordedDepth jobId="one" stamp={stamp} leg={original} />);
  fireEvent.click(screen.getByRole("button",{name:"Check recorded depth"}));
  fireEvent.click(await screen.findByText("Stress this opening fill"));
  await screen.findByText(/buy 5 SUI at 100 USD/);
  expect(screen.getByText(/Bar open/).textContent).toContain(String(stamp));
  expect(screen.queryByLabelText("Base quantity")).toBeNull();
  expect(screen.queryByLabelText("Book sequence")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button",{name:"Simulate fill"}));
  return fetch;
}

it("pins the original fill, price, time and reference before queue or delay stresses", async () => {
  const fetch = await run(result);
  await screen.findByText(/Filled 2 of 5/);
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    ...market, sequence:2, side:"buy", limit:null, quantity:"5", research:reference,
  });
  fireEvent.click(screen.getByLabelText("Compare depth and delay"));
  expect(screen.queryByText(/Filled 2 of 5/)).toBeNull();
});

it.each([
  {research:undefined}, {research:{...research,original:{...original,price:"101"}}},
  {research:{...research,study_sha256:"f".repeat(64)}}, {fee_bps:40}, {book_sha256:"e".repeat(64)},
  {observed_ms:stamp+1}, {pair:"ETHUSD"},
])("rejects substituted opening-fill evidence %#", async change => {
  await run({...result,...change});
  await screen.findByRole("alert");
  expect(screen.queryByText(/Filled 2 of 5/)).toBeNull();
});

it("opens an older exact book even when it has left the last five", async () => {
  const fetch = vi.fn().mockResolvedValue(Response.json({...result,research:undefined}));
  vi.stubGlobal("fetch", fetch);
  render(<DepthFill item={{...market,recent:[{sequence:77, observed_ms:stamp+10000,gap:null}]}} />);
  fireEvent.click(screen.getByText("Simulate against recorded depth"));
  fireEvent.change(await screen.findByLabelText("Book sequence"), { target:{value:"older"} });
  fireEvent.change(screen.getByLabelText("Earlier sequence"), { target:{value:"2"} });
  fireEvent.change(screen.getByLabelText("Base quantity"), { target:{value:"5"} });
  fireEvent.click(screen.getByRole("button",{name:"Simulate fill"}));
  await screen.findByText(/Filled 2 of 5/);
  expect(screen.getByText(/kraken SUIUSD · Book 2/).textContent).toContain(String(stamp-500));
});

it("does not allow a research source with a gap on the selected observation", async () => {
  await run({...result, gap:"missed_interval"});
  await screen.findByRole("alert");
  expect(screen.queryByText(/Filled 2 of 5/)).toBeNull();
});
