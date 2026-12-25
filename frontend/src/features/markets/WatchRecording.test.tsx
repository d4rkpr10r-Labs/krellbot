import {createHash} from "node:crypto";
import {act, cleanup, fireEvent, render, screen, waitFor} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {PredictionReplay} from "./PredictionReplay";
import {Watchlist, useWatchlist} from "./Watchlist";
import type {PredictionPack} from "./PredictionPack";

vi.mock("../../session", () => ({getCsrf: () => "fixture"}));
afterEach(() => {cleanup(); vi.unstubAllGlobals();});

const key = {provider:"polymarket" as const, market_id:"123"};
const pack:PredictionPack = {
  schema_version:2, asset_class:"event_contract", id:"weather", leg_policy:"best_edge", market:key,
  minimum_edge:"0.02", forecast:{as_of_ms:1, expires_at_ms:99999, probability_yes:"0.1", input_version:"manual", source:"test"},
  risk:{max_open_markets:1, per_order_contracts:"2", per_market_capital:"10", per_run_capital:"10", max_loss:"10"},
};
const BYTES = "1234";
const sha256 = createHash("sha256").update(BYTES).digest("hex");
const meta = {
  ...key, first_sequence:3, last_sequence:4, latest_sequence:4, boundary:"capture_gap",
  first_ms:1000, last_ms:16000, source:"Fixture", book_count:2, observation_count:2, gaps_over_60s:0,
  sha256, bytes:BYTES.length, native_sha256:"b".repeat(64), rules_sha256:"a".repeat(64),
};
const CHANGED = "The range no longer matches its recording SHA-256. Check it again.";
const click = (name:string) => fireEvent.click(screen.getByRole("button", {name}));
const refused = (status:number, code:string) => Response.json({error:{code, message:"server text"}}, {status});
/** The checked bytes as the route streams them. Its Blob is the page's own, as a browser's would be. */
function download(bytes:string, digest = sha256) {
  const response = new Response(bytes, {headers:{"X-Recording-SHA256":digest, "Content-Length":String(bytes.length)}});
  Object.defineProperty(response, "blob", {value:async () => new Blob([bytes])});
  return response;
}
function Listing() {
  return <Watchlist watch={useWatchlist()} url={()=>"#"}/>;
}
/** Opens a row's or a pack's watched recording. Its body renders only while it is open. */
async function open(review = "Review range") {
  fireEvent.click(await screen.findByText("Watched recording"));
  await screen.findByRole("button", {name:review});
}
async function replay() {
  render(<PredictionReplay {...key} saved={{pack, pack_revision:"c".repeat(64)}}/>);
  await open();
}
function read(blob:Blob) {
  return new Promise<string>(resolve => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.readAsText(blob);
  });
}

it("captures only the chosen venue when pressed, never on opening, saving or reviewing a watch", async () => {
  const calls:[string, RequestInit][] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, options:RequestInit) => {
    calls.push([url, options]);
    if (url.endsWith("/prediction-watchlist")) return Response.json({items:[{...key, title:"Question", saved_at_ms:1}],
      coverage:{kalshi:0, polymarket:1}});
    if (url.endsWith("/recording")) return Response.json(meta);
    expect(url).toBe("/api/v1/prediction-watchlist/capture");
    if (options.method==="POST") return Response.json({attempts:{kalshi:0, polymarket:1}, captured:0, gaps:1,
      backlog:{kalshi:0, polymarket:0}});
    return Response.json({items:[{...key, latest:{sequence:4, observed_ms:16000, next_due_ms:31000, gap:"read_failed"}}]});
  }));
  render(<Listing/>);
  click("Open watchlist");
  // A closed row renders only its summary.
  await screen.findByText("Watched recording");
  expect(document.querySelector(".market-watch-recording button, .market-watch-recording input")).toBeNull();
  await open("Review range for Question");
  // Each row's controls name its contract for a screen reader.
  expect(screen.getByText("Watched recording").textContent).toBe("Watched recording for Question");
  expect(screen.getByLabelText("First sequence for Question")).toBeDefined();
  click("Review range for Question");
  await screen.findByText(meta.native_sha256);
  expect(calls.map(([url]) => url)).toEqual(["/api/v1/prediction-watchlist", "/api/v1/prediction-watchlist/recording"]);
  expect(screen.queryByRole("button", {name:"Capture due Kalshi watches"})).toBeNull();
  // Reviewing in the watchlist offers a download only.
  expect(screen.queryByRole("button", {name:"Use in paper replay"})).toBeNull();
  click("Capture due Polymarket watches");
  expect((await screen.findByText(/^Polymarket · 1 checked/)).textContent)
    .toBe("Polymarket · 1 checked · 0 captured · 1 gap recorded · 0 still due");
  expect(new Headers(calls[2][1].headers).get("X-Krellbot-CSRF")).toBe("fixture");
  expect(JSON.parse(String(calls[2][1].body))).toEqual({polymarket:5});
  click("Check local coverage for Question");
  await screen.findByText(/^Latest sequence 4 · the read failed · 1970-01-01T00:00:16\.000Z/);
  expect(calls).toHaveLength(4);
});

