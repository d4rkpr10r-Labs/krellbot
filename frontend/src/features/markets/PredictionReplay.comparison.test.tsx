import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { clearCsrf, redeemBootstrap } from "../../session";
import { EventDifference } from "./EventDifference";
import type { PredictionPack } from "./PredictionPack";
import { PredictionReplay } from "./PredictionReplay";

afterEach(() => { cleanup(); clearCsrf(); vi.unstubAllGlobals(); });

const pack: PredictionPack = {
  schema_version: 2, asset_class: "event_contract", id: "demo", minimum_edge: "0.02", leg_policy: "best_edge",
  market: { provider: "kalshi", market_id: "KX" },
  forecast: { probability_yes: "0.84", source: "station", input_version: "2", as_of_ms: 1, expires_at_ms: 1000000 },
  risk: { per_order_contracts: "2", per_market_capital: "10", per_run_capital: "14", max_loss: "4", max_open_markets: 1 },
};
const evidence = {
  format: "krellbot.prediction-evidence.v1", kind: "exact", pack_sha256: "1".repeat(64),
  recording_sha256: "2".repeat(64), scenario_sha256: "3".repeat(64),
  effective_pack_sha256: "1".repeat(64), ordered_decisions_sha256: "5".repeat(64),
  cash_sha256: "6".repeat(64), metadata_sha256: "7".repeat(64),
  scenario: {changes: {}}, metadata: {},
} as const;
const saved = {pack, pack_revision: evidence.pack_sha256};

// The shapes below follow src/krellbot/predictions/comparison.py and replay.py on main.
function check(at_ms: number, status: string, reason: string, more: object = {}) {
  return {provider: "kalshi", market_id: "KX", event: "KX", native_sha256: null, pack_revision: evidence.pack_sha256,
    at_ms, status, reason, intent: null, quantity: null, price: null, filled: null, fee: null, cash_change: null,
    payout: null, ...more};
}
const waiting = (at_ms: number) =>
  check(at_ms, "waiting", "awaiting_post_intent_book", {intent: "buy_yes", quantity: "2.00", price: "0.50"});
const none = {data: null, timing: null, gate: null, fill: null, cost: null, settlement: null};
const zero = {data: 0, timing: 0, gate: 0, fill: 0, cost: 0, settlement: 0, unmatched: 0};
function report(more: object = {}) {
  return {version: 1, run_id: "demo", paper_count: 2, replay_count: 2, total: 2, same: 2, counts: zero,
    first_difference: null, first_divergence: none, first_unknown: null, ...more};
}
const timingFirst = {index: 0, categories: ["timing"], paper: waiting(1796256000005), replay: waiting(1796256000000)};
const timingEarliest = {data: null, timing: 0, gate: 1, fill: 1, cost: 1, settlement: 2};
const earlyTiming = report({
  paper_count: 4, replay_count: 4, total: 4, same: 0,
  counts: {data: 0, timing: 4, gate: 3, fill: 1, cost: 3, settlement: 2, unmatched: 0},
  first_difference: timingFirst, first_divergence: timingEarliest,
});
function rerun(more: object = {}) {
  return {index: 0, scenario_sha256: evidence.scenario_sha256,
    event: {at_ms: 2000, status: "waiting", reason: "awaiting_post_intent_book", pack_revision: evidence.effective_pack_sha256},
    balance: {cash: "2", fees: "0", realized_pnl: "0"}, ...more};
}

function respond(...bodies: unknown[]) {
  vi.stubGlobal("fetch", vi.fn(async () => {
    const next = bodies.shift();
    return next instanceof Response ? next : Response.json(next);
  }));
}
function panel() {
  return render(<EventDifference evidence={evidence} strategy={saved} recording="{}" />);
}
function share(label: string) {
  return screen.getByText(label, {selector: "dt"}).nextElementSibling?.textContent;
}
async function compare() {
  fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
  return screen.findByRole("heading", {name: /^(First difference|All recorded decisions agree)/});
}
async function refused(message: string) {
  expect(await screen.findByText(message)).toBeDefined();
  expect(screen.queryByText("All recorded decisions agree")).toBeNull();
  expect(screen.queryByText(/First difference/)).toBeNull();
}
/** The local clock to the millisecond, readable next to the replay's own local event times. */
function localTime(ms: number, millis: string) {
  const clock = new Date(ms).toLocaleTimeString("en-US").replace(/\s/g, " ").replace(/ (AM|PM)$/, "." + millis + " $1");
  return plainTime(ms).date + ", " + clock;
}
const bothSides = {paper: waiting(1796256000005), replay: waiting(1796256000000)};

