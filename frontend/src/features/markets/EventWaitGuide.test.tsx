import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PredictionRunsPanel } from "./PaperMarkets";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each(["kalshi","polymarket"])("explains the missing %s book with the actual schedule estimate", async provider => {
  const now = Date.now();
  const run = {
    provider, market_id:"123", state:"armed", run_id:"example", source:"forecast", last_check_ms:now-10,
    last_decision:{status:"waiting", reason:"awaiting_post_intent_book", decision_book_ms:now-20},
    account:{cash:"10", available:"10", reserved:"0", positions:[], orders:[], fees:"0", realized_pnl:"0"},
    signal:{created_ms:now-10}, expires_at_ms:now+120000, as_of_ms:now-2000,
    capital:"10", probability_yes:"0.9", minimum_edge:"0.02",
  };
  const scheduler = {enabled:true, prediction_offline:false, next_tick_ms:now+20000,
    tick_interval_ms:3600000, max_prediction_runs:2};
  const read = vi.fn(async (url:string)=> Response.json(url.endsWith("/runs")
    ? {runs:[run]} : {schema_version:"1",scheduler}));
  vi.stubGlobal("fetch", read);
  render(<PredictionRunsPanel initiallyOpen />);
  const card = within(await screen.findByRole("article",{name:"example"}));
  expect(card.getByText(/book observed after the decision/).textContent)
    .toContain(provider === "kalshi" ? "Kalshi YES" : "Polymarket token");
  expect(await card.findByText(/Estimated next check/)).toBeDefined();
  expect(read.mock.calls.map(([path]) => path)).toEqual(["/api/v1/prediction-paper/runs","/api/v1/paper/capabilities"]);
  expect(card.getByText(/still needs enough size/)).toBeDefined();
});

it.each(["kalshi","polymarket"])("steps through %s offline without opening a run", async provider => {
  const requests:number[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, init:RequestInit) => {
    if (url.endsWith("/runs")) return Response.json({runs:[]});
    if (url !== "/api/v1/prediction-replay") return Response.json({});
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    const {recording} = JSON.parse(String(init.body));
    const count = recording.observations.length;
    expect(recording.provider).toBe(provider);
    requests.push(count);
    return Response.json({provider, market_id:recording.market_id, source:"Fixture", observation_count:count,
      pending_at_end:count===2, account:{cash:count===2 ? "100":"97.4", fees:count===2 ? "0":"0.1"},
      events:recording.observations.map((r:{captured_at_ms:number}, i:number) =>
        ({at_ms:r.captured_at_ms, ...(i===2 ? {status:"filled",order:{filled:"5",intent:"buy_yes", fee:"0.1"}}
          : {status:"waiting",reason:"awaiting_post_intent_book"})}))});
  }));
  render(<PredictionRunsPanel initiallyOpen />);
  fireEvent.click(screen.getByText("Why is the paper run waiting?"));
  fireEvent.change(screen.getByLabelText("Example venue"),{target:{value:provider}});
  expect(requests).toEqual([]);
  fireEvent.click(screen.getByRole("button",{name:"Replay the repeated book"}));
  await screen.findByText(/same timestamp/);
  fireEvent.click(screen.getByRole("button",{name:"Replay a later book"}));
  await screen.findByText(/5 YES contracts filled/);
  expect(requests).toEqual([2,3]);
});

it("missing evidence cannot display a sample fill", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url:string) => Response.json(url.endsWith("/runs") ? {runs:[]} : {})));
  render(<PredictionRunsPanel initiallyOpen />);
  fireEvent.click(screen.getByText("Why is the paper run waiting?"));
  fireEvent.click(screen.getByRole("button",{name:"Replay the repeated book"}));
  await screen.findByText(/Example unavailable/);
  expect(screen.queryByText(/contracts filled/)).toBeNull();
});
