import {cleanup, fireEvent, render, screen} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {ReplayComparePanel} from "./ReplayComparePanel";

afterEach(() => {cleanup(); vi.unstubAllGlobals();});

function open(second = "a", malformed = false) {
  const fetch = vi.fn(async (url:string) => {
    const follow = url.includes("start=0");
    const index = Array.from({length:26}, (_,i) => ({
      bar_ts: 1_800_000_000_000 + i * 3600000, reason:i === 25 ? "frozen" : "filled", blocked:i === 25,
    }));
    const start = follow ? 0 : 25;
    const rows = index.slice(start, start + 25).map(event => ({
      ...event, signal:"entry",entry_qty:event.blocked ? "0" : "1",exit_qty:"0",stop_qty:"0",
      allocated:"50", cap:"100", deadline_ms:null, missed_slots:0,
    }));
    if (malformed) rows[0].bar_ts += 1;
    return Response.json({
      schema_version:"1", mode:"paper", venue:"kraken", pair:"SUIUSD", pack_id:"scheduled-sui",
      status:"unavailable", unavailable:{code:"scheduled_paper_only",message:"Scheduled replay is unavailable."},
      scheduled:{version:"1",identity:(follow ? second : "a").repeat(64), index,rows, start, unknown:1,
        rules:{frozen:"The global freeze held this buy.", filled:"A scheduled buy filled."}},
    });
  });
  vi.stubGlobal("fetch",fetch);
  render(<ReplayComparePanel venue="kraken" pair="SUIUSD" pack="scheduled-sui" />);
  fireEvent.click(screen.getByRole("button",{name:"Why different?"}));
  return fetch;
}

it("explains skipped additions and opens the exact prior decision without claiming replay agreement",async () => {
  const read = open();
  expect(await screen.findByText(/The global freeze held this buy/)).toBeTruthy();
  expect(screen.getByText(/50 of 100/)).toBeTruthy();
  expect(screen.getByText(/1 unknown/)).toBeTruthy();
  expect(screen.queryByText(/Same decision|first divergence|rerun/i)).toBeNull();
  fireEvent.change(screen.getByLabelText("Scheduled decision rule"),{target:{value:"filled"}});
  fireEvent.click(screen.getByRole("button",{name:/Open receipt 1$/}));
  expect(await screen.findByText(/A scheduled buy filled/)).toBeTruthy();
  expect(read.mock.calls[1][0]).toContain("start=0");
});

it("refuses to follow an index into another arm",async () => {
  open("b");
  fireEvent.click(await screen.findByRole("button",{name:/Open receipt 1$/}));
  expect((await screen.findByRole("alert")).textContent).toMatch(/cannot verify/i);
  expect(screen.queryByText(/A scheduled buy filled/)).toBeNull();
});

it("does not attribute a receipt to the wrong bar",async () => {
  open("a",true);
  expect((await screen.findByRole("alert")).textContent).toMatch(/cannot verify/i);
  expect(screen.queryByText(/The global freeze held this buy/)).toBeNull();
});
