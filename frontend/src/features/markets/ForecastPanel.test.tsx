import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plainTime } from "../../components/format/timeFormat";
import { ForecastPanel } from "./ForecastPanel";
// The workstation's own answers, pinned by tests/test_forecast_panel_examples.py.
import examples from "./forecastExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const BASE = "/api/v1/prediction-forecasts";
type Refusal = { status: number; retry_after: string | null; body: unknown };
type State = "unlocked" | "locked" | "revealed";
type Call = { method: string; path: string; body?: unknown };

const copy = <T,>(value: T): T => JSON.parse(JSON.stringify(value));
function json(body: unknown, status = 200, retry: string | null = null) {
  return new Response(JSON.stringify(body), { status, headers: retry ? { "Retry-After": retry } : {} });
}
const refuse = (r: Refusal) => json(r.body, r.status, r.retry_after);
const SERVER_TEXT = ["Repair or move it", "Try again shortly", "Check the frozen split", "could not be read."];

/** A workstation that answers as the examples do and moves from unlocked to locked to revealed. */
function workstation(start: State, change: Partial<Record<string, (call: Call) => Response | Promise<Response>>> = {}) {
  let state = start;
  const calls: Call[] = [];
  const fetch = vi.fn(async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const call: Call = { method, path: url.slice(BASE.length), ...(init.body ? { body: JSON.parse(String(init.body)) } : {}) };
    calls.push(call);
    if (method === "POST") expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    const key = method === "POST" ? (call.path === "/observe" ? "observe" : "reveal" in (call.body as object) ? "reveal" : "lock")
      : call.path === "/scores" ? "scores" : "list";
    const special = change[key];
    if (special) return special(call);
    if (key === "observe") return json(examples.checked);
    if (key === "lock") { state = "locked"; return json(examples.lock); }
    if (key === "reveal") { state = "revealed"; return json(examples.reveal); }
    if (key === "scores") return json(examples[`scores_${state}`]);
    return json(examples[`list_${state}`]);
  });
  vi.stubGlobal("fetch", fetch);
  return { calls, posts: () => calls.filter(c => c.method === "POST").map(c => [c.path, c.body]) };
}

async function open() {
  fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
  await screen.findByRole("heading", { name: /Declare forecasts/ });
}

async function settle() {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
}