it("compares the completed saved replay and reruns its first dispute locally", async () => {
  const recording = {format: "krellbot.prediction-recording.v1", ...pack.market, source: "Fixture",
    observations: [{captured_at_ms: 1000}, {captured_at_ms: 2000}]};
  const calls: RequestInit[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit) => {
    if (path.endsWith("/session/bootstrap")) return Response.json({csrf_token: "fixture-csrf"});
    if (path !== "/api/v1/prediction-replay") throw new Error("Unexpected route");
    calls.push(options);
    if (calls.length === 1) return Response.json({
      label: "Replay of recorded data", observation_count: 2, gaps_over_60s: 0,
      account: {cash:"2", fees:"0", realized_pnl:"0"}, events: [], evidence,
    });
    if (calls.length === 2) return Response.json(report({
      paper_count: 1, same: 1, counts: {...zero, unmatched: 1},
      first_difference: {index: 1, categories: ["unmatched"], paper: null, replay: waiting(2000)}, first_unknown: 1,
    }));
    return Response.json(rerun({index: 1}));
  }));
  await redeemBootstrap("test");
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"), {target:{files:[{size:200, text:async () => JSON.stringify(recording)}]}});
  fireEvent.click(await screen.findByRole("button", {name:"Replay recording"}));
  fireEvent.click(await screen.findByRole("button", {name:"Why different?"}));
  const heading = await screen.findByRole("heading", {name: "First difference at check 2"});
  await waitFor(() => expect(document.activeElement).toBe(heading));
  expect(screen.getByText(/Paper evidence unavailable/)).toBeDefined();
  expect(share("Unmatched")).toBe("1 of 2 · first at check 2");
  expect(share("Data")).toBe("At least 0 of 2");
  expect(screen.getByText(/1 paper check read .* 2 replay checks · 1 equal\./)).toBeDefined();
  // The comparison follows the evidence hashes, their export and its note.
  const exported = screen.getByText(/Forecast source text and account records stay here/);
  expect(exported.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect((screen.getByLabelText("Replay check") as HTMLSelectElement).value).toBe("2");
  fireEvent.click(screen.getByRole("button", {name:"Rerun decision 2"}));
  expect(await screen.findByText(/Local rerun at check 2/)).toBeDefined();
  for (const [i, call] of calls.slice(1).entries()) {
    expect(call).toMatchObject({method:"POST",headers:{"X-Krellbot-CSRF":"fixture-csrf"}});
    expect(JSON.parse(String(call.body))).toEqual({recording, strategy:saved, recording_sha256:evidence.recording_sha256,
      comparison:{scenario_sha256:evidence.scenario_sha256, ...(i === 1 && {rerun_index:1})}});
  }
  fireEvent.click(screen.getByLabelText("Try a variant"));
  expect(screen.queryByText("First difference at check 2")).toBeNull();
});

