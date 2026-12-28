import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StudyPanel } from "./StudyPanel";
// The workstation's own comparisons, pinned by tests/test_study_comparison_workstation.py.
import comparisons from "./studyComparisonExamples.json";
// The workstation's own study file of the documented cases, pinned by tests/test_study_workstation.py.
import examples from "./studyExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const ROUTE = "/api/v1/prediction-study/";
type Route = "compare" | "export";
type Call = { url: string; init: RequestInit };
type Answer = () => Response | Promise<Response>;
type Recorded = { status: number; body: unknown };
/** An answer to change in a test, whatever its JSON types. */
type Loose = any;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const replay = (recorded: Recorded) => json(recorded.body, recorded.status);
/** A copy of an answer with one part changed. */
function edited(answer: unknown, change: (copy: Loose) => void) {
  const copy = structuredClone(answer) as Loose;
  change(copy);
  return copy;
}

/** Answers each route in turn from its own queue, the workstation's counts-only comparison by default. */
function workstation(answers: Partial<Record<Route, Answer[]>> = {}) {
  const queues: Record<Route, Answer[]> = {
    compare: [() => json(comparisons.counts)],
    export: [() => json(examples.created)],
    ...answers,
  };
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    const queue = queues[url.slice(ROUTE.length) as Route];
    return (queue.length > 1 ? queue.shift()! : queue[0])();
  }));
  return calls;
}

const file = (contents: BlobPart, name = "cases.json") => new File([contents], name, { type: "application/json" });
/** Lets a chosen file be read, so its request is in flight. */
const flush = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
const toggle = () => screen.getByRole("button", { name: "Frozen BTC studies" });
const panel = () => screen.getByRole("region", { name: "Frozen BTC studies" });
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const choose = (chosen: File) => fireEvent.change(screen.getByLabelText("Cases file"), { target: { files: [chosen] } });
const COMPARED = /^Your cases compared · /;
const CASES_TEXT = '[{"recording": "the cases as they are"}]';
const MISMATCH = "The answer did not match this request, so nothing is shown. Try again.";
const CUTOFF = "2026-12-03 00:00:01.800 UTC";
const HELPED = "helped: a smaller squared error than the prior's";
const EMPTY = ["—", "—", "—", "—", "—"];

async function compared() {
  fireEvent.click(toggle());
  choose(file(CASES_TEXT));
  fireEvent.click(button("Compare your cases"));
  return screen.findByRole("region", { name: COMPARED });
}

/** Every term and value of the facts in ``place``, in order. */
function facts(place: HTMLElement) {
  return [...place.querySelectorAll(".market-facts > div")].map(row => [...row.children].map(cell => cell.textContent));
}

/** The text of every cell of the table of cases, row by row. */
function cases(place: HTMLElement) {
  const table = within(place).getByRole("region", { name: "Each case" });
  return [...table.querySelectorAll("tbody tr")].map(row => [...row.children].map(cell => cell.textContent));
}