it("reports a capture attempt that stored nothing new, as when the worker saved that observation first", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url:string) => url.endsWith("/prediction-watchlist")
    ? Response.json({items:[{...key, title:"Question", saved_at_ms:1}], coverage:{kalshi:0, polymarket:1}})
    : Response.json({attempts:{kalshi:0, polymarket:1}, captured:0, gaps:0, backlog:{kalshi:0, polymarket:3}})));
  render(<Listing/>);
  click("Open watchlist");
  fireEvent.click(await screen.findByRole("button", {name:"Capture due Polymarket watches"}));
  expect(await screen.findByText("Polymarket · 1 checked · 0 captured · 0 gaps recorded · 3 still due")).toBeDefined();
  expect(screen.queryByRole("alert")).toBeNull();
});

it.each([
  [403, "prediction_offline", "Capture needs public provider data. Offline sample mode is on, so nothing was captured."],
  [409, "capture_busy", "A capture pass is using the local archive. Try again in a few seconds."],
  [400, "invalid_capture_budget", "The workstation refused this capture budget, so nothing was captured. Reload the page, then try again."],
])("puts a %i %s capture refusal in plain words", async (status, code, words) => {
  vi.stubGlobal("fetch", vi.fn(async (url:string) => url.endsWith("/prediction-watchlist")
    ? Response.json({items:[{...key, title:"Question", saved_at_ms:1}], coverage:{kalshi:0, polymarket:1}})
    : refused(status, code)));
  render(<Listing/>);
  click("Open watchlist");
  fireEvent.click(await screen.findByRole("button", {name:"Capture due Polymarket watches"}));
  expect((await screen.findByRole("alert")).textContent).toBe(words);
});

it.each([
  {attempts:{kalshi:0, polymarket:1}, captured:2, gaps:0},
  {attempts:{kalshi:0, polymarket:6}, captured:0, gaps:0},
  {attempts:{kalshi:1, polymarket:1}, captured:1, gaps:0},
])("shows a capture answer it cannot check as unknown: %j", async answer => {
  vi.stubGlobal("fetch", vi.fn(async (url:string) => url.endsWith("/prediction-watchlist")
    ? Response.json({items:[{...key, title:"Question", saved_at_ms:1}], coverage:{kalshi:0, polymarket:1}})
    : Response.json({...answer, backlog:{kalshi:0, polymarket:0}})));
  render(<Listing/>);
  click("Open watchlist");
  fireEvent.click(await screen.findByRole("button", {name:"Capture due Polymarket watches"}));
  expect((await screen.findByRole("alert")).textContent).toMatch(/what happened is unknown\. Check local coverage/);
  expect(screen.queryByText(/still due/)).toBeNull();
});

it.each([{native_sha256:null}, {rules_sha256:true}, {book_count:3}, {first_sequence:2}, {latest_sequence:2},
  {market_id:"124"}, {boundary:"unknown"}, {boundary:["capture_gap"]}, {bytes:0}, {bytes:256 * 1024 * 1024},
  {gaps_over_60s:1}, {last_ms:31000}, {boundary:"archive_start"}, {boundary:"recent_limit"},
  {first_sequence:1, last_sequence:101, latest_sequence:101, observation_count:101, boundary:"archive_start"},
])("refuses a review that does not match its request: %j", async invalid => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({...meta, ...invalid})));
  await replay();
  click("Review range");
  expect((await screen.findByRole("alert")).textContent).toMatch(/could not be checked, so nothing from it is shown/);
  expect(screen.queryByRole("button", {name:"Use in paper replay"})).toBeNull();
  expect(screen.queryByRole("button", {name:"Download recording"})).toBeNull();
});

it.each([[1536, "1.5 KiB"], [3 * 1024 * 1024, "3.00 MiB"]])("states a %i byte file as %s", async (bytes, size) => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({...meta, bytes})));
  await replay();
  click("Review range");
  expect(await screen.findByText(new RegExp("^The file is "+size+", within"))).toBeDefined();
});