it("sends an imported recording byte for byte and a variant's changes with each comparison", async () => {
  const variant = {...evidence, kind: "variant", effective_pack_sha256: "4".repeat(64),
    scenario: {changes: {"risk.max_loss": "2.00"}}};
  // Spacing and key order a re-encoding would change.
  const text = '{ "source": "Fixture", "format": "krellbot.prediction-recording.v1", "provider": "kalshi",\n' +
    '  "market_id": "KX", "observations": [ {"captured_at_ms": 1000}, {"captured_at_ms": 2000} ] }';
  const bodies: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_: string, options: RequestInit) => {
    bodies.push(String(options.body));
    if (bodies.length === 1) return Response.json({
      label: "Replay of recorded data", observation_count: 2, gaps_over_60s: 0,
      account: {cash: "2", fees: "0", realized_pnl: "0"}, events: [], evidence: variant,
    });
    if (bodies.length === 2) return Response.json(report());
    return Response.json(rerun({event: {...rerun().event, pack_revision: variant.effective_pack_sha256}}));
  }));
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"), {target: {files: [{size: 200, text: async () => text}]}});
  fireEvent.click(await screen.findByLabelText("Try a variant"));
  fireEvent.change(screen.getByLabelText("Variant maximum loss"), {target: {value: "2.00"}});
  fireEvent.click(screen.getByRole("button", {name: "Replay variant"}));
  fireEvent.click(await screen.findByRole("button", {name: "Why different?"}));
  expect(await screen.findByText("All recorded decisions agree")).toBeDefined();
  fireEvent.click(screen.getByRole("button", {name: "Rerun decision 1"}));
  expect(await screen.findByText(/Local rerun at check 1/)).toBeDefined();
  expect(bodies).toHaveLength(3);
  for (const body of bodies.slice(1)) {
    expect(body.startsWith('{"recording":' + text + ",")).toBe(true);
    expect(JSON.parse(body).strategy).toEqual({...saved, changes: {"risk.max_loss": "2.00"}});
  }
  expect(JSON.parse(bodies[2]).comparison).toEqual({scenario_sha256: evidence.scenario_sha256, rerun_index: 0});
});

it("names the first index of each category behind an early timing difference", async () => {
  respond(earlyTiming);
  panel();
  fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
  expect(await screen.findByText("First difference at check 1")).toBeDefined();
  expect(share("Timing")).toBe("4 of 4 · first at check 1");
  expect(share("Gate or decision")).toBe("3 of 4 · first at check 2");
  expect(share("Settlement")).toBe("2 of 4 · first at check 3");
  expect(share("Data")).toBe("0 of 4");
  expect(screen.getByText(/4 paper checks read .* 4 replay checks · 0 equal\./)).toBeDefined();
  // Timing differences can be milliseconds apart. Local time, with the exact stamp kept.
  for (const [ms, millis] of [[1796256000005, "005"], [1796256000000, "000"]] as const) {
    const shown = screen.getByText(localTime(ms, millis));
    expect(shown.tagName).toBe("TIME");
    expect(shown.getAttribute("datetime")).toBe(new Date(ms).toISOString());
    expect(shown.getAttribute("title")).toBe(new Date(ms).toISOString());
  }
  expect(screen.queryByText(/\d{4}-\d\d-\d\dT/)).toBeNull();
});

it("says first seen where an earlier unmatched check could hide an earlier difference", async () => {
  respond(report({
    paper_count: 3, replay_count: 3, total: 3, same: 0, counts: {...zero, timing: 1, gate: 1, unmatched: 1},
    first_difference: {index: 0, categories: ["timing"], ...bothSides},
    first_divergence: {...none, timing: 0, gate: 2}, first_unknown: 1,
  }));
  panel();
  await compare();
  expect(share("Timing")).toBe("At least 1 of 3 · first at check 1");
  expect(share("Gate or decision")).toBe("At least 1 of 3 · first seen at check 3");
  expect(share("Unmatched")).toBe("1 of 3 · first at check 2");
});

it("shows each category as unknown when the run has no paper checks", async () => {
  respond(report({
    paper_count: 0, replay_count: 3, total: 3, same: 0, counts: {...zero, unmatched: 3},
    first_difference: {index: 0, categories: ["unmatched"], paper: null, replay: waiting(1000)}, first_unknown: 0,
  }));
  panel();
  fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
  expect(await screen.findByText(/Paper evidence unavailable/)).toBeDefined();
  for (const label of ["Data", "Timing", "Gate or decision", "Fill", "Cost", "Settlement"]) expect(share(label)).toBe("Unknown");
  expect(share("Unmatched")).toBe("3 of 3 · first at check 1");
  expect(screen.queryByText(/0 of 3/)).toBeNull();
});

