import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MarketsView } from "./MarketsView";

vi.mock("../../session", () => ({ getCsrf: () => "fixture-token" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function setup(broken = false, untilClose = 90000) {
  const now = Date.now();
  const trial = { provider: "kalshi", market_id: "KX-0", evidence_sha256: "a".repeat(64) };
  const calls: {url: string; body?: unknown}[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (url.includes("prediction-discovery")) {
      if (init.method === "POST") expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("fixture-token");
      calls.push({ url, body: init.body && JSON.parse(String(init.body)) });
      if (url.endsWith("/trial")) return Response.json({}, {status:409});
      return Response.json({version: 1, now_ms: now, items: [{
        ...trial, title:"Moved contract", matches:["mover","closing_soon"], from_ms:now-15000, at_ms:now,
        open_ms:now-90000000, close_ms:now+untilClose, book_ms:now, source:"Fixture",
        change_points:"-16", midpoint:"0.29", reason:null, trial: broken ? {...trial,market_id:"OTHER"} : trial,
      }]});
    }
    return Response.json({origin:"Fixture", observed_at_ms:now, stale:false,
      markets:Array.from({length:7},(_,i)=>({provider:"kalshi",market_id:"KX-"+i,title:"Title "+i,status:"open",close_time:null})),
      next_cursor:null});
  }));
  render(<MarketsView />);
  return { calls, trial };
}

it("checks only the chosen visible group and refuses a changed trial without retry", async () => {
  const {calls,trial} = setup();
  fireEvent.click(await screen.findByRole("button",{name:"Scan contracts 1–5"}));
  const panel = within(await screen.findByRole("region",{name:"Discovery feed"}));
  await panel.findByText("Moved contract");
  expect(panel.getByText(/Partial scan · 1 of 5 contracts returned/)).toBeDefined();
  expect(calls[0].body).toEqual({provider:"kalshi",market_ids:["KX-0","KX-1","KX-2","KX-3","KX-4"]});
  fireEvent.click(panel.getByRole("button",{name:"New"}));
  expect(panel.queryByText("Moved contract")).toBeNull();
  fireEvent.click(panel.getByRole("button",{name:"Movers"}));
  fireEvent.click(panel.getByRole("button",{name:"Try on paper"}));
  await panel.findByText(/Evidence changed/);
  expect(calls).toHaveLength(2);
  expect(calls[1].body).toEqual(trial);
});

it("refuses a mismatched trial identity before rendering an action",async()=>{
  const {calls} = setup(true);
  fireEvent.click(await screen.findByRole("button",{name:"Read watchlist feed"}));
  await screen.findByText(/Discovery unavailable/);
  expect(screen.queryByRole("button",{name:"Try on paper"})).toBeNull();
  expect(calls).toHaveLength(1);
});

it("expires a fresh book at contract close", async () => {
  const {calls} = setup(false, 0);
  fireEvent.click(await screen.findByRole("button",{name:"Read watchlist feed"}));
  const button = await screen.findByRole("button",{name:"Try on paper"});
  expect(button.hasAttribute("disabled")).toBe(true);
  expect(screen.getByText(/Snapshot expired/)).toBeDefined();
  fireEvent.click(button);
  expect(calls).toHaveLength(1);
});