it("accepts a latest range that starts after an observation replay refuses", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({...meta, boundary:"observation_refused"})));
  await replay();
  click("Review range");
  expect(await screen.findByText(/starts after an observation that replay refuses/)).toBeDefined();
});

it("downloads the reviewed range only once its received bytes hash to the reviewed digest", async () => {
  const createObjectURL = vi.fn((_:Blob) => "blob:checked");
  vi.stubGlobal("URL", class extends URL { static createObjectURL = createObjectURL; static revokeObjectURL = vi.fn(); });
  const bodies:unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, options:RequestInit) => {
    if (url.endsWith("/prediction-watchlist")) return Response.json({items:[{...key, title:"Question", saved_at_ms:1}],
      coverage:{kalshi:0, polymarket:1}});
    const body = JSON.parse(String(options.body));
    bodies.push(body);
    return body.sha256 ? download(BYTES) : Response.json(meta);
  }));
  render(<Listing/>);
  click("Open watchlist");
  await open("Review range for Question");
  click("Review range for Question");
  await screen.findByText(meta.native_sha256);
  expect(screen.getByText(/^The file is 4 bytes, within the replay import limit/)).toBeDefined();
  click("Download recording for Question");
  expect((await screen.findByText(/^Downloaded/)).textContent)
    .toBe("Downloaded polymarket-123-3-4.json · its bytes match the reviewed SHA-256.");
  expect(bodies).toEqual([key, {...key, first_sequence:3, last_sequence:4, sha256}]);
  expect(await read(createObjectURL.mock.calls[0][0])).toBe(BYTES);
});

it("sends the checked bytes to the saved pack's replay with the reviewed digest, and focuses their summary", async () => {
  const calls:[string, Record<string, unknown> | Blob][] = [];
  vi.stubGlobal("fetch", vi.fn(async (url:string, options:RequestInit) => {
    expect(new Headers(options.headers).get("X-Krellbot-CSRF")).toBe("fixture");
    if (url.endsWith("/import")) {
      calls.push([url, options.body as Blob]);
      return Response.json({error:{message:"Test replay reached"}}, {status:400});
    }
    const body = JSON.parse(String(options.body));
    calls.push([url, body]);
    return body.sha256 ? download(BYTES) : Response.json(meta);
  }));
  await replay();
  const review = screen.getByRole("button", {name:"Review range"});
  review.focus();
  fireEvent.click(review);
  await screen.findByText(meta.native_sha256);
  expect(document.activeElement).toBe(screen.getByRole("region", {name:"Recording preview"}));
  expect(screen.getByText(/A replay is a paper simulation on these recorded prices/).textContent).toMatch(/not market performance/);
  const use = screen.getByRole("button", {name:"Use in paper replay"});
  use.focus();
  fireEvent.click(use);
  await waitFor(() => expect(screen.getByLabelText(/Expected recording SHA/)).toHaveProperty("value", sha256));
  expect(document.activeElement).toBe(screen.getByRole("region", {name:"Recording preview"}));
  expect(screen.getByRole("region", {name:"Recording preview"}).textContent).toContain(sha256);
  click("Replay recording");
  await screen.findByText("Test replay reached");
  expect(calls.slice(0, 2)).toEqual([
    ["/api/v1/prediction-watchlist/recording", key],
    ["/api/v1/prediction-watchlist/recording", {...key, first_sequence:3, last_sequence:4, sha256}],
  ]);
  const [path, sent] = calls[2];
  expect(path).toBe("/api/v1/prediction-replay/import");
  const text = await read(sent as Blob);
  expect(JSON.parse(text.split("\n")[0]).recording_sha256).toBe(sha256);
  expect(text.slice(text.indexOf("\n") + 1)).toBe(BYTES);
});