it("shows a settlement payout only for a settled check", async () => {
  respond(report({
    paper_count: 1, replay_count: 1, total: 1, same: 0, counts: {...zero, gate: 1, settlement: 1},
    first_difference: {index: 0, categories: ["gate", "settlement"],
      paper: check(4000, "holding", "observe_position", {payout: "0"}),
      replay: check(4000, "settled", "observe_position", {payout: "2"})},
    first_divergence: {...none, gate: 0, settlement: 0},
  }));
  panel();
  fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
  expect(await screen.findByText("Settlement payout 2")).toBeDefined();
  expect(screen.queryByText("Settlement payout 0")).toBeNull();
});

it("refuses inconsistent coverage, malformed decisions and incomplete reruns", async () => {
  const absent = report({paper_count: 0, counts: {...zero, unmatched: 2}, first_unknown: 0});
  const {first_divergence: _, ...older} = report();
  respond(
    absent,
    {...absent, same: 0, first_difference: {index: 0, categories: ["unmatched"], paper: null, replay: {status: 42}}},
    report({first_divergence: {...none, gate: 1}}),
    older,
    {...earlyTiming, first_divergence: {...timingEarliest, gate: 0}},
    {...earlyTiming, first_difference: {...timingFirst, replay: {...waiting(0), pack_revision: "9".repeat(64)}}},
    report(),
    {index: 0, scenario_sha256: evidence.scenario_sha256, event: {reason: "waiting"}, balance: {}},
    rerun({event: {...rerun().event, pack_revision: "9".repeat(64)}}),
    Response.json({detail: "csrf required"}, {status: 403}),
    new Response("Bad gateway", {status: 502}),
  );
  panel();
  for (const _ of [0, 1, 2, 3, 4, 5]) {
    fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
    expect(await screen.findByText("Comparison evidence unavailable.")).toBeDefined();
    expect(screen.queryByText("All recorded decisions agree")).toBeNull();
    expect(screen.queryByText(/First difference/)).toBeNull();
  }
  fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
  expect(await screen.findByText("All recorded decisions agree")).toBeDefined();
  for (const _ of [0, 1]) {
    fireEvent.click(screen.getByRole("button", {name: "Rerun decision 1"}));
    expect(await screen.findByText("Rerun evidence unavailable.")).toBeDefined();
    await waitFor(() => expect(screen.getByRole("button", {name: "Rerun decision 1"})).toHaveProperty("disabled", false));
  }
  fireEvent.click(screen.getByRole("button", {name: "Rerun decision 1"}));
  expect(await screen.findByText("Reconnect to the workstation and try again.")).toBeDefined();
  expect(screen.queryByText(/Local rerun/)).toBeNull();
  await waitFor(() => expect(screen.getByRole("button", {name: "Why different?"})).toHaveProperty("disabled", false));
  fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
  expect(await screen.findByText("Comparison unavailable.")).toBeDefined();
  expect(screen.queryByText("All recorded decisions agree")).toBeNull();
});

// Each response breaks one rule and is otherwise consistent, so each rule is pinned on its own.
it.each([
  ["fewer counted differences than differing checks", report({same: 0, counts: {...zero, timing: 1},
    first_difference: {index: 0, categories: ["timing"], ...bothSides}, first_divergence: {...none, timing: 0}})],
  ["fewer unmatched checks than the sides differ in length", report({paper_count: 1, same: 1,
    counts: {...zero, timing: 1}, first_difference: {index: 0, categories: ["timing"], ...bothSides},
    first_divergence: {...none, timing: 0}})],
  ["a first difference after more checks than are equal", report({paper_count: 3, replay_count: 3, total: 3, same: 0,
    counts: {...zero, timing: 3}, first_difference: {index: 1, categories: ["timing"], ...bothSides},
    first_divergence: {...none, timing: 1}})],
  ["a one-sided first difference that is not unmatched", report({same: 0, counts: {...zero, timing: 2},
    first_difference: {index: 0, categories: ["timing"], paper: null, replay: waiting(1796256000000)},
    first_divergence: {...none, timing: 0}})],
  ["a total other than the longer side", report({total: 1, same: 1})],
  ["a malformed paper side", {...earlyTiming, first_difference: {...timingFirst, paper: {...timingFirst.paper, provider: "binance"}}}],
  ["a paper side past the paper checks", report({paper_count: 1, same: 1, counts: {...zero, unmatched: 1},
    first_unknown: 1, first_difference: {index: 1, categories: ["unmatched"], ...bothSides}})],
  // More equal checks than the shorter side has, and no unmatched checks for the missing paper side.
  ["agreement without paper checks", report({paper_count: 0, same: 2})],
])("refuses a comparison with %s", async (_, body) => {
  respond(body);
  panel();
  fireEvent.click(screen.getByRole("button", {name: "Why different?"}));
  await refused("Comparison evidence unavailable.");
});

