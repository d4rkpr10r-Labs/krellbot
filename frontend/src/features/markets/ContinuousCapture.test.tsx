import {act, cleanup, fireEvent, render, screen} from "@testing-library/react";
import {afterEach, beforeEach, expect, it, vi} from "vitest";
import {plainTime} from "../../components/format/timeFormat";
import {ContinuousCapture, PASS_GAP_MS} from "./ContinuousCapture";
import {Watchlist, useWatchlist} from "./Watchlist";

vi.mock("../../session", () => ({getCsrf: () => "fixture"}));

const NOW = Date.UTC(2026, 11, 26, 14, 31, 15);
const PATH = "/api/v1/prediction-watchlist/observation-pass";
const START = "Start continuous capture";
const STOP = "Stop continuous capture";
const ON = "Continuous capture is on.";
const STOPPING = "Stopping. The pass under way may finish, and no new pass will start.";
const STOPPED = "Continuous capture stopped.";
const HIDDEN = "Continuous capture stopped when this page was hidden. It runs only while the page is open and in view.";
const UNKNOWN = /^The workstation gave an answer this page does not recognise, so continuous capture stopped/;
const TERMINAL = "The terminal observation worker is already capturing in this home, so there is nothing to start here. Continuous capture stopped, and can start again once that worker exits.";
const OWN_PASS = "A continuous capture pass is still running in this home, from another tab or from this page before it was left or reloaded. Continuous capture stopped here. Use the other tab, or start it again once that pass ends.";
const clock = (ms:number) => plainTime(ms, {seconds:true}).clock;
const answer = (change:object = {}) => ({attempts:{kalshi:1, polymarket:1}, captured:2, gaps:0,
  backlog:{kalshi:0, polymarket:0}, paused:[], ...change});
const refused = (status:number, code?:string) =>
  Response.json(code ? {error:{code, message:"server text"}} : {detail:"server text"}, {status});

