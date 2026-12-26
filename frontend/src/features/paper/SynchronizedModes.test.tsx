import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ReplayComparePanel } from "./ReplayComparePanel";
import { SynchronizedModes, type BacktestLane, type BacktestSetting } from "./SynchronizedModes";

const market = { venue: "coinbase", pair: "ETH-USD", pack: "sample" };
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
  window.dispatchEvent(new PopStateEvent("popstate"));
});

const HOUR = 3_600_000;
const T0 = 1_772_406_000_000;
const PACK = "a".repeat(64);
const DATA = "b".repeat(64);
const ts = (index: number) => T0 + index * HOUR;
const BUY = { side: "buy", price: "3051.5650200", qty: "1.06858924", is_stop: false };
const STOP = { side: "sell", price: "2652.4031350", qty: "1.06858924", is_stop: true };

const setting = (name: string, backtest: string | number | null, replay: string | number | null) =>
  ({ name, backtest, replay, same: backtest === null || replay === null ? null : backtest === replay });
const SHOWN: BacktestLane = {
  status: "shown", reason: null, fills_complete: true, last_bar_ms: ts(23),
  settings: [
    setting("pack", PACK, PACK), setting("data", DATA, DATA), setting("engine_version", "0.9.7", "0.9.7"),
    setting("first_evaluated_ms", ts(0), ts(0)), setting("first_traded_ms", ts(0), ts(0)),
    setting("starting_cash", "10000", "1000"), setting("fee_bps", 120, 120), setting("slippage_bps", 5, 5),
    setting("slippage_mult", 1, 1),
  ],
};
const SAME = SHOWN.settings.map(item => item.name === "starting_cash" ? setting(item.name, "1000", "1000") : item);

/** The stored backtest on each bar, as a paged answer lists it: the ETH day's entry, stop and gaps. */
function backtest(index: number) {
  if (index === 5) return { signal: "entry", fills: [BUY] };
  if (index === 11) return { signal: "exit", fills: [STOP] };
  if (index === 12) return null;
  if (index === 13) return { signal: "exit", fills: null };
  return { signal: index === 10 ? "exit" : "flat", fills: [] };
}

function row(index: number, lane: BacktestLane | null) {
  const differs = index === 10;
  // A run that ends before a listed bar has none there.
  const ended = typeof lane?.last_bar_ms === "number" && ts(index) > lane.last_bar_ms;
  return {
    bar_ts: ts(index), class: differs ? "decision_differs" : "match", side: null,
    reason_code: differs ? "positions_differ" : "match", reason: "Reason " + index, gate: null,
    paper: index === 14 ? null : {
      signal: differs ? "exit" : "flat", position: index === 16 ? null : "flat", action: "none", stops: [], fill: null,
      modeled_px: null,
      reconcile_blocked: false, journal_ms: ts(index) + HOUR,
    },
    replay: index === 15 ? null : {
      signal: differs ? "exit" : "flat", position: differs ? "long" : "flat", action: "none", held_by: null,
      stop: null, fill: null,
    },
    fill_comparisons: [],
    attribution: { data: "paired", decision: differs ? "different" : "same" },
    input: { open: "1", high: "2", low: "0.5", close: "1.5", volume: "3" },
    markers: index === 5 ? [{
      source: "replay", kind: "fill", action: "entry", rule: "entry", input_index: 4,
      price: "3051.5650200", qty: "0.10685892",
    }] : [],
    backtest: ended ? null : backtest(index),
  };
}