it("sends the cases file's own text and shows each case, with counts only below the coverage floors", async () => {
  const calls = workstation();
  render(<StudyPanel />);
  fireEvent.click(toggle());
  expect(button("Compare your cases").disabled).toBe(true);
  // Windows line endings and all: the text goes as a JSON string, and the workstation reads it as it is.
  const text = '[{"recording": "one"},\r\n {"recording": "two"}]';
  choose(file(text));
  expect(calls).toEqual([]);
  fireEvent.click(button("Compare your cases"));
  const shown = await screen.findByRole("region", { name: "Your cases compared · 3 cases" });
  expect(calls).toHaveLength(1);
  const [{ url, init }] = calls;
  expect(url).toBe(ROUTE + "compare");
  expect(init.body).toBe(JSON.stringify({ cases: text }));
  expect(init).toMatchObject({ method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error" });
  const headers = new Headers(init.headers);
  expect(headers.get("X-Krellbot-CSRF")).toBe("csrf");
  expect(headers.get("Content-Type")).toBe("application/json");
  expect(document.activeElement).toBe(within(shown).getByRole("heading", { level: 3 }));
  expect(facts(shown)).toEqual([
    ["Cases", "3"],
    ["Blocked in this home", "None"],
    ["Common sample", "1 case · 1 cutoff group"],
    ["Study SHA-256", comparisons.counts.study_sha256],
    ["Market midpoint", "3 forecasts · 2 settled YES or NO"],
    ["Spot blend", "2 forecasts · 1 settled YES or NO · no forecast: no available close 1"],
    ["Prior without spot", "3 forecasts · 2 settled YES or NO"],
  ]);
  expect(shown.textContent).toContain("Counts only: the common sample is below the coverage floors, so the workstation gives no score.");
  expect(within(shown).getAllByRole("listitem").map(item => item.textContent)).toEqual(
    ["Cases in the common sample: needs 100, 99 short", "Cutoff groups: needs 30, 29 short"]);
  expect(shown.textContent).toContain("Scores need 100 of them across 30 cutoff groups.");
  expect(shown.textContent).not.toMatch(/Brier|interval/);
  expect(cases(shown)).toEqual([
    ["Case 1", CUTOFF, "settled · YES won", "0.45", "0.55", "0.50", HELPED, "Yes"],
    ["Case 2", CUTOFF, "settled · YES lost", "0.45", "No forecast · no available close", "0.50",
      "skipped · no available close", "No"],
    ["Case 3", CUTOFF, "no final", "0.45", "0.55", "0.50", "unknown · no final", "No"],
  ]);
  // The cases scroll inside the panel, so a keyboard can reach and scroll them.
  expect(within(shown).getByRole("region", { name: "Each case" }).tabIndex).toBe(0);
});

it("shows the workstation's scores once the common sample meets every floor, and never a verdict", async () => {
  workstation({ compare: [() => json(comparisons.scores)] });
  render(<StudyPanel />);
  const shown = await compared();
  expect(within(shown).getByRole("heading", { level: 3 }).textContent).toBe("Your cases compared · 100 cases");
  expect(facts(shown)).toEqual([
    ["Cases", "100"],
    ["Blocked in this home", "None"],
    ["Common sample", "100 cases · 30 cutoff groups"],
    ["Study SHA-256", comparisons.scores.study_sha256],
    ["Market midpoint Brier", "0.2775"],
    ["Spot blend Brier", "0.2268"],
    ["Prior without spot Brier", "0.2522"],
    ["Midpoint minus spot blend", "+0.05074 · 95% interval +0.02719 to +0.07494"],
    ["Midpoint minus prior without spot", "+0.02528 · 95% interval −0.001944 to +0.05535"],
    ["Market midpoint", "100 forecasts · 100 settled YES or NO"],
    ["Spot blend", "100 forecasts · 100 settled YES or NO"],
    ["Prior without spot", "100 forecasts · 100 settled YES or NO"],
  ]);
  expect(shown.textContent).toContain("These figures describe the cases you chose and nothing more.");
  expect(shown.textContent).not.toContain("Counts only");
  expect(cases(shown)).toHaveLength(100);
  expect(cases(shown).every(row => row[7] === "Yes")).toBe(true);
});

it("shows how the study treated each case: every effect, each skip and a block with nothing else", async () => {
  workstation({ compare: [() => json(comparisons.paths)] });
  render(<StudyPanel />);
  const shown = await compared();
  expect(facts(shown)).toEqual([
    ["Cases", "11"],
    ["Blocked in this home", "case 11"],
    ["Common sample", "3 cases · 1 cutoff group"],
    ["Study SHA-256", comparisons.paths.study_sha256],
    ["Market midpoint", "7 forecasts · 6 settled YES or NO · no forecast: holdout overlap 1, no midpoint 1, past cutoff 1, "
      + "unknown reference 1"],
    ["Spot blend", "6 forecasts · 5 settled YES or NO · no forecast: holdout overlap 1, no available close 2, past cutoff 1, "
      + "unknown reference 1"],
    ["Prior without spot", "8 forecasts · 7 settled YES or NO · no forecast: holdout overlap 1, past cutoff 1, "
      + "unknown reference 1"],
  ]);
  expect(cases(shown)).toEqual([
    ["Case 1", CUTOFF, "settled · YES won", "0.45", "0.55", "0.50", HELPED, "Yes"],
    ["Case 2", CUTOFF, "settled · YES lost", "0.45", "0.55", "0.50", "failed: a larger squared error than the prior's", "Yes"],
    ["Case 3", CUTOFF, "settled · YES won", "0.45", "0.6", "0.60", "unchanged: the same squared error as the prior's", "Yes"],
    ["Case 4", CUTOFF, "settled · YES lost", "0.45", "No forecast · no available close", "0.50",
      "skipped · no available close", "No"],
    ["Case 5", ...EMPTY, "skipped · unknown reference", "No"],
    ["Case 6", ...EMPTY, "too late · past cutoff", "No"],
    ["Case 7", CUTOFF, "settled · YES won", "0.45", "0.55", "0.50", "too late · outcome known", "No"],
    ["Case 8", CUTOFF, "settled · YES won", "0.45", "No forecast · no available close", "0.50", "too late · late publication",
      "No"],
    ["Case 9", CUTOFF, "no final", "0.45", "0.55", "0.50", "unknown · no final", "No"],
    ["Case 10", CUTOFF, "settled · YES won", "No forecast · no midpoint", "0.55", "0.50", HELPED, "No"],
    ["Case 11", ...EMPTY, "Blocked · a holdout lock covers the spot window this decision reads", "No"],
  ]);
});

it("shows a withheld contract and a sibling in its event family alike, with nothing about either", async () => {
  workstation({ compare: [() => json(comparisons.withheld)] });
  render(<StudyPanel />);
  const shown = await compared();
  const blocked = "Blocked · the frozen forecast split withholds this contract or its event family";
  expect(facts(shown).slice(0, 3)).toEqual([["Cases", "3"], ["Blocked in this home", "cases 1 and 2"],
    ["Common sample", "1 case · 1 cutoff group"]]);
  expect(cases(shown)).toEqual([
    ["Case 1", ...EMPTY, blocked, "No"],
    ["Case 2", ...EMPTY, blocked, "No"],
    ["Case 3", CUTOFF, "settled · YES won", "0.45", "0.55", "0.50", HELPED, "Yes"],
  ]);
});

it("says when no case is in the common sample", async () => {
  workstation({ compare: [() => json(comparisons.none)] });
  render(<StudyPanel />);
  const shown = await compared();
  expect(shown.textContent).toContain("None of these cases is in the common sample, so nothing is scored.");
  expect(within(shown).getAllByRole("listitem").map(item => item.textContent)).toEqual(
    ["Cases in the common sample: needs 100, 100 short", "Cutoff groups: needs 30, 30 short"]);
  expect(facts(shown)[2]).toEqual(["Common sample", "0 cases · 0 cutoff groups"]);
});

const LOCKS = "This home's holdout lock file could not be read, so no study ran. Research runs stay refused until "
  + "research/holdout-locks.json in your Krellbot home is restored.";
const REFUSALS: [string, Answer, string][] = [
  ["cases the study cannot read", () => replay(comparisons.invalid_cases),
    "The workstation could not study these cases. The cases file must be a JSON list of 1 to 128 complete BTC study cases, one per contract."],
  ["unreadable holdout locks", () => replay(comparisons.refused), LOCKS],
  ["unreadable forecast records",
    () => json({ error: { code: "forecasts_unavailable", message: "The local forecast records could not be read, so no study ran." } }, 503),
    "This home's forecast records could not be read, so no study ran. Try again shortly."],
  ["another study request", () => json({ error: { code: "study_busy", message: "Another study request is still running." } }, 409),
    "Another study request is still running on this workstation. Try again when it ends."],
  ["files over the limit", () => json({ error: { code: "payload_too_large", message: "The submitted data is too large." } }, 413),
    "These files are larger than the workstation reads. A study file and a cases file may each be at most 24 MiB."],
  ["a request it cannot read",
    () => json({ error: { code: "invalid_study_request", message: "Send one JSON object with the study files as text." } }, 400),
    "The workstation could not read this request. Reload the page and try again."],
  ["a read-only Tailscale session", () => json({ code: "remote_read_only", message: "Change this in Settings" }, 403),
    "This Tailscale session is read-only, so it cannot run a study. Use a local session on this computer."],
  ["no answer", () => Promise.reject(new TypeError("Failed to fetch")),
    "The files could not be sent or the workstation did not answer. Try again."],
];

it.each(REFUSALS)("answers %s in the page's own words and shows nothing the workstation said", async (_, answer, text) => {
  workstation({ compare: [answer] });
  render(<StudyPanel />);
  fireEvent.click(toggle());
  choose(file(CASES_TEXT));
  fireEvent.click(button("Compare your cases"));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe(text);
  expect(document.activeElement).toBe(alert);
  const shown = panel().textContent ?? "";
  for (const words of ["Check the cases:", "The local holdout locks", "The local forecast records", "Change this in Settings",
    "The submitted data is too large", "Send one JSON object"]) expect(shown).not.toContain(words);
  expect(screen.queryByRole("region", { name: COMPARED })).toBeNull();
});

const { counts, scores, paths, withheld } = comparisons;
/** The scored comparison without one of its cases, with every count the study would give for the rest. */
const smaller = edited(scores, copy => {
  copy.decisions.pop();
  for (const mode of ["market", "spot", "removed"]) {
    Object.assign(copy.coverage[mode], { decisions: 99, forecasts: 99, resolved: 99 });
    Object.assign(copy.common[mode], { n: 99, paired: 99 });
  }
});
const MISMATCHED: [string, unknown][] = [
  ["a comparison with a verdict", { ...counts, verdict: "the spot blend wins" }],
  ["a study file", examples.created],
  ["an answer in another format", { ...counts, format: "krellbot.btc-study-transfer.v1" }],
  ["no case", { ...counts, decisions: [] }],
  ["a case twice", { ...counts, decisions: [counts.decisions[0], counts.decisions[0], counts.decisions[2]] }],
  ["a forecast that also names a skip", edited(counts, copy => { copy.decisions[0].alternatives.spot.skip = "stale_close"; })],
  ["a missing forecast without its reason", edited(counts, copy => { copy.decisions[1].alternatives.spot.skip = null; })],
  ["a blocked case that shows its cutoff", edited(paths, copy => { copy.decisions[10].cutoff_ms = counts.decisions[0].cutoff_ms; })],
  ["a blocked case that shows a forecast",
    edited(paths, copy => { copy.decisions[10].alternatives.market = { probability_yes: "0.45", skip: null }; })],
  ["a block for a reason the page does not know", edited(withheld, copy => {
    copy.decisions[0].reason = "elsewhere";
    for (const mode of ["market", "spot", "removed"]) copy.decisions[0].alternatives[mode].skip = "elsewhere";
  })],
  ["an effect its forecasts contradict", edited(counts, copy => { copy.decisions[0].effect = "failed"; })],
  ["an unchanged effect of different forecasts",
    edited(paths, copy => { copy.decisions[2].alternatives.spot.probability_yes = "0.61"; })],
  ["an outcome with no final that names a target", edited(counts, copy => { copy.decisions[2].target_yes = "1"; })],
  ["a skip that is not the spot blend's", edited(counts, copy => { copy.decisions[1].reason = "stale_close"; })],
  ["a case without its prior", edited(counts, copy => {
    copy.decisions[0].alternatives.removed = { probability_yes: null, skip: "no_prior" };
  })],
  ["counts that are not the cases'", edited(counts, copy => { copy.coverage.spot.forecasts = 3; })],
  ["a reason no case gives", edited(counts, copy => { copy.coverage.market.no_forecast = { no_midpoint: 1 }; })],
  ["a common sample of another size", edited(counts, copy => { copy.common.spot.n = 2; })],
  ["cutoff groups the common sample does not have", edited(counts, copy => { copy.common.spot.clusters = 2; })],
  ["a case in the common sample without a midpoint", edited(counts, copy => {
    Object.assign(copy.common.removed, { paired: 0, unmatched: 1 });
  })],
  ["a floor missed by another amount", edited(counts, copy => { copy.common.spot.missed[0].short = 98; })],
  ["scores of a common sample below a floor", smaller],
  ["counts only when every floor is met", edited(scores, copy => {
    copy.common.spot = { coverage_only: true, n: 100, paired: 100, unmatched: 0, clusters: 30, missed: [] };
  })],
  ["a score with another seed", edited(scores, copy => { copy.common.spot.seed = 1; })],
  ["a Brier on fewer than every case", edited(scores, copy => { copy.common.spot.paired_brier = "0.3"; })],
  ["midpoint Briers that differ", edited(scores, copy => { copy.common.removed.midpoint_brier = "0.28"; })],
  ["a difference its Briers contradict", edited(scores, copy => { copy.common.spot.difference = "0.06"; })],
  ["an interval in the wrong order", edited(scores, copy => { copy.common.spot.interval.reverse(); })],
  ["an interval beyond one", edited(scores, copy => { copy.common.spot.interval[1] = "1.5"; })],
  ["a market midpoint that differs from itself", edited(scores, copy => { copy.common.market.interval = ["-0.01", "0.01"]; })],
  ["a verdict on the common sample", edited(scores, copy => { copy.common.spot.comparison = "better than the midpoint"; })],
  ["a score with tables the page never shows", edited(scores, copy => { copy.common.spot.deciles = []; })],
];

it.each(MISMATCHED)("shows nothing from %s", async (_, body) => {
  workstation({ compare: [() => json(body)] });
  render(<StudyPanel />);
  fireEvent.click(toggle());
  choose(file(CASES_TEXT));
  fireEvent.click(button("Compare your cases"));
  expect((await screen.findByRole("alert")).textContent).toBe(MISMATCH);
  expect(screen.queryByRole("region", { name: COMPARED })).toBeNull();
});

it("reads every comparison the workstation gives", async () => {
  for (const answer of [counts, scores, paths, withheld, comparisons.none]) {
    workstation({ compare: [() => json(answer)] });
    render(<StudyPanel />);
    const shown = await compared();
    expect(within(shown).getByRole("heading", { level: 3 }).textContent).toBe(
      `Your cases compared · ${answer.decisions.length} case${answer.decisions.length === 1 ? "" : "s"}`);
    cleanup();
  }
});

it("drops a comparison that arrives after other cases are chosen or the panel is closed", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const calls = workstation({ compare: [async () => { await held; return json(counts); }] });
  render(<StudyPanel />);
  fireEvent.click(toggle());
  choose(file(CASES_TEXT));
  fireEvent.click(button("Compare your cases"));
  await flush();
  expect(screen.getByRole("status").textContent).toBe("Comparing your cases…");
  // Other cases: the comparison in flight is of the cases chosen before.
  choose(file(CASES_TEXT, "other.json"));
  expect(calls[0].init.signal?.aborted).toBe(true);
  expect(screen.queryByRole("status")).toBeNull();
  release();
  await flush();
  expect(screen.queryByRole("region", { name: COMPARED })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText("Chosen cases: other.json")).toBeTruthy();

  let again = () => {};
  const later = new Promise<void>(resolve => { again = resolve; });
  const more = workstation({ compare: [async () => { await later; return json(counts); }] });
  fireEvent.click(button("Compare your cases"));
  await flush();
  fireEvent.click(toggle());
  expect(more[0].init.signal?.aborted).toBe(true);
  again();
  await flush();
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: COMPARED })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
});