type Reply = Response | Promise<Response> | (() => Response | Promise<Response>);
/** Answers each pass with the next reply, repeating the last one, and records every request. */
function serve(...replies:Reply[]) {
  const fetch = vi.fn(async (_path:string, _init?:RequestInit) => {
    const reply = replies.length > 1 ? replies.shift()! : replies[0];
    const response = typeof reply === "function" ? reply() : reply;
    return (await response).clone();
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
function deferred() {
  let resolve!:(response:Response) => void;
  const promise = new Promise<Response>(done => { resolve = done; });
  return {promise, resolve};
}
async function wait(ms = 0) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}
async function press(name:string) {
  fireEvent.click(screen.getByRole("button", {name}));
  await wait();
}
const text = (pattern:RegExp) => screen.queryByText(pattern)?.textContent ?? null;
const status = () => screen.queryByRole("status")?.textContent ?? null;
const button = (name:string) => screen.getByRole<HTMLButtonElement>("button", {name});

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("asks for nothing and shows no status or alert until Start, and says it runs only while the page is open", async () => {
  const fetch = serve(Response.json(answer()));
  render(<ContinuousCapture/>);
  await wait(10 * PASS_GAP_MS);
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText(/^Continuous capture runs only while this page is open\./)).toBeDefined();
  expect(button(START).disabled).toBe(false);
  expect(button(STOP).disabled).toBe(true);
});

it("runs one pass at a time, schedules one next pass a second after each answer, and shows the last and the next", async () => {
  // The terminal worker's pace, as a number: a second from each answer to the next pass.
  expect(PASS_GAP_MS).toBe(1000);
  const fetch = serve(Response.json(answer()), Response.json(answer({attempts:{kalshi:0, polymarket:0}, captured:0})));
  render(<ContinuousCapture/>);
  await press(START);
  expect(fetch).toHaveBeenCalledTimes(1);
  const [path, init] = fetch.mock.calls[0];
  expect(path).toBe(PATH);
  expect(init).toMatchObject({method:"POST", credentials:"same-origin", redirect:"error", cache:"no-store", body:"{}"});
  expect(new Headers(init!.headers).get("X-Krellbot-CSRF")).toBe("fixture");
  expect(status()).toBe(ON);
  expect(text(/^Last pass/)).toBe("Last pass "+clock(NOW)+" · 2 checked · 2 captured · 0 gaps recorded · 0 still due");
  expect(text(/^Next pass/)).toBe("Next pass "+clock(NOW + 1000));
  await wait(999);
  expect(fetch).toHaveBeenCalledTimes(1);
  await wait(1);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(text(/^Last pass/)).toBe("Last pass "+clock(NOW + 1000)+" · no watch was due · 0 still due");
  // One pass a second: each answer schedules exactly one next pass.
  await wait(3000);
  expect(fetch).toHaveBeenCalledTimes(5);
});

it("starts no new pass once Stop is pressed during a pass, says the pass under way may finish, then shows its answer", async () => {
  const first = deferred();
  const fetch = serve(first.promise, Response.json(answer()));
  render(<ContinuousCapture/>);
  await press(START);
  expect(text(/^Pass under way/)).not.toBeNull();
  await press(STOP);
  expect(status()).toBe(STOPPING);
  expect(button(STOP).disabled).toBe(true);
  await act(async () => { first.resolve(Response.json(answer({captured:1, gaps:1}))); });
  await wait();
  expect(status()).toBe(STOPPED);
  expect(text(/^Last pass/)).toBe("Last pass "+clock(NOW)+" · 2 checked · 1 captured · 1 gap recorded · 0 still due");
  expect(text(/^Next pass/)).toBeNull();
  await wait(10 * PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

it("cancels the waiting next pass when Stop is pressed between passes", async () => {
  const fetch = serve(Response.json(answer()));
  render(<ContinuousCapture/>);
  await press(START);
  expect(text(/^Next pass/)).not.toBeNull();
  await press(STOP);
  expect(status()).toBe(STOPPED);
  expect(text(/^Next pass/)).toBeNull();
  await wait(10 * PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("never runs two passes at once when Start is pressed again while a stopped pass is still under way", async () => {
  const first = deferred();
  let calls = 0, open = 0, most = 0;
  const fetch = serve(async () => {
    calls += 1;
    open += 1;
    most = Math.max(most, open);
    try {
      return calls === 1 ? await first.promise : Response.json(answer());
    } finally {
      open -= 1;
    }
  });
  render(<ContinuousCapture/>);
  await press(START);
  await press(STOP);
  await press(START);
  expect(status()).toBe(ON);
  expect(fetch).toHaveBeenCalledTimes(1);
  await act(async () => { first.resolve(Response.json(answer())); });
  await wait();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(text(/^Next pass/)).toBe("Next pass "+clock(NOW + PASS_GAP_MS));
  await wait(PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(most).toBe(1);
});

it.each([
  ["visibilitychange", document, "hidden"],
  // A page leaving for another or for the back-forward cache, which can happen while it still shows.
  ["pagehide", window, "visible"],
] as const)("stops new passes on %s and says capture runs only while the page is open", async (event, target, shown) => {
  const fetch = serve(Response.json(answer()));
  render(<ContinuousCapture/>);
  await press(START);
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue(shown);
  await act(async () => { target.dispatchEvent(new Event(event)); });
  expect(status()).toBe(HIDDEN);
  expect(text(/^Next pass/)).toBeNull();
  visibility.mockReturnValue("visible");
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
  await wait(10 * PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(status()).toBe(HIDDEN);
  expect(button(START).disabled).toBe(false);
});

it("stops when the page is hidden during a pass, and still shows that pass's answer without starting another", async () => {
  const first = deferred();
  const fetch = serve(first.promise);
  render(<ContinuousCapture/>);
  await press(START);
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
  expect(status()).toBe(STOPPING);
  await act(async () => { first.resolve(Response.json(answer())); });
  await wait(10 * PASS_GAP_MS);
  expect(status()).toBe(HIDDEN);
  expect(text(/^Last pass/)).not.toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("starts no pass after it leaves the page, even when the pass under way answers later", async () => {
  const first = deferred();
  const fetch = serve(first.promise, Response.json(answer()));
  const errors = vi.spyOn(console, "error");
  const view = render(<ContinuousCapture/>);
  await press(START);
  view.unmount();
  await act(async () => { first.resolve(Response.json(answer())); });
  await wait(10 * PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect((fetch.mock.calls[0][1]!.signal as AbortSignal).aborted).toBe(true);
  expect(errors).not.toHaveBeenCalled();
});

it.each([
  [409, "terminal_worker_active", TERMINAL],
  [409, "observation_pass_running", /^A continuous capture pass is still running in this home, from another tab or from this page before it was left or reloaded\./],
  [409, "capture_busy", /^Another capture is running in this home, such as a Capture due button, a discovery scan or a terminal observation worker from an earlier version\. Continuous capture stopped here\./],
  [409, "watchlist_unreadable", /^The saved watchlist could not be read, so continuous capture stopped\. Reopen the watchlist to check what was saved\.$/],
  [403, "prediction_offline", /^Capture needs public provider data\. Offline sample mode is on, so continuous capture stopped/],
  [503, "workstation_stopping", /^The workstation is stopping, so continuous capture stopped\./],
  [503, "capture_unavailable", /^The local capture archive could not be read or written, so continuous capture stopped\./],
  [400, "invalid_request", /^The workstation refused this pass, so continuous capture stopped\. Reload the page/],
  [413, "payload_too_large", /^The workstation refused this pass, so continuous capture stopped\. Reload the page/],
  [403, undefined, /^This page's session has ended, so continuous capture stopped\. Reload the page, then start it again\.$/],
  [403, "remote_read_only", /^Tailscale sessions are read-only, so continuous capture cannot run here\./],
  [401, undefined, /^This page's session has ended, so continuous capture stopped\. Reload the page and log in again\.$/],
  [429, "prediction_rate_limited", UNKNOWN],
  [500, undefined, UNKNOWN],
])("stops after a %i %s answer, in plain words and without a retry", async (code, error, words) => {
  const fetch = serve(refused(code, error));
  render(<ContinuousCapture/>);
  await press(START);
  // A string is the whole text; a pattern pins how it begins or all of it.
  if(typeof words === "string") expect(screen.getByRole("alert").textContent).toBe(words);
  else expect(screen.getByRole("alert").textContent).toMatch(words);
  expect(screen.getByRole("alert").textContent).not.toMatch(/server text/);
  expect(screen.queryByRole("status")).toBeNull();
  expect(text(/^Last pass/)).toBeNull();
  await wait(60 * PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
  expect(button(START).disabled).toBe(false);
  expect(button(STOP).disabled).toBe(true);
});

it("stops and says so when the workstation does not answer", async () => {
  const fetch = serve(() => Promise.reject(new TypeError("Failed to fetch")));
  render(<ContinuousCapture/>);
  await press(START);
  expect(screen.getByRole("alert").textContent).toBe(
    "The workstation did not answer, so continuous capture stopped. Check that it is running, then start it again.");
  await wait(60 * PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it.each([
  ["not JSON", new Response("{", {headers:{"Content-Type":"application/json"}})],
  ["no paused list", Response.json({...answer(), paused:undefined})],
  ["more captured than checked", Response.json(answer({captured:3}))],
  ["more gaps than checked", Response.json(answer({gaps:3}))],
  ["a fractional count", Response.json(answer({captured:1.5}))],
  ["a negative count", Response.json(answer({backlog:{kalshi:-1, polymarket:0}}))],
  ["a missing venue", Response.json(answer({attempts:{kalshi:1}}))],
  ["an unknown paused venue", Response.json(answer({paused:["coinbase"]}))],
  ["a paused venue that was asked", Response.json(answer({paused:["kalshi"]}))],
  ["a venue paused twice", Response.json(answer({attempts:{kalshi:0, polymarket:0}, captured:0, paused:["kalshi", "kalshi"]}))],
])("stops when an answer cannot be checked: %s", async (_name, reply) => {
  const fetch = serve(reply);
  render(<ContinuousCapture/>);
  await press(START);
  expect(screen.getByRole("alert").textContent).toMatch(UNKNOWN);
  expect(text(/^Last pass/)).toBeNull();
  await wait(60 * PASS_GAP_MS);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("names a paused venue and the watches still due, and claims nothing about speed or coverage", async () => {
  serve(Response.json(answer({attempts:{kalshi:1, polymarket:0}, captured:1, backlog:{kalshi:0, polymarket:2},
    paused:["polymarket"]})));
  render(<ContinuousCapture/>);
  await press(START);
  expect(text(/^Last pass/)).toBe("Last pass "+clock(NOW)+" · 1 checked · 1 captured · 0 gaps recorded · 2 still due");
  expect(text(/paused after provider failures/)).toBe(
    "Polymarket is paused after provider failures, so the last pass asked it nothing.");
  expect(document.body.textContent).not.toMatch(/fresh|complete|every watch|p95|latency|faster|real.?time/i);
});

it("moves focus from Start to Stop and back, so the pressed button never strands it", async () => {
  serve(Response.json(answer()));
  render(<ContinuousCapture/>);
  button(START).focus();
  await press(START);
  expect(document.activeElement).toBe(button(STOP));
  await press(STOP);
  expect(document.activeElement).toBe(button(START));
});

it.each(["a refusal", "a hidden page"])("moves focus off the disabled Stop to Start after %s", async ended => {
  const first = deferred();
  serve(first.promise);
  render(<ContinuousCapture/>);
  button(START).focus();
  await press(START);
  expect(document.activeElement).toBe(button(STOP));
  if(ended === "a refusal") await act(async () => { first.resolve(refused(409, "terminal_worker_active")); });
  else {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
  }
  await wait();
  expect(button(STOP).disabled).toBe(true);
  expect(document.activeElement).toBe(button(START));
});

it("leaves focus where it was when a refusal arrives while focus is elsewhere", async () => {
  const first = deferred();
  serve(first.promise);
  render(<><input aria-label="Search"/><ContinuousCapture/></>);
  await press(START);
  const search = screen.getByRole("textbox", {name:"Search"});
  search.focus();
  await act(async () => { first.resolve(refused(409, "capture_busy")); });
  await wait();
  expect(document.activeElement).toBe(search);
});

it("stops with the terminal worker's words when one starts while the page is on, and does not try again", async () => {
  const fetch = serve(Response.json(answer()), refused(409, "terminal_worker_active"));
  render(<ContinuousCapture/>);
  await press(START);
  await wait(1000);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("alert").textContent).toBe(TERMINAL);
  expect(text(/^Last pass/)).toBe("Last pass "+clock(NOW)+" · 2 checked · 2 captured · 0 gaps recorded · 0 still due");
  expect(screen.queryByRole("status")).toBeNull();
  await wait(60_000);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("names its own pass left running when it is opened again and Start meets that pass, not another collector", async () => {
  const left = deferred();
  const fetch = serve(left.promise, refused(409, "observation_pass_running"));
  const first = render(<ContinuousCapture/>);
  await press(START);
  first.unmount();
  // The workstation still runs the pass this page asked for before it left. Opening Markets again shows a new panel.
  render(<ContinuousCapture/>);
  await press(START);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("alert").textContent).toBe(OWN_PASS);
  expect(screen.getByRole("alert").textContent).not.toMatch(/terminal|Capture due|discovery/);
});

function Listing() {
  return <Watchlist watch={useWatchlist()} url={()=>"#"}/>;
}

it("is offered only in the open watchlist with watches, never starts on opening it, and stops when it closes", async () => {
  let items = [{provider:"kalshi", market_id:"KX-1", title:"Question", saved_at_ms:NOW}];
  const passes = vi.fn(async () => Response.json(answer({attempts:{kalshi:1, polymarket:0}, captured:1})));
  vi.stubGlobal("fetch", vi.fn(async (path:string) => path === PATH ? passes()
    : Response.json({items, coverage:{kalshi:items.length, polymarket:0}})));
  render(<Listing/>);
  expect(screen.queryByRole("region", {name:"Continuous capture"})).toBeNull();
  await press("Open watchlist");
  expect(screen.getByRole("region", {name:"Continuous capture"})).toBeDefined();
  expect(passes).not.toHaveBeenCalled();
  await press(START);
  expect(passes).toHaveBeenCalledTimes(1);
  await press("Close watchlist");
  expect(screen.queryByRole("region", {name:"Continuous capture"})).toBeNull();
  await wait(10 * PASS_GAP_MS);
  expect(passes).toHaveBeenCalledTimes(1);
  items = [];
  await press("Open watchlist");
  expect(screen.queryByRole("button", {name:START})).toBeNull();
});