function compared(url: string, lane: BacktestLane | null, total = 24) {
  const query = new URL(url, "http://localhost").searchParams;
  const limit = Number(query.get("limit"));
  const start = query.get("start") === "first"
    ? Math.min(Math.max(0, total - limit), Math.max(0, 10 - Math.floor(limit / 2)))
    : Math.min(total, Number(query.get("start")));
  return Response.json({
    schema_version: "1", mode: "paper", venue: "coinbase", pair: "ETH-USD", pack_id: "sample", status: "compared",
    label: "Paper evidence beside a backtest replay of the same bars, both simulated on this machine: "
      + "not live results and not market performance.",
    window: { from_bar_ms: ts(0), to_bar_ms: ts(total - 1), paper_ticks: total },
    replay: { pack_sha256: PACK, data_manifest_sha256: DATA },
    research_run: { run_id: "c".repeat(64), same_dataset: true },
    counts: { match: total - 1 },
    bar_count: total,
    model_differences: [],
    bars: Array.from({ length: total }, (_, index) => row(index, lane)).slice(start, start + limit),
    comparison: {
      version: "1",
      first_divergence: { index: 10, bar_ts: ts(10), class: "decision_differs", reason_code: "positions_differ" },
      first_unknown: null,
      rules: { timeframe: "1h", entry: null, exit: null, risk: { stop: null }, indicators: {} },
      attribution: { coverage: { status: "observed", unobserved_rows: 0, missing_both: 0, first_missing_both_ms: null } },
      page: {
        start, limit,
        previous: start ? Math.max(0, start - limit) : null,
        next: start + limit < total ? start + limit : null,
      },
      ...(lane ? { backtest: lane } : {}),
    },
  });
}

async function open(lane: BacktestLane | null = SHOWN, total = 24) {
  vi.stubGlobal("fetch", async (url: string) => compared(url, lane, total));
  render(<ReplayComparePanel {...market} />);
  fireEvent.click(screen.getByRole("button", { name: "Why different?" }));
  await screen.findByRole("heading", { name: "Bar 10 · Decisions differ" });
  // The panel speaks the opened bar once; a selection after that clears it.
  await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Bar 10 · Decisions differ"));
  return screen.getByRole("region", { name: "Three modes on one time axis" });
}

const slider = () => screen.getByRole("slider", { name: "Shared bar" }) as HTMLInputElement;
const picker = () => screen.getByLabelText("Inspect bar") as HTMLSelectElement;
/** The marks one lane draws, one per listed bar. */
const marks = (lanes: HTMLElement, name: string) => [...lanes.querySelectorAll(".kbot-sync__lane")]
  .find(lane => lane.querySelector("strong")?.textContent === name)!.querySelectorAll(".kbot-sync__track > svg");
const UNKNOWN_MARK = 'path[d="M-5 0H5"]';

it("moves one selected bar from the shared slider, the bar list and the markers alike", async () => {
  const lanes = await open();
  const cursor = slider();
  expect(cursor.value).toBe("10");
  expect(cursor.getAttribute("aria-valuetext")).toBe("Bar 10 · " + plainTime(ts(10)).text);
  expect(lanes.textContent).toContain("Backtest · exit · no fill");
  expect(lanes.textContent).toContain("Paper · exit · no fill recorded");
  expect(lanes.textContent).toContain("Replay · exit · no fill");
  // The slider drives the bar list and the inspector, keeps focus, and clears the last announcement.
  cursor.focus();
  fireEvent.change(cursor, { target: { value: "11" } });
  expect(picker().value).toBe("11");
  expect(screen.getByRole("heading", { name: "Bar 11 · Same decision" })).toBeDefined();
  expect(lanes.textContent).toContain("Backtest · exit · stop 1.06858924 at 2652.4031350");
  expect(cursor.getAttribute("aria-valuetext")).toBe("Bar 11 · " + plainTime(ts(11)).text);
  expect(slider()).toBe(cursor);
  expect(document.activeElement).toBe(cursor);
  expect(screen.getAllByRole("status")).toHaveLength(1);
  expect(screen.getByRole("status").textContent).toBe("");
  // The bar list drives the slider and the lanes.
  fireEvent.change(picker(), { target: { value: "5" } });
  expect(cursor.value).toBe("5");
  expect(lanes.textContent).toContain("Backtest · entry · entry 1.06858924 at 3051.5650200");
  expect(lanes.textContent).toContain("Replay · flat · entry 0.10685892 at 3051.5650200");
  // A marker naming another bar on the page moves the slider there.
  fireEvent.click(screen.getByRole("button", { name: /^Replay · Fill · entry · 0\.10685892 at 3051\.5650200/ }));
  expect(picker().value).toBe("4");
  expect(cursor.value).toBe("4");
});