it.each([
  ["Download recording", "1235", sha256, /do not match the reviewed SHA-256/],
  ["Use in paper replay", "1235", sha256, /do not match the reviewed SHA-256/],
  ["Use in paper replay", BYTES, "0".repeat(64), /do not match the reviewed SHA-256/],
  ["Download recording", "123", sha256, /ended before the whole file arrived/],
])("refuses altered or short bytes before %s", async (action, bytes, header, message) => {
  const createObjectURL = vi.fn(() => "blob:unexpected");
  vi.stubGlobal("URL", class extends URL { static createObjectURL = createObjectURL; });
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(meta))
    .mockResolvedValueOnce(download(bytes, header));
  vi.stubGlobal("fetch", fetcher);
  await replay();
  click("Review range");
  await screen.findByText(meta.native_sha256);
  const pressed = screen.getByRole("button", {name:action});
  pressed.focus();
  fireEvent.click(pressed);
  expect((await screen.findByRole("alert")).textContent).toMatch(message);
  expect(createObjectURL).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", {name:"Replay recording"})).toBeNull();
  // The next download starts from a fresh review, and focus waits on its button.
  expect(screen.queryByRole("button", {name:action})).toBeNull();
  expect(document.activeElement).toBe(screen.getByRole("button", {name:"Review range"}));
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("drops a watched recording whose download ends after the replay started other work", async () => {
  let deliver:(blob:Blob) => void = () => {};
  let signal:AbortSignal | undefined;
  const urls:string[] = [];
  vi.stubGlobal("fetch", vi.fn((url:string, options:RequestInit) => {
    urls.push(url);
    if (url.includes("/observation?")) return new Promise<Response>(() => {});
    if (!JSON.parse(String(options.body)).sha256) return Promise.resolve(Response.json(meta));
    signal = options.signal ?? undefined;
    const response = new Response(null, {headers:{"X-Recording-SHA256":sha256}});
    Object.defineProperty(response, "blob", {value:() => new Promise<Blob>(resolve => { deliver = resolve; })});
    return Promise.resolve(response);
  }));
  await replay();
  click("Review range");
  await screen.findByText(meta.native_sha256);
  click("Use in paper replay");
  expect(await screen.findByText("Receiving the recording and checking its SHA-256…")).toBeDefined();
  await waitFor(() => expect(signal).toBeDefined());
  click("Capture observation");
  expect(urls.at(-1)).toMatch(/\/observation\?/);
  expect(signal?.aborted).toBe(true);
  // Every read of the page's Blob settles before the next task, so the whole late answer is handled here.
  await act(async () => {
    deliver(new Blob([BYTES]));
    await new Promise(resolve => setTimeout(resolve, 0));
  });
  expect(screen.queryByLabelText(/Expected recording SHA/)).toBeNull();
  expect(screen.queryByRole("region", {name:"Recording preview"})).toBeNull();
  expect(screen.queryByText(/polymarket-123-3-4\.json/)).toBeNull();
});

it("forgets the digest it filled in once another file is chosen, but keeps one the person typed", async () => {
  vi.stubGlobal("fetch", vi.fn(async (_url:string, options:RequestInit) =>
    JSON.parse(String(options.body)).sha256 ? download(BYTES) : Response.json(meta)));
  const recording = {format:"krellbot.prediction-recording.v1", ...key, source:"Fixture",
    observations:[{captured_at_ms:1796256000002}, {captured_at_ms:1796256000003}]};
  const choose = () => fireEvent.change(screen.getByLabelText("Import recording"),
    {target:{files:[{size:600, text:async () => JSON.stringify(recording)}]}});
  const expected = () => screen.getByLabelText(/Expected recording SHA/) as HTMLInputElement;
  await replay();
  for (const typed of ["", "d".repeat(64)]) {
    click("Review range");
    await screen.findByText(meta.native_sha256);
    click("Use in paper replay");
    await waitFor(() => expect(expected().value).toBe(sha256));
    if (typed) fireEvent.change(expected(), {target:{value:typed}});
    choose();
    await screen.findByText(/^Imported file · declared source Fixture/);
    expect(expected().value).toBe(typed);
    click("Clear recording");
    await open();
  }
});

it("shows the route's own message when the archive changed between review and download", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(meta))
    .mockResolvedValueOnce(refused(409, "recording_changed"));
  vi.stubGlobal("fetch", fetcher);
  await replay();
  click("Review range");
  await screen.findByText(meta.native_sha256);
  click("Use in paper replay");
  expect((await screen.findByRole("alert")).textContent).toBe(CHANGED);
  expect(screen.queryByRole("button", {name:"Use in paper replay"})).toBeNull();
  expect(screen.queryByLabelText(/Expected recording SHA/)).toBeNull();
});

