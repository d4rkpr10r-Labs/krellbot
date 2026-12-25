/**
 * Rerun the other rule: both versioned stop rules at the compared bar, simulated on
 * request from the comparison's own verified replay. Every answer is an in-memory fake.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ReplayComparePanel } from "./ReplayComparePanel";
import { RerunDecision } from "./RerunDecision";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
  window.dispatchEvent(new PopStateEvent("popstate"));
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const ts = (index: number) => T0 + index * HOUR;
const market = { venue: "coinbase", pair: "ETH-USD", pack: "sample" };
const replay = {
  pack_sha256: "a".repeat(64), data_manifest_sha256: "b".repeat(64), engine_version: "0.9.7",
  history_bars: 0, trade_from_ms: ts(0), to_ms: ts(23), fee_bps: 120, slippage_bps: 5, starting_cash: "1000",
};
const bars = Array.from({ length: 24 }, (_, index) => ({ bar_ts: ts(index) }));
const OPEN = "Rerun the other rule";

type Changes = { static_v1?: object; ratcheted_v1?: object };

/** One rule's answer as `GET /api/v1/paper/stop-variant?…&selected_ms=` gives it, at the ETH divergence. */
function variant(url: string, changes: Changes = {}, numbering = { selected: 10, first: { static_v1: 11, ratcheted_v1: 10 } }) {
  const query = new URL(url, "http://localhost").searchParams;
  const model = query.get("stop_model") as "static_v1" | "ratcheted_v1";
  const ratchet = model === "ratcheted_v1";
  const stopBar = ratchet ? 10 : 11;
  return Response.json({
    schema_version: "1", status: "simulated", ...replay, venue: market.venue, pair: market.pair, pack_id: market.pack,
    stop_model: { id: model, assumptions: ratchet ? "Raise on continuing entries." : "Keep the entry stop." },
    fill_model: { id: "next_open", version: 1, resolution: "bar", timeframe: "1h", size: "unknown", assumptions: "Next open." },
    selected: {
      bar_ts: Number(query.get("selected_ms")), index: numbering.selected, signal: "exit",
      queued: ratchet ? null : "exit", position_before: "long", position_after: ratchet ? "flat" : "long",
      stop_before: ratchet ? "3403.11301269531268" : "2963.885000000000210",
      stop_after: ratchet ? null : "2963.885000000000210",
      fills: ratchet ? [{ kind: "stop", trigger: "3403.11301269531268", price: "3059.9892400", qty: "0.10685892" }] : [],
      unfunded: false,
    },
    first_stop: {
      index: numbering.first[model], bar_ts: ts(stopBar),
      trigger: ratchet ? "3403.11301269531268" : "2963.885000000000210", price: ratchet ? "3059.9892400" : "2652.4031350",
    },
    scenario_sha256: (ratchet ? "d" : "c").repeat(64), ordered_decision_sha256: "e".repeat(64), cash_sha256: "f".repeat(64),
    bar_count: 24, stop_count: 1, raise_count: ratchet ? 5 : 0, final_equity: "990", pnl: "-10",
    ...changes[model],
  });
}

function show(props: Partial<Parameters<typeof RerunDecision>[0]> = {}) {
  const announce = vi.fn();
  const view = render(<RerunDecision market={market} replay={replay} bars={bars} start={0} index={10} stamp={ts(10)}
    announce={announce} {...props} />);
  return { announce, view };
}