it("says the starting cash differs and reads a fill or bar the archive cannot vouch for as unknown", async () => {
  const lanes = await open({ ...SHOWN, fills_complete: false });
  expect(lanes.textContent).toContain(
    "Differs from the replay: Starting cash (backtest 10000, replay 1000). The lanes can differ for that reason alone.",
  );
  expect(lanes.textContent).toContain("a bar without a recorded fill reads unknown");
  expect(lanes.textContent).toContain("All three are simulated, never market performance.");
  fireEvent.change(slider(), { target: { value: "12" } });
  expect(lanes.textContent).toContain("Backtest · unknown on this bar");
  fireEvent.change(slider(), { target: { value: "13" } });
  expect(lanes.textContent).toContain("Backtest · exit · fills unknown");
  expect(lanes.textContent).not.toContain("Backtest · exit · no fill");
  fireEvent.click(screen.getByText("Backtest settings beside the replay"));
  expect(lanes.textContent).toContain("Starting cashBacktest 10000 · Replay 1000 · differs");
  expect(lanes.textContent).toContain("Fee (bps)Backtest 120 · Replay 120 · same");
});

it("reads a bar that only some lanes have, and keeps the other lanes on it", async () => {
  const lanes = await open();
  fireEvent.change(slider(), { target: { value: "14" } });
  expect(lanes.textContent).toContain("Paper · no tick on this bar");
  expect(lanes.textContent).toContain("Backtest · flat · no fill");
  expect(lanes.textContent).toContain("Replay · flat · no fill");
  fireEvent.change(slider(), { target: { value: "15" } });
  expect(lanes.textContent).toContain("Replay · no bar");
  expect(lanes.textContent).toContain("Paper · flat · no fill recorded");
  // A paper tick that cannot be read as one evaluation says so, never "no fill".
  fireEvent.change(slider(), { target: { value: "16" } });
  expect(lanes.textContent).toContain("Paper · unknown on this bar");
  // A bar a lane is known not to have draws nothing there; only an unreadable one draws the unknown mark.
  expect(marks(lanes, "Paper")[14].querySelector(UNKNOWN_MARK)).toBeNull();
  expect(marks(lanes, "Replay")[15].querySelector(UNKNOWN_MARK)).toBeNull();
  expect(marks(lanes, "Paper")[16].querySelector(UNKNOWN_MARK)).not.toBeNull();
  expect(marks(lanes, "Backtest")[12].querySelector(UNKNOWN_MARK)).not.toBeNull();
});

it("calls the lanes the same only when every setting is read once and is the same", async () => {
  const same = await open({ ...SHOWN, settings: SAME });
  expect(same.textContent).toContain(
    "Same pack, data, engine, first evaluated and first traded bar, starting cash, fee and slippage as the replay.",
  );
  const lists: BacktestSetting[][] = [
    [],
    SAME.slice(1),
    [...SAME.slice(1), SAME[1]],
    [...SAME, SAME[0]],
    [...SAME, setting("spread_bps", 1, 1)],
  ];
  for (const settings of lists) {
    cleanup();
    const lanes = await open({ ...SHOWN, settings });
    expect(lanes.textContent).not.toContain("Same pack");
    expect(lanes.textContent).toContain("Not every setting could be compared, so the lanes are not called the same.");
  }
  cleanup();
  // A setting a side could not read, or whose comparison is no yes or no, is unknown.
  const unknown = await open({
    ...SHOWN, settings: SAME.map(item => item.name === "fee_bps" ? setting(item.name, null, 120)
      : item.name === "slippage_mult" ? { ...item, same: undefined } as unknown as BacktestSetting : item),
  });
  expect(unknown.textContent).toContain("Unknown, so not compared: Fee (bps), Slippage multiplier.");
  expect(unknown.textContent).not.toContain("Same pack");
  expect(unknown.textContent).not.toContain("Not every setting");
});

