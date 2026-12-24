import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EntryFreezeProvider } from "../operations/EntryFreeze";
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

type Frame = {captured_at_ms:number};
type Money = {cash:string; fees:string};

/** A replay reply that matches the request, as the isolated replay route sends it. */
function replayReply(body: string, filled: Money = {cash:"97.4125", fees:"0.0875"}) {
  const {recording} = JSON.parse(body);
  const count = recording.observations.length;
  return Response.json({provider:recording.provider, market_id:recording.market_id, source:"Fixture",
    observation_count:count, pending_at_end:count === 2, account:count === 2 ? {cash:"100", fees:"0"} : filled,
    events:recording.observations.map((r:Frame, i:number) => ({at_ms:r.captured_at_ms, ...(i === 2
      ? {status:"filled", order:{filled:"5", intent:"buy_yes", fee:filled.fees}}
      : {status:"waiting", reason:"awaiting_post_intent_book"})}))});
}

function waitingRun(state = "armed") {
  const now = Date.now();
  return {
    provider:"kalshi", market_id:"123", state, run_id:"example", source:"forecast", last_check_ms:now-10,
    last_decision:{status:"waiting", reason:"awaiting_post_intent_book", decision_book_ms:now-20},
    account:{cash:"10", available:"10", reserved:"0", positions:[], orders:[], fees:"0", realized_pnl:"0"},
    signal:{created_ms:now-10}, expires_at_ms:now+120000, as_of_ms:now-2000,
    capital:"10", probability_yes:"0.9", minimum_edge:"0.02",
  };
}

/** Open the guide once the runs have loaded, so its status region is the only one. */
async function openGuide() {
  render(<PredictionRunsPanel initiallyOpen />);
  await screen.findByText("No prediction paper runs yet.");
  fireEvent.click(screen.getByText("Why is the paper run waiting?"));
}

it("says a waiting entry cannot fill while new entries are frozen", async () => {
  const scheduler = {enabled:true, prediction_offline:false, next_tick_ms:Date.now()+20000,
    tick_interval_ms:3600000, max_prediction_runs:2};
  vi.stubGlobal("fetch", vi.fn(async (url:string) => Response.json(
    url === "/api/v1/operations/entry-freeze" ? {engaged:true, generation:3}
      : url.endsWith("/runs") ? {runs:[waitingRun()]} : {schema_version:"1", scheduler})));
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><PredictionRunsPanel initiallyOpen /></EntryFreezeProvider>);
  const card = within(await screen.findByRole("article",{name:"example"}));
  expect(await card.findByText("New entries are frozen. No check can fill an entry until the freeze is released."))
    .toBeDefined();
  expect(card.queryByText(/book observed after the decision/)).toBeNull();
});

it("reads only the runs for a stopped run that is waiting, and says no entry check is scheduled", async () => {
  const fetch = vi.fn(async (url:string) => Response.json(url.endsWith("/runs") ? {runs:[waitingRun("stopped")]} : {}));
  vi.stubGlobal("fetch", fetch);
  render(<PredictionRunsPanel initiallyOpen />);
  const card = within(await screen.findByRole("article",{name:"example"}));
  expect(card.getByText("New entries are stopped. No entry check is scheduled.")).toBeDefined();
  expect(card.getByText("No scheduled work for this run.")).toBeDefined();
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/api/v1/prediction-paper/runs"]);
});

it("labels the examples and their result as made-up data, not market results", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url:string, init?:RequestInit) =>
    url.endsWith("/runs") ? Response.json({runs:[]}) : replayReply(String(init?.body))));
  await openGuide();
  expect(screen.getByText(/made-up examples, not market data or results/)).toBeDefined();
  fireEvent.click(screen.getByRole("button",{name:"Replay the repeated book"}));
  await screen.findByText(/same timestamp/);
  fireEvent.click(screen.getByRole("button",{name:"Replay a later book"}));
  await screen.findByText(/5 YES contracts filled/);
  expect(screen.getByRole("status").textContent)
    .toContain("Made-up example · Remaining cash 97.4125 USD · Fees 0.0875 USD");
});

it("keeps keyboard focus on the replay button and announces the replay while it runs", async () => {
  let release = () => {};
  const fetch = vi.fn((url:string, init?:RequestInit) => url.endsWith("/runs")
    ? Promise.resolve(Response.json({runs:[]}))
    : new Promise<Response>(resolve => { release = () => resolve(replayReply(String(init?.body))); }));
  vi.stubGlobal("fetch", fetch);
  await openGuide();
  const button = screen.getByRole("button",{name:"Replay the repeated book"}) as HTMLButtonElement;
  button.focus();
  fireEvent.click(button);
  expect(screen.getByRole("status").textContent).toContain("Replaying the example…");
  expect(button.disabled).toBe(false);
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(fetch.mock.calls.filter(([path]) => path === "/api/v1/prediction-replay")).toHaveLength(1);
  release();
  await screen.findByText(/same timestamp/);
  expect(document.activeElement).toBe(button);
  expect(button.textContent).toBe("Replay a later book");
  expect(button.getAttribute("aria-disabled")).toBe("false");
});

it.each([401, 403])("asks to reconnect when the workstation refuses the session with %i", async status => {
  vi.stubGlobal("fetch", vi.fn(async (url:string) =>
    url.endsWith("/runs") ? Response.json({runs:[]}) : new Response(null, {status})));
  await openGuide();
  fireEvent.click(screen.getByRole("button",{name:"Replay the repeated book"}));
  expect((await screen.findByRole("alert")).textContent).toBe("Reconnect to the workstation and try again.");
  expect(screen.queryByText(/same timestamp/)).toBeNull();
});

it("does not show a fill whose cash and fees do not add up exactly", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url:string, init?:RequestInit) => url.endsWith("/runs")
    ? Response.json({runs:[]}) : replayReply(String(init?.body), {cash:"97.4125000000000001", fees:"0.0875"})));
  await openGuide();
  fireEvent.click(screen.getByRole("button",{name:"Replay the repeated book"}));
  await screen.findByText(/same timestamp/);
  fireEvent.click(screen.getByRole("button",{name:"Replay a later book"}));
  expect((await screen.findByRole("alert")).textContent).toBe("Example unavailable. The replay could not be verified.");
  expect(screen.queryByText(/contracts filled/)).toBeNull();
});