it.each([
  ["another check", rerun({index: 1})],
  ["another scenario", rerun({scenario_sha256: "9".repeat(64)})],
  ["a balance that is not a decimal", rerun({balance: {cash: "2", fees: "0", realized_pnl: "1e3"}})],
])("refuses a rerun of %s", async (_, body) => {
  respond(report(), body);
  panel();
  await compare();
  fireEvent.click(screen.getByRole("button", {name: "Rerun decision 1"}));
  expect(await screen.findByText("Rerun evidence unavailable.")).toBeDefined();
  expect(screen.queryByText(/Local rerun/)).toBeNull();
});

it("focuses a rerun and clears it and its error when the check changes", async () => {
  respond(report(), rerun({index: 1}), new Response("Bad gateway", {status: 502}));
  panel();
  await compare();
  const select = screen.getByLabelText("Replay check") as HTMLSelectElement;
  expect([...select.options].map(option => option.textContent)).toEqual(["1", "2"]);
  expect(select.value).toBe("1");
  fireEvent.change(select, {target: {value: "2"}});
  fireEvent.click(screen.getByRole("button", {name: "Rerun decision 2"}));
  const result = await screen.findByText(/^Local rerun at check 2 · waiting/);
  await waitFor(() => expect(document.activeElement).toBe(result));
  expect(result.closest("[role=status], [aria-live]")).toBeNull();
  expect(JSON.parse(String(vi.mocked(fetch).mock.calls[1][1]?.body)).comparison.rerun_index).toBe(1);
  fireEvent.change(select, {target: {value: "1"}});
  expect(screen.queryByText(/Local rerun/)).toBeNull();
  fireEvent.click(screen.getByRole("button", {name: "Rerun decision 1"}));
  expect(await screen.findByText("Comparison unavailable.")).toBeDefined();
  await waitFor(() => expect(select.disabled).toBe(false));
  fireEvent.change(select, {target: {value: "2"}});
  expect(screen.queryByText("Comparison unavailable.")).toBeNull();
});