it("simulates both stop rules only when asked, at the compared bar, and labels them simulated", async () => {
  const read = vi.fn(async (url: string) => variant(url));
  vi.stubGlobal("fetch", read);
  const { announce } = show();
  expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  const rules = await screen.findByRole("region", { name: "Both stop rules on bar 10, simulated" });
  // One read per rule, at the bar's own time: never more than the stop replay itself costs.
  expect(read).toHaveBeenCalledTimes(2);
  const asked = read.mock.calls.map(([url]) => new URL(url, "http://localhost").searchParams);
  expect(asked.map(query => query.get("stop_model"))).toEqual(["static_v1", "ratcheted_v1"]);
  expect(asked.every(query => query.get("selected_ms") === String(ts(10)))).toBe(true);
  const [kept, raised] = within(rules).getAllByRole("heading", { level: 6 }).map(node => node.closest("section")!);
  expect(kept.textContent).toContain("Static v1 · keep the entry stop");
  expect(kept.textContent).toContain("No fill on this bar.");
  expect(kept.textContent).toContain("Queued exit for the next open");
  expect(kept.textContent).toContain("First stop on bar 11 · " + plainTime(ts(11)).text + " · Trigger 2963.885000000000210");
  expect(raised.textContent).toContain("Ratcheted v1 · raise on continuing entries");
  expect(raised.textContent).toContain("Fill · stop 0.10685892 at 3059.9892400 · trigger 3403.11301269531268");
  expect(raised.textContent).toContain("Position long at the open, flat at the close");
  expect(raised.textContent).toContain("First stop on bar 10 · " + plainTime(ts(10)).text);
  expect(rules.textContent).toContain("Candle opened " + plainTime(ts(10)).text);
  expect(rules.textContent).toContain("Simulated on this machine");
  expect(rules.textContent).toContain("The paper run and its evidence are unchanged.");
  // The new region is silent when it appears, so the panel's live region says it.
  expect(announce).toHaveBeenLastCalledWith("Both stop rules simulated on bar 10.");
  expect(screen.getByRole("button", { name: "Close stop comparison" }).getAttribute("aria-expanded")).toBe("true");
});

it("numbers bars as the comparison does, never by the replay's own count", async () => {
  // A paper-only bar before this one: the replay counts one candle fewer than the comparison.
  vi.stubGlobal("fetch", async (url: string) =>
    variant(url, {}, { selected: 9, first: { static_v1: 10, ratcheted_v1: 9 } }));
  show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  const rules = await screen.findByRole("region", { name: "Both stop rules on bar 10, simulated" });
  expect(rules.textContent).toContain("First stop on bar 11");
  expect(rules.textContent).not.toMatch(/bar 9\b|index/);
  cleanup();
  // A first stop on a bar this page does not list is named by its time alone.
  vi.stubGlobal("fetch", async (url: string) => variant(url));
  show({ bars: bars.slice(0, 11) });
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  const later = await screen.findByRole("region", { name: "Both stop rules on bar 10, simulated" });
  expect(later.textContent).toContain("First stop · " + plainTime(ts(11)).text + " · Trigger 2963.885000000000210");
  expect(later.textContent).not.toContain("bar 11");
});

it.each([
  { static_v1: { pack_sha256: "1".repeat(64) } },
  { ratcheted_v1: { data_manifest_sha256: "2".repeat(64) } },
  { ratcheted_v1: { engine_version: "0.9.8" } },
  { static_v1: { history_bars: 720 } },
  { ratcheted_v1: { trade_from_ms: ts(1) } },
  // A tick arrived after the comparison was read.
  { ratcheted_v1: { to_ms: ts(24) } },
  { static_v1: { starting_cash: "2000" } },
  { ratcheted_v1: { fee_bps: 60 } },
  { static_v1: { slippage_bps: 0 } },
])("refuses a pair that no longer starts from the comparison's replay %o", async changes => {
  vi.stubGlobal("fetch", async (url: string) => variant(url, changes));
  show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect((await screen.findByRole("alert")).textContent).toBe("The evidence changed. Close and reopen the comparison.");
  expect(screen.queryByRole("region")).toBeNull();
});

/** Both rules answer with `cash` as their starting cash. */
const cashOf = (cash: unknown) => ({ static_v1: { starting_cash: cash }, ratcheted_v1: { starting_cash: cash } });

// The comparison writes cash in fixed point, a stop replay as Python's Decimal does: 1E+3 for a budget armed as 1E+3.
it.each(["1E+3", "1.000E+3", "1000.00", "10000e-1"])("holds a stop replay's cash %s to the comparison's 1000 exactly", async cash => {
  vi.stubGlobal("fetch", async (url: string) => variant(url, cashOf(cash)));
  show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect(await screen.findByRole("region", { name: "Both stop rules on bar 10, simulated" })).toBeDefined();
});

it.each([
  // More than 1000 by 10^-17, which a float rounds away.
  ["1000.00000000000000001", "The evidence changed. Close and reopen the comparison."],
  ["1E+4", "The evidence changed. Close and reopen the comparison."],
  ["1,000", "Cannot verify the stop rules. Refresh the run and try again."],
  ["Infinity", "Cannot verify the stop rules. Refresh the run and try again."],
  ["1e3.5", "Cannot verify the stop rules. Refresh the run and try again."],
  [" 1000", "Cannot verify the stop rules. Refresh the run and try again."],
  [1000, "Cannot verify the stop rules. Refresh the run and try again."],
])("refuses a stop replay's cash %o", async (cash, refusal) => {
  vi.stubGlobal("fetch", async (url: string) => variant(url, cashOf(cash)));
  show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect((await screen.findByRole("alert")).textContent).toBe(refusal);
  expect(screen.queryByRole("region")).toBeNull();
});