it("runs one request at a time, keeps a comparison beside a new study file and clears it for other cases", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const calls = workstation({ compare: [async () => { await held; return json(counts); }] });
  const outside = document.body.appendChild(document.createElement("button"));
  render(<StudyPanel />);
  fireEvent.click(toggle());
  choose(file(CASES_TEXT));
  button("Compare your cases").focus();
  fireEvent.click(button("Compare your cases"));
  await flush();
  expect(button("Compare your cases").getAttribute("aria-disabled")).toBe("true");
  expect(button("Compare your cases").disabled).toBe(false);
  fireEvent.click(button("Compare your cases"));
  fireEvent.click(button("Create study file"));
  await flush();
  expect(calls.map(call => call.url)).toEqual([ROUTE + "compare"]);
  // Focus the person moved out of the panel stays where they put it.
  outside.focus();
  release();
  await screen.findByRole("region", { name: "Your cases compared · 3 cases" });
  expect(document.activeElement).toBe(outside);
  outside.remove();
  fireEvent.click(button("Create study file"));
  await screen.findByRole("region", { name: "Study file made · 3 decisions" });
  expect(screen.getByRole("region", { name: "Your cases compared · 3 cases" })).toBeTruthy();
  // Both are about the cases chosen, so other cases clear both.
  choose(file(CASES_TEXT, "other.json"));
  expect(screen.queryByRole("region", { name: /^(Your cases compared|Study file made)/ })).toBeNull();
});

