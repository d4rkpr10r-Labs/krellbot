import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { HistoricalForecastPanel } from "./HistoricalForecastPanel";
// The workstation's own answers, pinned by tests/test_history_panel_examples.py.
import examples from "./historyExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const ROUTE = "/api/v1/prediction-forecasts/assessment/history";
const LIMIT = 2 * 1024 * 1024;
type Recorded = { status: number; body: unknown };
type Call = { url: string; init: RequestInit };
type Answer = () => Response | Promise<Response>;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const replay = (recorded: Recorded) => json(recorded.body, recorded.status);
/** The workstation's own refusal texts. The panel uses its own words. */
const SERVER_TEXT = ["Check the forecast history", "Check the market, strategy", "The submitted data is too large",
  "csrf required", "session required", "Change this in Settings"];
/** What a verdict would say. A history never gets one, so the panel never says it. */
const VERDICT = /lower error|higher error|erred less|erred more|inconclusive|outperform|beat the (market|midpoint)/i;
const RESULT = /^Unverified history/;

/** Answers each request in turn. The last answer repeats. */
function workstation(...answers: Answer[]) {
  const queue = answers.length ? answers : [() => json(examples.full)];
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    return (queue.length > 1 ? queue.shift()! : queue[0])();
  }));
  return calls;
}

const history = (name = "history.json", size = 64) => new File([new Uint8Array(size)], name, { type: "application/json" });
const toggle = () => screen.getByRole("button", { name: "Unverified forecast history" });
const scoreButton = () => screen.getByRole("button", { name: "Score file" }) as HTMLButtonElement;
const choose = (file: File) => fireEvent.change(screen.getByLabelText("Forecast history file"), { target: { files: [file] } });

async function scored(file = history()) {
  fireEvent.click(toggle());
  choose(file);
  fireEvent.click(scoreButton());
  return screen.findByRole("region", { name: RESULT });
}

/** The value beside a term in a list of facts. */
function fact(region: HTMLElement, term: string) {
  return within(region).getByText(term).parentElement?.querySelector("dd")?.textContent;
}

it("sends nothing until a chosen file is scored, sends the file itself, and forgets it when closed", async () => {
  const calls = workstation();
  render(<HistoricalForecastPanel />);
  expect(toggle().getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByLabelText("Forecast history file")).toBeNull();
  fireEvent.click(toggle());
  expect(toggle().getAttribute("aria-expanded")).toBe("true");
  expect(scoreButton().disabled).toBe(true);
  const file = history();
  choose(file);
  expect(scoreButton().disabled).toBe(false);
  expect(calls).toEqual([]);
  fireEvent.click(scoreButton());
  await screen.findByRole("region", { name: "Unverified history · scores" });
  expect(calls).toHaveLength(1);
  const [{ url, init }] = calls;
  expect(url).toBe(ROUTE);
  // The original bytes, so the workstation refuses a repeated key or another JSON trick itself.
  expect(init.body).toBe(file);
  expect(init).toMatchObject({ method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error" });
  const headers = new Headers(init.headers);
  expect(headers.get("X-Krellbot-CSRF")).toBe("csrf");
  expect(headers.get("Content-Type")).toBe("application/json");
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: RESULT })).toBeNull();
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: RESULT })).toBeNull();
  expect(scoreButton().disabled).toBe(true);
  expect(calls).toHaveLength(1);
});