it("never takes text that is not a decimal for cash, even when both sides say the same", async () => {
  vi.stubGlobal("fetch", async (url: string) => variant(url, cashOf("NaN")));
  show({ replay: { ...replay, starting_cash: "NaN" } });
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect((await screen.findByRole("alert")).textContent).toBe("Cannot verify the stop rules. Refresh the run and try again.");
});

it.each([
  { static_v1: { schema_version: "2" } },
  { ratcheted_v1: { pack_id: "another" } },
  { ratcheted_v1: { stop_model: { id: "static_v1", assumptions: "Keep." } } },
  { static_v1: { fill_model: { id: "bar_close", version: 1, size: "unknown" } } },
  { ratcheted_v1: { cash_sha256: "not a hash" } },
  { static_v1: { selected: undefined } },
  { static_v1: { selected: { bar_ts: ts(9), index: 9, signal: "exit", queued: null, position_before: "long",
    position_after: "long", stop_before: null, stop_after: null, fills: [], unfunded: false } } },
  { ratcheted_v1: { first_stop: { index: 10 } } },
])("never shows a rule it cannot verify %o", async changes => {
  vi.stubGlobal("fetch", async (url: string) => variant(url, changes));
  show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect((await screen.findByRole("alert")).textContent).toBe("Cannot verify the stop rules. Refresh the run and try again.");
  expect(screen.queryByRole("region")).toBeNull();
});

it("says why a rule is unavailable and never substitutes another bar", async () => {
  vi.stubGlobal("fetch", async (url: string) => url.includes("ratcheted_v1")
    ? Response.json({
      schema_version: "1", status: "unavailable",
      unavailable: { code: "selected_bar_unavailable", message: "The compared interval has no replay candle at the selected time." },
    })
    : variant(url));
  const { announce } = show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  const text = "Unavailable · The compared interval has no replay candle at the selected time.";
  expect(await screen.findByText(text)).toBeDefined();
  expect(announce).toHaveBeenLastCalledWith(text);
  expect(screen.queryByRole("region")).toBeNull();
});

it("keeps the read's own reason when offline or signed out, and reads again when reopened", async () => {
  let answer: (url: string) => Promise<Response> = async () => { throw new TypeError("Failed to fetch"); };
  const read = vi.fn((url: string) => answer(url));
  vi.stubGlobal("fetch", read);
  show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect((await screen.findByRole("alert")).textContent).toBe("Stop rules unavailable. Failed to fetch");
  fireEvent.click(screen.getByRole("button", { name: "Close stop comparison" }));
  answer = async () => new Response(null, { status: 403 });
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect((await screen.findByRole("alert")).textContent)
    .toBe("Stop rules unavailable. Reconnect to the workstation and try again.");
  fireEvent.click(screen.getByRole("button", { name: "Close stop comparison" }));
  answer = async (url: string) => variant(url);
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect(await screen.findByRole("region", { name: "Both stop rules on bar 10, simulated" })).toBeDefined();
  expect(read).toHaveBeenCalledTimes(6);
});

it("shows it is busy, and an answer that arrives after closing never appears", async () => {
  const pending: Array<() => void> = [];
  vi.stubGlobal("fetch", (url: string) => new Promise<Response>(resolve => pending.push(() => resolve(variant(url)))));
  show();
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  expect(screen.getByRole("status").textContent).toBe("Simulating both stop rules…");
  fireEvent.click(screen.getByRole("button", { name: "Close stop comparison" }));
  expect(screen.queryByRole("status")).toBeNull();
  await act(async () => { pending.splice(0).forEach(resolve => resolve()); });
  expect(screen.queryByRole("region")).toBeNull();
  expect(screen.getByRole("button", { name: OPEN }).getAttribute("aria-expanded")).toBe("false");
});