it("says where a run that ends before a listed bar stops, and nothing for a later end", async () => {
  const lanes = await open({ ...SHOWN, last_bar_ms: ts(15) });
  expect(lanes.textContent).toContain(
    "The backtest ends at " + plainTime(ts(15)).text + ", so it has no later bar. Its end changes no bar before it.",
  );
  fireEvent.change(slider(), { target: { value: "16" } });
  expect(lanes.textContent).toContain("Backtest · after the run's last bar");
  expect(marks(lanes, "Backtest")[16].querySelector(UNKNOWN_MARK)).toBeNull();
  fireEvent.change(slider(), { target: { value: "11" } });
  expect(lanes.textContent).toContain("Backtest · exit · stop 1.06858924 at 2652.4031350");
  cleanup();
  const later = await open({ ...SHOWN, last_bar_ms: ts(30) });
  expect(later.textContent).not.toContain("The backtest ends");
});

it("places each bar by its time, so an uneven gap stays uneven", () => {
  const side = { signal: "flat", position: "flat" };
  const bars = [0, 1, 4].map(hours => ({ bar_ts: T0 + hours * HOUR, paper: side, replay: side, markers: [] }));
  const opened: number[] = [];
  render(<SynchronizedModes bars={bars} start={7} active={7} open={index => opened.push(index)} />);
  const track = marks(screen.getByRole("region", { name: "Three modes on one time axis" }), "Paper")[0]
    .parentElement as unknown as SVGSVGElement;
  expect([...track.querySelectorAll(":scope > svg")].map(mark => mark.getAttribute("x"))).toEqual(["0%", "25%", "100%"]);
  // A click 40% along is nearer the bar an hour in than the one four hours in.
  vi.spyOn(track, "getBoundingClientRect").mockReturnValue({ left: 0, width: 400 } as DOMRect);
  fireEvent.click(track, { clientX: 160 });
  expect(opened).toEqual([8]);
});

it("picks the nearest bar from a click on a lane", async () => {
  const lanes = await open();
  const track = lanes.querySelector("svg.kbot-sync__track")!;
  // The page's 24 bars spread over 230px: bar 5 sits at 50px.
  vi.spyOn(track, "getBoundingClientRect").mockReturnValue({ left: 0, width: 230 } as DOMRect);
  fireEvent.click(track, { clientX: 52 });
  expect(picker().value).toBe("5");
  expect(slider().value).toBe("5");
  expect(screen.getByRole("status").textContent).toBe("");
});

it("says why the backtest lane is unavailable and still lines up paper and replay", async () => {
  const lanes = await open({
    status: "unavailable", reason: "other_dataset", fills_complete: false, settings: [], last_bar_ms: null,
  });
  expect(lanes.textContent).toContain("Backtest unavailable · No research run of this pack used the replayed data.");
  expect(lanes.textContent).toContain("Backtest · unavailable");
  expect(lanes.textContent).toContain("Replay · exit · no fill");
  expect(lanes.textContent).not.toContain("Differs from the replay");
  cleanup();
  // An answer with no lane at all reads the same way.
  const bare = await open(null);
  expect(bare.textContent).toContain("Backtest unavailable · Unknown reason.");
});

it("keeps the slider on the listed page and follows a new page", async () => {
  await open(SHOWN, 40);
  expect([slider().min, slider().max]).toEqual(["0", "24"]);
  fireEvent.click(screen.getByRole("button", { name: "Later bars" }));
  await screen.findByRole("heading", { name: "Bar 25 · Same decision" });
  expect([slider().min, slider().max, slider().value]).toEqual(["25", "39", "25"]);
  expect(picker().value).toBe("25");
});