it("shows a history that meets every floor as unverified figures with no verdict", async () => {
  workstation();
  render(<HistoricalForecastPanel />);
  const result = await scored(history("model-2025.json"));
  expect(fact(result, "File")).toBe("model-2025.json");
  expect(fact(result, "Rows in the file")).toBe("107");
  expect(fact(result, "Scored · settled YES or NO")).toBe("104");
  expect(fact(result, "With a market midpoint")).toBe("84 · 32 event groups");
  expect(fact(result, "Without a midpoint")).toBe("20");
  expect(fact(result, "Not scored")).toBe("1 skipped · 1 pending · 1 void");
  expect(fact(result, "SHA-256 of the parsed document")).toBe(examples.full.input_sha256);
  expect(fact(result, "Forecast Brier · all 104 forecasts")).toBe("0.1804");
  expect(fact(result, "Forecast Brier · 84 forecasts with a midpoint")).toBe("0.1824");
  expect(fact(result, "Midpoint Brier · the same 84 forecasts")).toBe("0.2525");
  expect(fact(result, "Midpoint minus forecast · 84 pairs")).toBe("+0.0701");
  expect(fact(result, "95% interval of that difference · 32 event groups resampled 1,000 times")).toBe("+0.01472 to +0.1137");
  const calibration = within(result).getByRole("table", { name: /^Calibration/ });
  expect(within(calibration).getByRole("row", { name: /^20–30%/ }).textContent).toContain("Too few to judge");
  expect(within(calibration).getByRole("row", { name: /^90–100%/ }).textContent).toContain("85.71%");
  expect(within(result).getByRole("table", { name: /^Brier by quoted spread/ }).textContent).toContain("Over 5¢840.18240.2525");
  const text = result.textContent ?? "";
  expect(text).not.toMatch(VERDICT);
  expect(text).toContain("not an edge, a track record or market performance");
  // Apart from the person's own forecasts, and labelled as research on a declared file.
  const panel = screen.getByRole("region", { name: "Unverified forecast history" }).textContent ?? "";
  expect(panel).toContain("made after the fact");
  expect(panel).toContain("never joins your declared forecasts, the frozen split or its scores");
});

it("shows only counts and the missed floors when the workstation withholds the figures", async () => {
  const cases: [Recorded["body"], string, string[]][] = [
    [examples.sparse, "below the coverage floors",
      ["Scored forecasts: needs 100, 98 short", "Event groups with a midpoint: needs 30, 29 short"]],
    [examples.unread, "below the coverage floors", ["Scored forecasts: needs 100, 99 short",
      "Forecasts with a midpoint: needs 1 (80% of those scored), 1 short", "Event groups with a midpoint: needs 30, 30 short"]],
    [examples.none_scored, "No forecast in this file settled YES or NO",
      ["Scored forecasts: needs 100, 100 short", "Event groups with a midpoint: needs 30, 30 short"]],
  ];
  for (const [answer, caution, floors] of cases) {
    workstation(() => json(answer));
    render(<HistoricalForecastPanel />);
    const result = await scored();
    expect(within(result).getByRole("heading").textContent).toBe("Unverified history · coverage only");
    expect(result.textContent).toContain(caution);
    expect(within(result).getAllByRole("listitem").map(item => item.textContent)).toEqual(floors);
    expect(result.textContent).not.toMatch(/Brier|interval|Calibration/);
    expect(within(result).queryByRole("table")).toBeNull();
    expect(result.textContent).not.toMatch(VERDICT);
    cleanup();
  }
});