/** A paged comparison: 24 bars on one page, the first difference at bar 10. */
function compared() {
  return Response.json({
    schema_version: "1", mode: "paper", venue: market.venue, pair: market.pair, pack_id: market.pack,
    status: "compared", label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine.",
    window: { from_bar_ms: ts(0), to_bar_ms: ts(23), paper_ticks: 24 }, replay, research_run: null,
    counts: { match: 23, decision_differs: 1 }, bar_count: 24, model_differences: [],
    bars: bars.map(({ bar_ts }, index) => ({
      bar_ts, class: index === 10 ? "decision_differs" : "match", side: null, reason_code: "r", reason: "Reason " + index,
      gate: null, markers: [],
      paper: { signal: "exit", position: "long", action: "none", stops: [], fill: index === 10
        ? { kind: "stop", qty: "0.10696", price: "3059.98", bar_ts } : null,
      modeled_px: null, reconcile_blocked: false, journal_ms: bar_ts + HOUR },
      replay: { signal: "exit", position: "long", action: "none", held_by: null, stop: null, fill: null },
      fill_comparisons: [], attribution: { decision: index === 10 ? "different" : "same" },
      input: { open: "1", high: "2", low: "0.5", close: "1.5", volume: "3" },
    })),
    comparison: {
      version: "1",
      first_divergence: { index: 10, bar_ts: ts(10), class: "decision_differs", reason_code: "r" }, first_unknown: null,
      rules: { timeframe: "1h", entry: null, exit: null, risk: { stop: null }, indicators: {} },
      attribution: { coverage: { status: "observed", unobserved_rows: 0, missing_both: 0, first_missing_both_ms: null } },
      page: { start: 0, limit: 25, previous: null, next: null },
    },
  });
}

it("leaves the paper evidence as recorded, and a new bar closes the pair before its late answers land", async () => {
  const pending: Array<() => void> = [];
  const stops: string[] = [];
  vi.stubGlobal("fetch", (url: string) => {
    if (url.startsWith("/api/v1/paper/replay-compare")) return Promise.resolve(compared());
    stops.push(url);
    return new Promise<Response>(resolve => pending.push(() => resolve(variant(url))));
  });
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  const panel = await screen.findByRole("region", { name: "Paper and replay" });
  await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" });
  const evidence = () => ["Journal", "Rule", "Trigger", "Fill"]
    .map(part => panel.querySelector(`section[id$="-${part}"]`)!.textContent);
  const recorded = evidence();
  fireEvent.click(within(panel).getByRole("button", { name: OPEN }));
  await act(async () => { pending.splice(0).forEach(resolve => resolve()); });
  const rules = await within(panel).findByRole("region", { name: "Both stop rules on bar 10, simulated" });
  expect(rules.textContent).toContain("3059.9892400");
  expect(evidence()).toEqual(recorded);
  expect(recorded[3]).toContain("Paper · stop 0.10696 at 3059.98");
  // The panel's live region says the pair once it is shown.
  await waitFor(() => expect(screen.getAllByRole("status").map(node => node.textContent))
    .toEqual(["Both stop rules simulated on bar 10."]));

  // Reopen, then pick bar 9 while both rules are still being simulated for bar 10.
  fireEvent.click(within(panel).getByRole("button", { name: "Close stop comparison" }));
  fireEvent.click(within(panel).getByRole("button", { name: OPEN }));
  fireEvent.change(within(panel).getByLabelText("Inspect bar"), { target: { value: "9" } });
  expect(within(panel).getByRole("heading", { name: "Bar 9 · Same decision" })).toBeDefined();
  await act(async () => { pending.splice(0).forEach(resolve => resolve()); });
  expect(within(panel).queryByRole("region", { name: /Both stop rules/ })).toBeNull();
  expect(within(panel).getByRole("button", { name: OPEN }).getAttribute("aria-expanded")).toBe("false");
  expect(stops).toHaveLength(4);
});

it("has announced the outcome by the time it appears", async () => {
  vi.stubGlobal("fetch", async (url: string) => variant(url));
  const { announce } = show();
  let heard: unknown[] | undefined;
  const seen = new MutationObserver(() => {
    if (!heard && screen.queryByRole("region")) heard = announce.mock.lastCall;
  });
  seen.observe(document.body, { childList: true, subtree: true });
  fireEvent.click(screen.getByRole("button", { name: OPEN }));
  await screen.findByRole("region");
  seen.disconnect();
  expect(heard).toEqual(["Both stop rules simulated on bar 10."]);
});