it("asks for a check within the replay when none is chosen", async () => {
  respond(report());
  panel();
  await compare();
  fireEvent.change(screen.getByLabelText("Replay check"), {target: {value: ""}});
  expect(screen.getByText("Choose a check from 1 to 2.")).toBeDefined();
  expect(screen.getByRole("button", {name: "Rerun decision"})).toHaveProperty("disabled", true);
  fireEvent.click(screen.getByRole("button", {name: "Rerun decision"}));
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("opens the picker on the last replay check when the paper run is longer", async () => {
  respond(report({
    paper_count: 3, total: 3, same: 2, counts: {...zero, unmatched: 1}, first_unknown: 2,
    first_difference: {index: 2, categories: ["unmatched"], paper: waiting(3000), replay: null},
  }));
  panel();
  expect((await compare()).textContent).toBe("First difference at check 3");
  expect(screen.getByText(/Replay evidence unavailable at this check/)).toBeDefined();
  expect((screen.getByLabelText("Replay check") as HTMLSelectElement).value).toBe("2");
  expect(screen.getByRole("button", {name: "Rerun decision 2"})).toHaveProperty("disabled", false);
});

it.each([
  ["USD for Kalshi", "kalshi", "KX", "USD", "KX", " USD", " USD"],
  ["pUSD for Polymarket", "polymarket", "12", "pUSD", "12", " pUSD", " pUSD"],
  ["no unit when the recording names one its venue does not use", "kalshi", "KX", "pUSD", "KX", "", ""],
  ["no unit when the recording names none", "kalshi", "KX", undefined, "KX", "", ""],
  ["no unit on a paper side from another market", "kalshi", "KX", "USD", "OTHER", "", " USD"],
])("names the estimated fee with %s", async (_, provider, market_id, currency, paperMarket, paperUnit, replayUnit) => {
  const filled = (market: string, fee: string) => ({...check(4000, "filled", "entry_filled",
    {intent: "buy_yes", quantity: "2", price: "0.5", filled: "2", fee, cash_change: "-1.02"}), provider, market_id: market});
  const observation = (at: number) => ({captured_at_ms: at, ...(currency && {market: {payoff: {currency}}})});
  const recording = JSON.stringify({format: "krellbot.prediction-recording.v1", provider, market_id, source: "Fixture",
    observations: [observation(1000), observation(2000)]});
  const unmatched = paperMarket === market_id ? 0 : 1;
  respond(report({paper_count: 1, replay_count: 1, total: 1, same: 0, counts: {...zero, cost: 1, unmatched},
    first_difference: {index: 0, categories: unmatched ? ["cost", "unmatched"] : ["cost"],
      paper: filled(paperMarket, "0.02"), replay: filled(market_id, "0.03")},
    first_divergence: {...none, cost: 0}, first_unknown: unmatched ? 0 : null,
  }), rerun({balance: {cash: "0.97", fees: "0.03", realized_pnl: "0"}}));
  render(<EventDifference evidence={evidence} strategy={saved} recording={recording} />);
  await compare();
  expect(screen.getByText("Estimated fee 0.02" + paperUnit)).toBeDefined();
  expect(screen.getByText("Estimated fee 0.03" + replayUnit)).toBeDefined();
  expect(screen.getAllByText("Filled 2 · cash change -1.02")).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", {name: "Rerun decision 1"}));
  expect((await screen.findByText(/Local rerun/)).textContent).toContain(" · estimated fees 0.03" + replayUnit + " · ");
});

it("drops a comparison still running when the recording is cleared", async () => {
  const recording = {format: "krellbot.prediction-recording.v1", ...pack.market, source: "Fixture",
    observations: [{captured_at_ms: 1000}, {captured_at_ms: 2000}]};
  let finish = (_: Response) => {};
  let signal: AbortSignal | undefined;
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit) => {
    if (path.endsWith("/session/bootstrap")) return Response.json({csrf_token: "fixture-csrf"});
    if (!JSON.parse(String(options.body)).comparison) return Response.json({
      label: "Replay of recorded data", observation_count: 2, gaps_over_60s: 0,
      account: {cash: "2", fees: "0", realized_pnl: "0"}, events: [], evidence,
    });
    signal = options.signal ?? undefined;
    return new Promise<Response>(resolve => { finish = resolve; });
  }));
  await redeemBootstrap("test");
  render(<PredictionReplay {...pack.market} saved={saved} />);
  fireEvent.change(screen.getByLabelText("Import recording"), {target:{files:[{size:200, text:async () => JSON.stringify(recording)}]}});
  fireEvent.click(await screen.findByRole("button", {name: "Replay recording"}));
  fireEvent.click(await screen.findByRole("button", {name: "Why different?"}));
  expect(await screen.findByText("Checking recorded decisions locally…")).toBeDefined();
  fireEvent.click(screen.getByRole("button", {name: "Clear recording"}));
  expect(signal?.aborted).toBe(true);
  finish(Response.json(report()));
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(screen.queryByText("All recorded decisions agree")).toBeNull();
  expect(screen.queryByRole("button", {name: "Why different?"})).toBeNull();
});
