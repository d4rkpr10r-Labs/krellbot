import { describe, expect, it } from "vitest";
import { checkedBasket, checkedForwardBasket, sha256 } from "./BasketResults";
import { checkedForwardGrid } from "./GridReplay";
import { checkedForwardMargin, checkedMargin } from "./MarginResults";
import basketReplays from "./basketReplayExamples.json";
import forwardExamples from "./forwardPaperExamples.json";
import marginReplays from "./marginReplayExamples.json";

// The route's own answers: every forward paper account answer the panel's tests use
// (tests/test_forward_paper_screen_examples_match_the_route.py) and the one-shot replays' (tests/test_basket_api.py,
// tests/test_margin_api.py). A replay and an account share one check, so both sides are pinned here.
type Row = Record<string, any>;
type Account = { plan: Row; answers: Record<string, Row> };
type Replay = { plan: Row; recording: Row; body: { revision_id: string; result: Row } };
const accounts = forwardExamples as unknown as Record<"grid" | "depth" | "basket" | "margin", Account>;
const replays = { basket: basketReplays, margin: marginReplays } as unknown as Record<"basket" | "margin", Record<string, Replay>>;
const LEDGER = ["starting_cash", "quote", "product", "side", "leverage", "cash", "equity", "collateral", "signed_quantity",
  "entry_price", "stop", "liquidation_price", "net_carry", "liquidations", "uncovered"];

/** A result with one change, its ledger and decision digests sealed again, so only the change can refuse it. */
async function sealed(kind: "grid" | "basket" | "margin", result: Row, change: (r: Row) => void = () => {}) {
  const r = structuredClone(result);
  change(r);
  r.sha256.cash = await sha256(kind === "grid" ? { cash: r.cash, levels: r.levels }
    : kind === "basket" ? { starting_cash: r.starting_cash, quote: r.quote, cash: r.cash, equity: r.equity, weights: r.weights }
    : Object.fromEntries(LEDGER.map(key => [key, r[key]])));
  r.sha256.decisions = await sha256(kind === "margin" ? { signals: r.decisions, fills: r.fills, carry: r.carry }
    : { signals: r.decisions, fills: r.fills });
  return r;
}

/** Every answer of one or more accounts, named by account and state, with the plan it was saved with. */
const every = (...names: Array<keyof typeof accounts>) => names.flatMap(name =>
  Object.entries(accounts[name].answers).map(([state, answer]) => [name + " " + state, answer, accounts[name].plan] as const));