it("refuses an answer that contradicts itself or the floors, and shows nothing from it", async () => {
  const { full, sparse, unread } = examples;
  const broken: Record<string, Answer> = {
    "a verdict": () => json({ ...full, scores: { ...full.scores, comparison: "lower_error" } }),
    "figures below a floor": () => json({ ...full, scores: { ...full.scores, clusters: 29 } }),
    "coverage only where every floor is met": () => json({ ...full,
      scores: { coverage_only: true, n: 104, paired: 84, unmatched: 20, clusters: 32, missed: [] } }),
    "figures beside the missed floors": () => json({ ...sparse, scores: { ...sparse.scores, brier: "0.1" } }),
    "figures where a floor is missed": () => json({ ...sparse, scores: { ...full.scores, n: 2, paired: 2, unmatched: 0 } }),
    "a missed floor left out": () => json({ ...sparse, scores: { ...sparse.scores, missed: sparse.scores.missed.slice(1) } }),
    "a floor that is met": () => json({ ...sparse, scores: { ...sparse.scores,
      missed: [...sparse.scores.missed, { floor: "paired_midpoints", required: 2, short: 0 }] } }),
    "a shortfall that does not add up": () => json({ ...sparse, scores: { ...sparse.scores,
      missed: [{ ...sparse.scores.missed[0], short: 97 }, sparse.scores.missed[1]] } }),
    "the unassessed format": () => json({ ...full, format: "forecast-history-scores/v1" }),
    "outcomes it claims to have checked": () => json({ ...full, basis: { ...full.basis, outcomes: "sha256" } }),
    "a registry it changed": () => json({ ...full, registry: "updated" }),
    "forecasts it says were declared in time": () => json({ ...full, made: "declared" }),
    "the unassessed digest": () => json({ ...full, result_sha256: "0".repeat(64) }),
    "a reading missing": () => json({ ...full, readings: full.readings.slice(1) }),
    "a reading twice": () => json({ ...full, readings: [full.readings[0], ...full.readings.slice(0, -1)] }),
    "a reading twice beside the rest": () => json({ ...full, readings: [...full.readings, full.readings[0]] }),
    "a reading for no market": () => json({ ...full, readings: [{ ...full.readings[0], market_id: "" }, ...full.readings.slice(1)] }),
    "more rows than a file can hold": () => json({ ...full, excluded: { ...full.excluded, void: 1900 } }),
    "counts that do not add up": () => json({ ...sparse, scores: { ...sparse.scores, n: 3 } }),
    "forecasts without a midpoint that do not add up": () => json({ ...full, scores: { ...full.scores, unmatched: 21 } }),
    "more event groups than forecasts with a midpoint": () => json({ ...full, scores: { ...full.scores, clusters: 85 } }),
    "event groups with no midpoint": () => json({ ...unread, scores: { ...unread.scores, clusters: 1 } }),
    "calibration that does not add up": () => json({ ...full,
      scores: { ...full.scores, deciles: full.scores.deciles.map((d, i) => i === 0 ? { ...d, n: d.n + 1 } : d) } }),
    "another seed": () => json({ ...full, scores: { ...full.scores, seed: 1 } }),
    "a list": () => json([full]),
    "no JSON at all": () => new Response("<html>", { status: 200 }),
  };
  for (const [name, answer] of Object.entries(broken)) {
    workstation(answer);
    render(<HistoricalForecastPanel />);
    fireEvent.click(toggle());
    choose(history());
    fireEvent.click(scoreButton());
    expect((await screen.findByRole("alert")).textContent, name)
      .toBe("The answer did not match this request, so nothing is shown. Try again.");
    expect(screen.queryByRole("region", { name: RESULT }), name).toBeNull();
    expect(document.body.textContent, name).not.toMatch(/Brier|short|0\.1804|skipped/);
    cleanup();
  }
});

it("explains each refusal in its own words, never the workstation's", async () => {
  const cases: [Recorded, string][] = [
    [examples.invalid_history, "The workstation could not score this file. Check every field, time, outcome and reading against forecast-history/v1."],
    [examples.invalid_request, "The workstation could not read this file as one JSON object in UTF-8 with no repeated keys."],
    [examples.too_large, "This file is larger than 2 MiB, the most the workstation reads."],
    [examples.session, "This page's session has ended. Reload the page, then try again."],
    [examples.signed_out, "This page's session has ended. Reload the page and log in again."],
    [examples.remote_read_only, "This Tailscale session is read-only, so it cannot score a file. Use a local session on this computer."],
  ];
  for (const [recorded, words] of cases) {
    workstation(() => replay(recorded));
    render(<HistoricalForecastPanel />);
    fireEvent.click(toggle());
    choose(history());
    fireEvent.click(scoreButton());
    expect((await screen.findByRole("alert")).textContent).toBe(words);
    for (const text of SERVER_TEXT) expect(document.body.textContent).not.toContain(text);
    expect(screen.queryByRole("region", { name: RESULT })).toBeNull();
    cleanup();
  }
});