it("asks for the cases file again when the browser can no longer read it", async () => {
  const calls = workstation();
  render(<StudyPanel />);
  fireEvent.click(toggle());
  const moved = file(CASES_TEXT);
  Object.defineProperty(moved, "arrayBuffer", { value: () => Promise.reject(new DOMException("moved", "NotReadableError")) });
  choose(moved);
  fireEvent.click(button("Compare your cases"));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "The browser can no longer read the chosen file. It may have changed or moved since you chose it. Choose it again.");
  expect(button("Compare your cases").disabled).toBe(true);
  expect(calls).toEqual([]);
});

it("calls a comparison research on the cases you chose, never market performance or a reason to trade", async () => {
  workstation({ compare: [() => json(scores)] });
  render(<StudyPanel />);
  const before = panel().textContent ?? "";
  expect(before).toBe("Frozen BTC studies");
  const shown = await compared();
  expect(shown.textContent).toContain("You chose these cases, so nothing here keeps them from favoring one forecast.");
  expect(shown.textContent).toContain("This is research on recorded data, not market performance or a reason to trade.");
  const text = panel().textContent ?? "";
  expect(text).not.toMatch(/\b(profit|returns?|edge|win rate|winner|wins?|beats?|outperform\w*|signal)\b/i);
  expect(text).not.toMatch(/paper only|this release|live trading/i);
});