describe("a forward grid account's answer", () => {
  const { plan, answers } = accounts.grid;
  const revision = answers.closed.revision_id;
  const check = (result: Row, saved: Row | undefined) => checkedForwardGrid(result, revision, saved);

  it.each(every("grid", "depth"))("is shown as the route sent it: %s", async (_, answer, saved) => {
    expect(await checkedForwardGrid(answer.result, answer.revision_id, saved)).toEqual(answer.result);
    // Sealed again unchanged, it still checks, so each refusal below comes from its one change.
    expect(await checkedForwardGrid(await sealed("grid", answer.result), answer.revision_id, saved)).not.toBeNull();
  });

  it.each<[string, (r: Row) => void]>([
    ["another revision's pack digest", r => { r.sha256.pack = "f".repeat(64); }],
    ["a one-shot replay's mode", r => { r.mode = "paper_replay"; }],
    ["another result version", r => { r.version = 2; }],
    ["negative cash", r => { r.cash = "-1"; }],
    ["the other grid model than the saved plan's", r => { r.model.id = "depth_constrained"; }],
    ["another model version", r => { r.model.version = 2; }],
    ["another resolution", r => { r.model.resolution = "order_book"; }],
    ["another timeframe than the saved plan's", r => { r.model.timeframe = "4h"; }],
    ["a known size", r => { r.model.size = "full"; }],
    ["other assumptions", r => { r.model.assumptions += " Or so."; }],
    ["a fill reason the engine never writes", r => { r.fills[0].reason = "teapot"; }],
    ["a fill on a level the grid lacks", r => { r.fills[0].level = r.levels.length + 1; }],
    ["a fill on level zero", r => { r.fills[0].level = 0; }],
    ["a level waiting on a limit", r => { r.levels[0].pending_exit = "limit"; }],
    ["levels out of order", r => { r.levels.reverse(); }],
    ["a decision with a field the engine never writes", r => { r.decisions[0].note = "extra"; }],
    ["decisions out of order", r => { r.decisions[0].bar = 2; }],
    ["a signal the pack never gives", r => { r.decisions[0].signal = "teapot"; }],
    ["a decision's first fill past the fills", r => { r.decisions.at(-1).first_fill = r.fills.length + 1; }],
    ["no decisions", r => { r.decisions = []; }],
  ])("is refused with %s", async (_, change) => {
    expect(await check(await sealed("grid", answers.closed.result, change), plan)).toBeNull();
  });

  // On an account that holds a level with its stop and rests a sale and a buy, sealed again after each change.
  it.each<[string, (r: Row) => void]>([
    ["a field the engine never writes", r => { r.note = "extra"; }],
    ["a model field the engine never writes", r => { r.model.note = "extra"; }],
    ["a recording digest that is not lowercase hex", r => { r.sha256.recording = "E".repeat(64); }],
    ["a negative buy price", r => { r.levels[0].buy = "-10"; }],
    ["a sale price that is not a decimal", r => { r.levels[0].sell = "12."; }],
    ["a negative holding", r => { r.levels[0].held = "-4"; }],
    ["a realized result with a plus sign", r => { r.levels[0].realized = "+0"; }],
    ["an unrealized result that is not a number", r => { r.levels[0].unrealized = "4.0.0"; }],
    ["a negative stop", r => { r.levels[0].stop = "-7.0"; }],
    ["a stop that is a number, not text", r => { r.levels[0].stop = 7; }],
    ["a resting order with a field the engine never writes", r => { r.levels[0].resting.note = "extra"; }],
    ["a resting order on another side", r => { r.levels[0].resting.side = "short"; }],
    ["a resting order at a negative price", r => { r.levels[0].resting.price = "-12"; }],
    ["a resting order of no readable size", r => { r.levels[0].resting.qty = "x"; }],
    ["a fill on another side", r => { r.fills[0].side = "short"; }],
    ["a fill at a negative price", r => { r.fills[0].price = "-10"; }],
    ["a fill of no readable size", r => { r.fills[0].qty = "4.0.0"; }],
    ["a negative fee", r => { r.fills[0].fee = "-0.1"; }],
    ["a fill leaving cash with a plus sign", r => { r.fills[0].cash = "+360"; }],
    // A fraction can't be sealed at all, but a number given as text can.
    ["a fill on a bar given as text", r => { r.fills[0].bar = String(r.fills[0].bar); }],
    ["a fill on a level given as text", r => { r.fills[0].level = String(r.fills[0].level); }],
    ["a decision's first fill before the first", r => { r.decisions[0].first_fill = -1; }],
  ])("is refused with %s", async (_, change) => {
    const bought = answers.bought.result;
    expect(bought.levels[0].resting && bought.levels[0].stop && bought.fills.length).toBeTruthy();
    expect(await check(await sealed("grid", bought, change), plan)).toBeNull();
  });

  it.each<[string, Row | undefined]>([
    ["names no grid model", { ...plan, execution: { ...plan.execution, grid: { ...plan.execution.grid, model: undefined } } }],
    ["names another timeframe", { ...plan, timeframe: "4h" }],
    ["is missing", undefined],
  ])("is refused when the saved plan %s", async (_, saved) => {
    expect(await check(answers.closed.result, saved)).toBeNull();
  });
});

describe("a forward basket or margin account's answer", () => {
  it.each(every("basket", "margin"))("is shown as the route sent it: %s", async (name, answer, plan) => {
    const check = name.startsWith("basket") ? checkedForwardBasket : checkedForwardMargin;
    expect(await check(answer.result, answer.revision_id, plan)).toEqual(answer.result);
  });

  it.each(["basket", "margin"] as const)("is refused with a one-shot replay's mode: %s", async (kind) => {
    const { plan, answers } = accounts[kind];
    const check = kind === "basket" ? checkedForwardBasket : checkedForwardMargin;
    const result = await sealed(kind, answers.closed.result, r => { r.mode = "paper_replay"; });
    expect(await check(result, answers.closed.revision_id, plan)).toBeNull();
  });
});

describe("a one-shot basket or margin replay's answer", () => {
  const cases = (["basket", "margin"] as const).flatMap(kind => Object.entries(replays[kind]).map(([name, example]) =>
    [kind, name, example] as const));
  const check = (kind: "basket" | "margin", example: Replay, result: Row) =>
    (kind === "basket" ? checkedBasket : checkedMargin)(
      { ...example.body, result }, example.body.revision_id, JSON.stringify(example.recording), example.plan);

  it.each(cases)("is shown as the route sent it: %s %s", async (kind, _, example) => {
    expect(await check(kind, example, example.body.result)).toEqual(example.body.result);
    expect(await check(kind, example, await sealed(kind, example.body.result))).not.toBeNull();
  });

  it.each<[string, (r: Row) => void]>([
    ["an account's mode", r => { r.mode = "forward_paper"; }],
    ["a sale as a manual exit", r => { r.fills.at(-1).reason = "manual_exit"; }],
    ["a bar that reads as a close", r => { r.decisions.at(-1).reason = "close"; }],
  ])("is refused with %s, which only an account answers", async (_, change) => {
    for (const [kind, , example] of cases)
      expect(await check(kind, example, await sealed(kind, example.body.result, change)), kind).toBeNull();
  });
});