it("keeps the chosen file so a failed score can be tried again", async () => {
  const calls = workstation(() => Promise.reject(new TypeError("Failed to fetch")), () => json(examples.full));
  render(<HistoricalForecastPanel />);
  fireEvent.click(toggle());
  const file = history();
  choose(file);
  fireEvent.click(scoreButton());
  expect((await screen.findByRole("alert")).textContent).toBe("The file could not be sent or the workstation did not answer. Try again.");
  fireEvent.click(scoreButton());
  await screen.findByRole("region", { name: "Unverified history · scores" });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(calls.map(call => call.init.body === file)).toEqual([true, true]);
});

it("refuses an empty or oversized file before sending it", async () => {
  const calls = workstation();
  render(<HistoricalForecastPanel />);
  fireEvent.click(toggle());
  for (const size of [0, LIMIT + 1]) {
    choose(history("refused.json", size));
    expect(screen.getByRole("alert").textContent).toBe("Choose a JSON file between 1 byte and 2 MiB.");
    expect(scoreButton().disabled).toBe(true);
  }
  expect(calls).toEqual([]);
  choose(history("largest.json", LIMIT));
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(scoreButton());
  await screen.findByRole("region", { name: RESULT });
  expect(calls).toHaveLength(1);
});

it("drops an answer that arrives after another file is chosen or the panel closes", async () => {
  const pending: ((response: Response) => void)[] = [];
  const calls = workstation(() => new Promise<Response>(resolve => { pending.push(resolve); }));
  render(<HistoricalForecastPanel />);
  fireEvent.click(toggle());
  choose(history("first.json"));
  fireEvent.click(scoreButton());
  expect(screen.getByRole("status").textContent).toBe("Scoring the file…");
  expect(scoreButton().getAttribute("aria-disabled")).toBe("true");
  // A second press while one is in flight sends nothing.
  fireEvent.click(scoreButton());
  expect(calls).toHaveLength(1);
  choose(history("second.json"));
  expect(calls[0].init.signal?.aborted).toBe(true);
  expect(screen.queryByRole("status")).toBeNull();
  await act(async () => { pending[0](json(examples.full)); });
  expect(screen.queryByRole("region", { name: RESULT })).toBeNull();
  fireEvent.click(scoreButton());
  expect(calls).toHaveLength(2);
  fireEvent.click(toggle());
  expect(calls[1].init.signal?.aborted).toBe(true);
  await act(async () => { pending[1](replay(examples.invalid_history)); });
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: RESULT })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(calls).toHaveLength(2);
});

it("moves focus in the same commit that shows a result or a problem", async () => {
  workstation(() => json(examples.sparse), () => replay(examples.invalid_history));
  // Each commit's DOM and focus, read before any passive effect can run.
  const commits: { heading: string; alert: string; active: Element | null }[] = [];
  render(<Profiler id="history" onRender={() => {
    commits.push({
      heading: document.querySelector("h3")?.textContent ?? "",
      alert: document.querySelector("[role=alert]")?.textContent ?? "",
      active: document.activeElement,
    });
  }}><HistoricalForecastPanel /></Profiler>);
  fireEvent.click(toggle());
  choose(history("empty.json", 0));
  const refused = screen.getByRole("alert");
  expect(commits.find(commit => commit.alert === refused.textContent)?.active).toBe(refused);
  choose(history());
  fireEvent.click(scoreButton());
  const heading = await screen.findByRole("heading", { name: "Unverified history · coverage only" });
  expect(commits.find(commit => commit.heading === heading.textContent)?.active).toBe(heading);
  const before = commits.length;
  fireEvent.click(scoreButton());
  const alert = await screen.findByRole("alert");
  expect(commits.slice(before).find(commit => commit.alert === alert.textContent)?.active).toBe(alert);
  expect(screen.queryByRole("heading", { name: RESULT })).toBeNull();
});

it("leaves focus where the person moved it outside the panel", async () => {
  workstation();
  render(<><button type="button">Elsewhere</button><HistoricalForecastPanel /></>);
  fireEvent.click(toggle());
  choose(history());
  fireEvent.click(scoreButton());
  const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
  elsewhere.focus();
  await screen.findByRole("region", { name: RESULT });
  expect(document.activeElement).toBe(elsewhere);
});