it("reads nothing until opened and drops everything when closed", async () => {
  const server = workstation("unlocked");
  render(<ForecastPanel />);
  const toggle = screen.getByRole("button", { name: "Forecast evaluation" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(server.calls).toEqual([]);
  await open();
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  expect(server.calls.map(c => c.path)).toEqual(["/scores", ""]);
  fireEvent.click(toggle);
  expect(screen.queryByRole("heading", { name: /Declare forecasts/ })).toBeNull();
});

it("checks a named contract's outcome and never sends a result", async () => {
  const server = workstation("unlocked");
  render(<ForecastPanel />);
  await open();
  const list = screen.getByRole("list");
  expect(within(list).getAllByRole("listitem")).toHaveLength(7);
  expect(list.textContent).toContain("Settled YES");
  expect(list.textContent).toContain("Settled NO");
  expect(list.textContent).toContain("Void");
  expect(list.textContent).toContain("Skipped");
  // Only pending contracts can be checked.
  expect(screen.getAllByRole("button", { name: /^Check outcome for/ }).map(b => b.textContent))
    .toEqual(["Check outcome for PENDING", "Check outcome for SKIPPED"]);
  fireEvent.click(screen.getByRole("button", { name: "Check outcome for PENDING" }));
  const done = await screen.findByText(/^Checked PENDING/);
  expect(done.getAttribute("role")).toBe("status");
  expect(document.activeElement).toBe(done);
  expect(server.posts()).toEqual([["/observe", { provider: "kalshi", market_id: "PENDING" }]]);
});

it("locks only after a reviewed, explicit UTC boundary, and shows training scores with their sample", async () => {
  const server = workstation("unlocked");
  render(<ForecastPanel />);
  await open();
  fireEvent.change(screen.getByLabelText("Cutoff (UTC)"), { target: { value: "1970-01-01T00:17" } });
  fireEvent.change(screen.getByLabelText(/Embargo before the cutoff/), { target: { value: "0" } });
  const review = screen.getByRole("button", { name: "Review lock" });
  fireEvent.click(review);
  const confirm = screen.getByText(/^Lock the split at/);
  expect(confirm.textContent).toContain("1970-01-01T00:17:00Z with an embargo of 0 minutes");
  expect(confirm.textContent).toContain("permanent");
  expect(document.activeElement).toBe(confirm);
  expect(server.posts()).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(document.activeElement).toBe(review);
  fireEvent.click(review);
  fireEvent.click(screen.getByRole("button", { name: "Lock split permanently" }));
  const train = await screen.findByRole("region", { name: "Training scores" });
  expect(server.posts()).toEqual([["/split", { cutoff_ms: examples.scores_locked.cutoff_ms, embargo_ms: 0 }]]);
  expect(document.activeElement?.textContent).toMatch(/^Split locked/);
  const text = train.textContent ?? "";
  expect(text).toContain("Measured on 3 settled training forecasts");
  expect(text).toContain("2 have a market midpoint saved at the lock, from 2 event groups");
  expect(text).toContain("1 forecast has no midpoint, so it counts only in the all-forecast score");
  expect(text).toContain("Forecast Brier · all 3 forecasts0.09667");
  expect(text).toContain("Midpoint Brier · the same 2 forecasts0.2525");
  expect(text).toContain("Midpoint minus forecast · 2 pairs+0.1875");
  expect(text).toContain("2 event groups resampled 1,000 times+0.1125 to +0.2625");
  expect(text).toContain("does not show an edge");
  const calibration = within(train).getByRole("table", { name: /Calibration/ });
  expect(within(calibration).getAllByRole("row")).toHaveLength(11);
  // Single forecasts in a range are never shown as an observed YES share.
  expect(within(calibration).getAllByText("Too few to judge")).toHaveLength(3);
  const shares = within(calibration).getAllByRole("row").slice(1).map(row => row.lastElementChild?.textContent);
  expect(new Set(shares)).toEqual(new Set(["Unknown", "Too few to judge"]));
  const held = screen.getByText("Held back · test and excluded together").parentElement;
  expect(held?.textContent).toContain("4");
  expect(screen.queryByRole("region", { name: "Test scores" })).toBeNull();
  // While locked the list shows no outcome at all.
  expect(screen.getByRole("list").textContent).not.toMatch(/Settled|Void/);
  expect(screen.queryByRole("button", { name: /^Check outcome/ })).toBeNull();
});

it("reveals only the exact frozen digest the person confirmed, then shows the test sample without a one-group interval", async () => {
  const server = workstation("locked");
  render(<ForecastPanel />);
  await open();
  expect(screen.queryByRole("region", { name: "Test scores" })).toBeNull();
  const review = screen.getByRole("button", { name: "Review reveal" });
  fireEvent.click(review);
  const confirm = screen.getByText(/^Reveal the test set of frozen/);
  expect(confirm.textContent).toContain(examples.scores_locked.sha256);
  expect(document.activeElement).toBe(confirm);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(document.activeElement).toBe(review);
  expect(server.posts()).toEqual([]);
  fireEvent.click(review);
  fireEvent.click(screen.getByRole("button", { name: "Reveal test scores permanently" }));
  const test = await screen.findByRole("region", { name: "Test scores" });
  expect(server.posts()).toEqual([["/split", { reveal: examples.scores_locked.sha256 }]]);
  expect(test.textContent).toContain("Measured on 1 settled test forecast");
  expect(test.textContent).toContain("Not shown: needs two or more event groups with midpoints, and this sample has 1");
  expect(test.textContent).not.toMatch(/\d to [+−]?\d/);
  expect(screen.getByText("Excluded from scoring").parentElement?.textContent).toContain("3");
  expect(screen.getByText("Test forecasts").parentElement?.textContent).toContain("1");
});

it("shows nothing when a locked answer carries a held-back result", async () => {
  const leaks = {
    "test scores": { ...copy(examples.scores_locked), test: examples.scores_revealed.test },
    "test count": { ...copy(examples.scores_locked), counts: examples.scores_revealed.counts },
  };
  for (const scores of Object.values(leaks)) {
    workstation("locked", { scores: () => json(scores) });
    render(<ForecastPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
    expect((await screen.findByRole("alert")).textContent).toContain("did not match");
    expect(screen.queryByRole("region", { name: /scores/ })).toBeNull();
    expect(document.body.textContent).not.toContain("0.3025");
    cleanup();
  }
  // A list that shows held-back records, or a withheld record that carries a reading, is refused too.
  const withheld = copy(examples.list_locked);
  Object.assign(withheld.forecasts.find(row => row.market_id === "TEST-A")!, { target_yes: "1" });
  for (const list of [examples.list_unlocked, withheld]) {
    workstation("locked", { list: () => json(list) });
    render(<ForecastPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
    expect((await screen.findByRole("alert")).textContent).toContain("did not match");
    expect(screen.queryByText(/Settled/)).toBeNull();
    expect(screen.queryByRole("region", { name: "Training scores" })).toBeNull();
    cleanup();
  }
});

it("shows nothing for a malformed score, including a one-group interval or a return field", async () => {
  const train = examples.scores_locked.train;
  const broken = {
    "one-group interval": { ...train, clusters: 1, interval: ["-0.1", "0.2"] },
    "return field": { ...train, pnl: "9000.12" },
    "another seed": { ...train, seed: 5 },
    "counts that do not add up": { ...train, unmatched: 2 },
    "a mean outside its range": { ...train, deciles: train.deciles.map((d, i) => i === 3 ? { ...d, forecast: "0.5" } : d) },
  };
  for (const scores of Object.values(broken)) {
    workstation("locked", { scores: () => json({ ...examples.scores_locked, train: scores }) });
    render(<ForecastPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
    expect((await screen.findByRole("alert")).textContent).toContain("nothing is shown");
    expect(screen.queryByRole("region", { name: "Training scores" })).toBeNull();
    expect(document.body.textContent).not.toContain("9000");
    cleanup();
  }
});

it("never lets an answer from an earlier opening replace a newer one", async () => {
  let release: (response: Response) => void = () => {};
  let first = true;
  workstation("unlocked", {
    scores: () => {
      if (!first) return json(examples.scores_unlocked);
      first = false;
      return new Promise<Response>(resolve => { release = resolve; });
    },
  });
  render(<ForecastPanel />);
  const toggle = screen.getByRole("button", { name: "Forecast evaluation" });
  fireEvent.click(toggle);
  fireEvent.click(toggle);
  await open();
  release(json(examples.scores_locked));
  await settle();
  expect(screen.queryByRole("region", { name: "Training scores" })).toBeNull();
  expect(screen.getByRole("button", { name: "Review lock" })).toBeTruthy();
});

it("words each refusal itself and keeps what was shown when nothing changed", async () => {
  const cases: [Refusal, RegExp][] = [
    [examples.capture_busy, /^Another connection is using the capture archive\. Nothing was locked\. Try again in 1 second\.$/],
    [examples.capture_interrupted, /unfinished\. Nothing was locked\. The next capture pass clears it\. Then lock again\.$/],
    [examples.capture_unavailable, /Moving it aside would lock with no midpoints\.$/],
    [examples.holdout_unavailable, /^Nothing was locked\. A split may already be locked/],
  ];
  for (const [answer, words] of cases) {
    const server = workstation("unlocked", { lock: () => refuse(answer) });
    render(<ForecastPanel />);
    await open();
    fireEvent.change(screen.getByLabelText("Cutoff (UTC)"), { target: { value: "1970-01-01T00:17" } });
    fireEvent.click(screen.getByRole("button", { name: "Review lock" }));
    fireEvent.click(screen.getByRole("button", { name: "Lock split permanently" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(words);
    expect(document.activeElement).toBe(alert);
    for (const text of SERVER_TEXT) expect(alert.textContent).not.toContain(text);
    expect(screen.getByRole("button", { name: "Review lock" })).toBeTruthy();
    expect(server.posts()).toHaveLength(1);
    cleanup();
  }
});

it("shows no forecasts when the records cannot be read, in its own words", async () => {
  for (const key of ["scores", "list"]) {
    workstation("revealed", { [key]: () => refuse(examples[`${key}_unavailable` as "list_unavailable"]) });
    render(<ForecastPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Forecast evaluation" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/^The local forecast records could not be read, so no forecasts or scores are shown\./);
    expect(screen.queryByRole("heading", { name: /Declare forecasts/ })).toBeNull();
    cleanup();
  }
});

it("treats a lock it cannot confirm as unknown and shows nothing until a refresh", async () => {
  const answers: Record<string, () => Response | Promise<Response>> = {
    "no answer": () => Promise.reject(new TypeError("Failed to fetch")),
    "another boundary": () => json(examples.lock),
  };
  for (const [name, lock] of Object.entries(answers)) {
    const scores = name === "another boundary" ? { ...examples.scores_locked, cutoff_ms: examples.scores_locked.cutoff_ms + 60_000 } : null;
    let locked = false;
    workstation("unlocked", {
      lock: () => { locked = true; return lock(); },
      scores: () => json(locked && scores ? scores : examples.scores_unlocked),
    });
    render(<ForecastPanel />);
    await open();
    fireEvent.change(screen.getByLabelText("Cutoff (UTC)"), { target: { value: "1970-01-01T00:17" } });
    fireEvent.click(screen.getByRole("button", { name: "Review lock" }));
    fireEvent.click(screen.getByRole("button", { name: "Lock split permanently" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(name === "no answer" ? /unknown whether anything changed/ : /did not match this request/);
    expect(screen.queryByRole("heading", { name: /Declare forecasts/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Refresh forecasts" })).toBeTruthy();
    cleanup();
  }
});

it("refuses a reveal answer for another digest", async () => {
  workstation("locked", { reveal: () => json({ ...examples.reveal, sha256: "0".repeat(64) }) });
  render(<ForecastPanel />);
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Review reveal" }));
  fireEvent.click(screen.getByRole("button", { name: "Reveal test scores permanently" }));
  expect((await screen.findByRole("alert")).textContent).toContain("did not match this request");
  expect(screen.queryByRole("region", { name: "Test scores" })).toBeNull();
});

type Change = "check" | "lock" | "reveal";
const CHANGES: Record<Change, { start: State; done: RegExp; again: RegExp }> = {
  check: { start: "unlocked", done: /^Checked PENDING/, again: /^Check outcome for/ },
  lock: { start: "unlocked", done: /^Split locked/, again: /lock/i },
  reveal: { start: "locked", done: /^Test set revealed/, again: /reveal/i },
};

async function change(kind: Change) {
  if (kind === "check") fireEvent.click(screen.getByRole("button", { name: "Check outcome for PENDING" }));
  if (kind === "lock") {
    fireEvent.change(screen.getByLabelText("Cutoff (UTC)"), { target: { value: "1970-01-01T00:17" } });
    fireEvent.click(screen.getByRole("button", { name: "Review lock" }));
    fireEvent.click(screen.getByRole("button", { name: "Lock split permanently" }));
  }
  if (kind === "reveal") {
    fireEvent.click(screen.getByRole("button", { name: "Review reveal" }));
    fireEvent.click(screen.getByRole("button", { name: "Reveal test scores permanently" }));
  }
}

it.each([
  ...(["check", "lock", "reveal"] as const).flatMap(kind => [[kind, "unreadable"], [kind, "unanswered"]] as const),
])("says an accepted %s happened when the forecasts are %s afterwards, and never offers it again from stale state",
  async (kind, reread) => {
    let changed = false;
    const after = () => reread === "unreadable" ? refuse(examples.scores_unavailable) : Promise.reject(new TypeError("Failed to fetch"));
    const accepted = { check: json(examples.checked), lock: json(examples.lock), reveal: json(examples.reveal) }[kind];
    const server = workstation(CHANGES[kind].start, {
      [kind === "check" ? "observe" : kind]: () => { changed = true; return accepted; },
      scores: () => changed ? after() : json(examples[`scores_${CHANGES[kind].start}`]),
      list: () => changed ? after() : json(examples[`list_${CHANGES[kind].start}`]),
    });
    render(<ForecastPanel />);
    await open();
    await change(kind);
    const done = await screen.findByText(CHANGES[kind].done);
    expect(done.getAttribute("role")).toBe("status");
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toMatch(reread === "unreadable"
      ? /^Reading the forecasts again failed\. The local forecast records could not be read, so no forecasts or scores are shown\./
      : /^Reading the forecasts again failed\. The workstation did not answer\./);
    expect(alert.textContent).not.toMatch(/Nothing was|unknown whether anything changed/);
    expect(screen.queryAllByRole("button", { name: CHANGES[kind].again })).toEqual([]);
    expect(screen.queryByRole("heading", { name: /Declare forecasts/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Refresh forecasts" })).toBeTruthy();
    expect(server.posts()).toHaveLength(1);
  });

it("words every refusal an outcome check can get, and keeps the list when nothing was recorded", async () => {
  const cases: [Refusal, RegExp][] = [
    [examples.check_offline, /^Outcome checks need public provider data\. Offline sample mode is on, so nothing was read or recorded\.$/],
    [examples.check_not_found, /^The provider did not find this market\. Nothing was recorded\.$/],
    [examples.check_rate_limited, /^The provider is busy\. Nothing was recorded\. Try again in 7 seconds\.$/],
    [examples.check_unavailable, /^The provider could not be reached\. Nothing was recorded\. Try again later\.$/],
    [examples.check_unknown, /^The workstation refused this reading, so nothing was recorded\. Refresh the list, then check again\.$/],
  ];
  for (const [answer, words] of cases) {
    const server = workstation("unlocked", { observe: () => refuse(answer) });
    render(<ForecastPanel />);
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Check outcome for PENDING" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(words);
    expect(alert.textContent).not.toContain((answer.body as { error: { message: string } }).error.message);
    expect(document.activeElement).toBe(alert);
    expect(screen.getByRole("button", { name: "Check outcome for PENDING" })).toBeTruthy();
    expect(server.posts()).toHaveLength(1);
    cleanup();
  }
});

it("treats a refusal it cannot place as an unknown outcome and shows nothing until a refresh", async () => {
  workstation("unlocked", { lock: () => new Response("Internal Server Error", { status: 500 }) });
  render(<ForecastPanel />);
  await open();
  await change("lock");
  expect((await screen.findByRole("alert")).textContent).toMatch(/so it is unknown whether anything changed\. Refresh to check\.$/);
  expect(screen.queryByRole("button", { name: /lock/i })).toBeNull();
  expect(screen.queryByRole("heading", { name: /Declare forecasts/ })).toBeNull();
});

it("shows the times that set the boundary in UTC and makes a zone mix-up visible before the lock", async () => {
  workstation("unlocked");
  render(<ForecastPanel />);
  await open();
  const rows = examples.list_unlocked.forecasts;
  const iso = (ms: number) => new Date(ms).toISOString().replace(".000Z", "Z");
  expect(screen.getByText(/^Declared forecasts/).textContent).toBe(`Declared forecasts (${rows.length}) · times in UTC`);
  const list = screen.getByRole("list").textContent ?? "";
  for (const row of rows) {
    expect(list).toContain(`declared ${iso(row.declared_ms)}`);
    expect(list).not.toContain(plainTime(row.declared_ms).text);
  }
  fireEvent.change(screen.getByLabelText("Cutoff (UTC)"), { target: { value: "1970-01-01T00:17" } });
  fireEvent.click(screen.getByRole("button", { name: "Review lock" }));
  const cutoff = examples.scores_locked.cutoff_ms;
  const before = rows.filter(row => row.declared_ms < cutoff).length;
  expect(before).toBeGreaterThan(0);
  expect(before).toBeLessThan(rows.length);
  const confirm = screen.getByText(/^Lock the split at/).textContent;
  expect(confirm).toContain(`That cutoff is ${plainTime(cutoff).text} in this browser's time zone.`);
  expect(confirm).toContain(`Of the ${rows.length} declared forecasts listed, ${before} were declared before it`
    + ` and ${rows.length - before} at or after it.`);
});

it("shows a locked boundary in UTC and an embargo in exact units", async () => {
  for (const [embargo, words] of [[7, "7 milliseconds"], [90_000, "90 seconds"], [120_000, "2 minutes"]] as const) {
    workstation("locked", { scores: () => json({ ...examples.scores_locked, embargo_ms: embargo }) });
    render(<ForecastPanel />);
    await open();
    expect(screen.getByText("Embargo").parentElement?.textContent).toBe("Embargo" + words);
    expect(screen.getByText("Cutoff (UTC)").parentElement?.textContent)
      .toBe("Cutoff (UTC)" + new Date(examples.scores_locked.cutoff_ms).toISOString().replace(".000Z", "Z"));
    cleanup();
  }
});

it("moves focus in the same commit that shows a result, a confirmation or a refusal", async () => {
  workstation("unlocked", { lock: () => refuse(examples.capture_busy) });
  // Each commit's DOM and focus, read before any passive effect can run.
  const commits: { shown: string[]; active: string }[] = [];
  const watched = [/^Checked PENDING/, /^Lock the split at/, /^Another connection is using/];
  render(<Profiler id="forecast" onRender={() => {
    const texts = [...document.querySelectorAll("p")].map(p => p.textContent ?? "");
    commits.push({
      shown: watched.filter(match => texts.some(text => match.test(text))).map(String),
      active: document.activeElement?.textContent ?? "",
    });
  }}><ForecastPanel /></Profiler>);
  await open();
  fireEvent.click(screen.getByRole("button", { name: "Check outcome for PENDING" }));
  await screen.findByText(/^Checked PENDING/);
  fireEvent.change(screen.getByLabelText("Cutoff (UTC)"), { target: { value: "1970-01-01T00:17" } });
  fireEvent.click(screen.getByRole("button", { name: "Review lock" }));
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  fireEvent.click(screen.getByRole("button", { name: "Review lock" }));
  fireEvent.click(screen.getByRole("button", { name: "Lock split permanently" }));
  await screen.findByRole("alert");
  for (const match of watched) {
    const first = commits.find(commit => commit.shown.includes(String(match)));
    expect(first?.active).toMatch(match);
  }
  const confirmed = commits.findIndex(commit => commit.shown.includes(String(watched[1])));
  const cancelled = commits.slice(confirmed).find(commit => !commit.shown.includes(String(watched[1])));
  expect(cancelled?.active).toBe("Review lock");
});