it.each([
  [404, "watch_not_found", "This market is not on the watchlist. Watch it under Markets"],
  [409, "watchlist_unreadable", "Reopen the watchlist"],
  [404, "observations_not_found", "Capture its venue from the watchlist"],
  [409, "forecast_withheld", "withholds this market until its test set is revealed, so nothing was exported. Choose another market"],
  [503, "forecasts_unavailable", "Open Forecast evaluation"],
  [409, "capture_gap", "If the latest capture failed, end the range before it."],
  [409, "terms_changed", "Choose a range on one side of the change."],
  [409, "observation_unverifiable", "damaged or was changed outside Krellbot, so nothing was exported. Choose a range"],
  [409, "observation_refused", "Replay refuses an archived observation in this range, so nothing was exported."],
  [409, "private_content", "looks like a password, key or local path, so nothing was exported."],
  [409, "recording_changed", CHANGED],
  [413, "recording_too_large", "Choose fewer observations."],
  [409, "export_busy", "Wait for it to end, then try again."],
  [409, "export_stopped", "Try again."],
  [409, "capture_busy", "Try again in a few seconds."],
  [409, "capture_interrupted", "Capture the venue once to clear it"],
  [503, "capture_unavailable", "If a capture stopped part way, capture its venue once to clear the unfinished write"],
  [503, "storage_error", "Free some disk space"],
  [503, "workstation_stopping", "Start it again"],
  [400, "invalid_request", "Enter whole sequence numbers"],
  [413, "payload_too_large", "Reload the page"],
  [400, "invalid_capture_request", "Reload the page"],
  [409, "something_new", "gave an answer this page does not recognise, so what happened is unknown."],
  [401, "", "Reload the page and log in again."],
  [403, "", "This page's session has ended. Reload the page, then try again."],
  [403, "remote_read_only", "Tailscale sessions are read-only."],
])("puts a %i %s refusal in plain words with the next step", async (status, code, words) => {
  vi.stubGlobal("fetch", vi.fn(async () => status === 403 && !code ? Response.json({detail:"csrf required"}, {status})
    : code === "remote_read_only" ? Response.json({code, message:"server text"}, {status}) : refused(status, code)));
  await replay();
  click("Review range");
  const alert = (await screen.findByRole("alert")).textContent;
  expect(alert).toContain(words);
  expect(alert).not.toContain("server text");
});

it("says the workstation did not answer when it is offline", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
  await replay();
  click("Check local coverage");
  expect((await screen.findByRole("alert")).textContent)
    .toBe("The workstation did not answer. Check that it is running, then try again.");
});

it("shows a coverage answer due before its own capture as unknown", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({items:[{...key,
    latest:{sequence:4, observed_ms:16000, next_due_ms:15999, gap:null}}]})));
  await replay();
  click("Check local coverage");
  expect((await screen.findByRole("alert")).textContent).toMatch(/what happened is unknown/);
  expect(screen.queryByText(/^Latest sequence/)).toBeNull();
});

it("sends a market no longer watched to Markets to check its coverage", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({items:[]})));
  await replay();
  click("Check local coverage");
  expect(await screen.findByText("This market is not on the watchlist. Watch it under Markets to check its coverage."))
    .toBeDefined();
});

it("keeps an empty capture history unknown", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({items:[{...key, latest:null}]})));
  await replay();
  click("Check local coverage");
  expect(await screen.findByText(/so its coverage is unknown\. Capture its venue to start\./)).toBeDefined();
});

it("drops a late answer once its watch is gone", async () => {
  let signal:AbortSignal | undefined;
  let answer:(response:Response) => void = () => {};
  vi.stubGlobal("fetch", vi.fn((url:string, options:RequestInit) => {
    if (url.endsWith("/prediction-watchlist")) return Promise.resolve(Response.json({
      items:[{...key, title:"Question", saved_at_ms:1}], coverage:{kalshi:0, polymarket:1}}));
    signal = options.signal ?? undefined;
    return new Promise<Response>(resolve => { answer = resolve; });
  }));
  render(<Listing/>);
  click("Open watchlist");
  await open("Review range for Question");
  click("Review range for Question");
  await waitFor(() => expect(signal).toBeDefined());
  click("Close watchlist");
  expect(signal?.aborted).toBe(true);
  await act(async () => answer(Response.json(meta)));
  click("Open watchlist");
  await open("Review range for Question");
  expect(screen.queryByText(meta.native_sha256)).toBeNull();
});

it("never silently substitutes another explicit sequence range and forgets a review once a sequence changes", async () => {
  const fetcher = vi.fn(async (_url:string, _init:RequestInit) => Response.json(meta));
  vi.stubGlobal("fetch", fetcher);
  await replay();
  click("Review range");
  await screen.findByText(meta.native_sha256);
  fireEvent.change(screen.getByLabelText("First sequence"), {target:{value:"1"}});
  expect(screen.queryByRole("button", {name:"Use in paper replay"})).toBeNull();
  click("Review range");
  expect((await screen.findByRole("alert")).textContent).toMatch(/^Enter whole sequence numbers/);
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText("Last sequence"), {target:{value:"2"}});
  expect(screen.queryByRole("alert")).toBeNull();
  click("Review range");
  await screen.findByRole("alert");
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(JSON.parse(String(fetcher.mock.calls[1][1].body))).toEqual({...key, first_sequence:1, last_sequence:2});
  expect(screen.queryByRole("button", {name:"Download recording"})).toBeNull();
});
