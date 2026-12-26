import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { JointPaper } from "./JointPaper";
// The workstation's own answers for the documented joint pack, pinned by tests/test_joint_panel_examples.py.
import examples from "./jointExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const ROUTE = "/api/v1/prediction-joint/";
const REVISION = examples.inspect.revision_id;
type Route = "inspect" | "import" | "replay";
type Call = { url: string; init: RequestInit };
type Answer = () => Response | Promise<Response>;
type Recorded = { status: number; body: unknown };

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const replay = (recorded: Recorded) => json(recorded.body, recorded.status);
/** The workstation's own refusal texts. The panel uses its own words. */
const SERVER_TEXT = ["Choose a joint pack of", "This pack is not the revision", "This revision is not saved",
  "If this answer stays the same", "Check the event",
  "Supply exactly one", "The local holdout locks", "The submitted data is too large", "Check the market, strategy",
  "csrf required", "session required"];

/** Answers each route in turn from its own queue, the documented example by default. The last answer repeats. */
function workstation(answers: Partial<Record<Route, Answer[]>> = {}) {
  const queues: Record<Route, Answer[]> = {
    inspect: [() => json(examples.inspect)],
    import: [() => json(examples.saved)],
    replay: [() => json(examples.replay)],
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

const file = (contents: BlobPart, name = "pack.json") => new File([contents], name, { type: "application/json" });
/** Lets a chosen file be read, so its request is in flight. */
const flush = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
const toggle = () => screen.getByRole("button", { name: "Joint BTC paper experiment" });
const panel = () => screen.getByRole("region", { name: "Joint BTC paper experiment" });
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const choose = (label: string, chosen: File) => fireEvent.change(screen.getByLabelText(label), { target: { files: [chosen] } });
const PACK = "Joint pack file";
const INPUTS = "Event recording and spot history";

async function inspected(text = '{"pack": "text"}') {
  fireEvent.click(toggle());
  choose(PACK, file(text));
  fireEvent.click(button("Inspect pack"));
  return screen.findByRole("region", { name: "Review · example" });
}

async function saved(text?: string) {
  await inspected(text);
  fireEvent.click(button("Save as draft"));
  return screen.findByText(/^Saved as a draft/);
}

async function replayed(text = '{"recording": {}, "spot": {}}') {
  await saved();
  choose(INPUTS, file(text, "inputs.json"));
  fireEvent.click(button("Replay decision"));
  return screen.findByRole("region", { name: /^Paper decision · / });
}

/** The value beside a term in a list of facts. */
function fact(region: HTMLElement, term: string) {
  return within(region).getByText(term).parentElement?.querySelector("dd")?.textContent;
}

it("sends nothing until a chosen pack is inspected, sends the file's own text, and forgets it when closed", async () => {
  const calls = workstation();
  render(<JointPaper />);
  expect(toggle().getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByLabelText(PACK)).toBeNull();
  fireEvent.click(toggle());
  expect(toggle().getAttribute("aria-expanded")).toBe("true");
  expect(button("Inspect pack").disabled).toBe(true);
  // A byte-order mark and a repeated key. The text goes as it is, so the workstation refuses the repeated key itself.
  const text = '{"id": "one", "id": "two"}';
  choose(PACK, file(new Uint8Array([0xef, 0xbb, 0xbf, ...new TextEncoder().encode(text)])));
  expect(screen.getByText("Chosen pack: pack.json")).toBeTruthy();
  expect(calls).toEqual([]);
  fireEvent.click(button("Inspect pack"));
  const review = await screen.findByRole("region", { name: "Review · example" });
  expect(calls).toHaveLength(1);
  const [{ url, init }] = calls;
  expect(url).toBe(ROUTE + "inspect");
  expect(init.body).toBe('{"pack":' + text + "}");
  expect(init).toMatchObject({ method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error" });
  const headers = new Headers(init.headers);
  expect(headers.get("X-Krellbot-CSRF")).toBe("csrf");
  expect(headers.get("Content-Type")).toBe("application/json");
  expect(document.activeElement).toBe(within(review).getByRole("heading", { level: 3 }));
  expect(fact(review, "Contract")).toBe("Kalshi · KXBTC-TEST");
  expect(fact(review, "YES if the reference is")).toBe("above 100 USD at 2026-12-03 00:00:01.800 UTC");
  expect(fact(review, "Settlement reference")).toBe("Synthetic BTC/USD test index");
  expect(fact(review, "Spot proxy")).toBe("kraken BTCUSD · 1h bars");
  expect(fact(review, "Prior YES probability")).toBe("0.50");
  expect(fact(review, "Maximum loss")).toBe("4.20");
  expect(fact(review, "Source time")).toBe("2026-12-03 00:00:00.100 UTC");
  expect(fact(review, "Decision time")).toBe("2026-12-03 00:00:00.101 UTC");
  expect(fact(review, "Rules digest")).toBe(examples.inspect.rules_digest);
  expect(fact(review, "Revision SHA-256")).toBe(REVISION);
  expect(review.textContent).toContain("Check the contract's written settlement source");
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: "Review · example" })).toBeNull();
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: "Review · example" })).toBeNull();
  expect(button("Inspect pack").disabled).toBe(true);
  expect(calls).toHaveLength(1);
});

it("shows the review of a pack decided at its cutoff, which lint allows", async () => {
  const atCutoff = { ...examples.inspect, decision_ms: examples.inspect.cutoff_ms };
  workstation({ inspect: [() => json(atCutoff)] });
  render(<JointPaper />);
  const review = await inspected();
  expect(fact(review, "Decision time")).toBe("2026-12-03 00:00:01.800 UTC");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("saves the exact text that was inspected and offers no way to arm the draft", async () => {
  const calls = workstation();
  render(<JointPaper />);
  const note = await saved('{"pack": "as inspected"}');
  expect(calls.map(call => call.url)).toEqual([ROUTE + "inspect", ROUTE + "import"]);
  expect(calls[1].init.body).toBe('{"revision_id":"' + REVISION + '","pack":{"pack": "as inspected"}}');
  expect(note.textContent).toBe("Saved as a draft. A joint pack never arms.");
  expect(document.activeElement).toBe(note);
  // Nothing in the panel arms, deploys or opens a run: no link, and no button but these.
  expect(within(panel()).queryAllByRole("link")).toEqual([]);
  expect(within(panel()).getAllByRole("button").map(control => control.textContent))
    .toEqual(["Joint BTC paper experiment", "Inspect pack", "Replay decision"]);
});

it("says that a revision already validated keeps that state", async () => {
  workstation({ import: [() => json(examples.validated)] });
  render(<JointPaper />);
  await inspected();
  fireEvent.click(button("Save as draft"));
  expect((await screen.findByText(/already saved and validated/)).textContent)
    .toBe("This revision was already saved and validated. It keeps that state, and a joint pack never arms.");
});

it("replays the saved revision on the inputs file's own text and shows the receipt", async () => {
  const calls = workstation();
  render(<JointPaper />);
  const result = await replayed('{"recording": {}, "spot": {}, "spot": 1}');
  expect(calls.map(call => call.url)).toEqual(["inspect", "import", "replay"].map(route => ROUTE + route));
  expect(calls[2].init.body).toBe('{"revision_id":"' + REVISION + '","inputs":{"recording": {}, "spot": {}, "spot": 1}}');
  const heading = within(result).getByRole("heading", { level: 3 });
  expect(heading.textContent).toBe("Paper decision · simulated");
  expect(document.activeElement).toBe(heading);
  expect(fact(result, "Blended YES probability")).toBe("0.55");
  expect(fact(result, "Paper execution")).toBe("simulated");
  expect(within(result).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    "waiting · 2026-12-03 00:00:00.101 UTCCash 4.2 · Fees 0 · Payout 0",
    "filled · 2026-12-03 00:00:01.000 UTCCash 3.165 · Fees 0.035 · Payout 0buy yes 2 at 0.5 · fee 0.035",
    "settled · 2026-12-03 00:00:02.000 UTCCash 5.165 · Fees 0.035 · Payout 2",
  ]);
  expect(fact(result, "Receipt")).toBe(examples.replay.receipt_sha256);
  expect(fact(result, "Paper ledger")).toBe(examples.replay.paper.ledger_sha256);
  expect(result.textContent).not.toContain("Not judged");
  expect(result.textContent).toContain("not a score or market performance");
});

it.each([
  ["skipped", "Paper decision · skipped", "skipped · no available close", "None"],
  ["blocked", "Paper decision · blocked", "blocked · holdout overlap", "None"],
  ["too_late", "Paper decision · simulated", "too late · outcome known", "0.55"],
] as const)("shows a %s decision with the study's label and never as a judged result", async (key, title, label, probability) => {
  // A decision made after the outcome was shown is a pack revision of its own, so it is inspected and saved as one.
  workstation({
    ...key === "too_late" && { inspect: [() => json(examples.too_late_inspect)], import: [() => json(examples.too_late_saved)] },
    replay: [() => json(examples[key])],
  });
  render(<JointPaper />);
  const result = await replayed();
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe(title);
  expect(result.textContent).toContain(`Not judged by the study: ${label}.`);
  expect(fact(result, "Blended YES probability")).toBe(probability);
  // A decision that never ran has no steps. One too late to judge still shows the run it would have had.
  expect(within(result).queryAllByRole("listitem")).toHaveLength(key === "too_late" ? 3 : 0);
});

it("clears the receipt when other inputs are chosen and every step when another pack is chosen", async () => {
  workstation();
  render(<JointPaper />);
  await replayed();
  choose(INPUTS, file("{}", "other.json"));
  expect(screen.queryByRole("region", { name: /^Paper decision/ })).toBeNull();
  expect(screen.getByText("Chosen inputs: other.json")).toBeTruthy();
  expect(screen.getByText(/^Saved as a draft/)).toBeTruthy();
  choose(PACK, file("{}", "other-pack.json"));
  expect(screen.queryByRole("region", { name: "Review · example" })).toBeNull();
  expect(screen.queryByLabelText(INPUTS)).toBeNull();
  expect(screen.queryByRole("button", { name: "Save as draft" })).toBeNull();
  expect(button("Inspect pack").disabled).toBe(false);
});

it("sends one request at a time and drops an answer that arrives after another file is chosen", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const calls = workstation({ replay: [async () => { await held; return json(examples.replay); }] });
  render(<JointPaper />);
  await saved();
  choose(INPUTS, file("{}", "inputs.json"));
  fireEvent.click(button("Replay decision"));
  await flush();
  expect(screen.getByRole("status").textContent).toBe("Replaying the decision…");
  // A busy button stays focusable and sends nothing more.
  expect(button("Replay decision").getAttribute("aria-disabled")).toBe("true");
  expect(button("Replay decision").disabled).toBe(false);
  fireEvent.click(button("Replay decision"));
  await flush();
  expect(calls.filter(call => call.url === ROUTE + "replay")).toHaveLength(1);
  choose(INPUTS, file("{}", "newer.json"));
  release();
  await flush();
  expect(screen.queryByRole("region", { name: /^Paper decision/ })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(button("Replay decision").getAttribute("aria-disabled")).toBeNull();
});

it("drops an answer that arrives after the panel is closed", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  workstation({ inspect: [async () => { await held; return json(examples.inspect); }] });
  render(<JointPaper />);
  fireEvent.click(toggle());
  choose(PACK, file("{}"));
  fireEvent.click(button("Inspect pack"));
  await flush();
  fireEvent.click(toggle());
  release();
  await flush();
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: "Review · example" })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
});

it("refuses a file that is not UTF-8, is empty or is too large without sending it", async () => {
  const calls = workstation();
  render(<JointPaper />);
  fireEvent.click(toggle());
  choose(PACK, file(new Uint8Array([0x7b, 0xff, 0x7d])));
  fireEvent.click(button("Inspect pack"));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe("This file is not UTF-8 text. Choose a JSON file.");
  expect(document.activeElement).toBe(alert);
  for (const chosen of [file(""), file(new Uint8Array(64 * 1024 + 1))]) {
    choose(PACK, chosen);
    expect(screen.getByRole("alert").textContent).toBe("Choose a joint pack file between 1 byte and 64 KiB.");
    expect(button("Inspect pack").disabled).toBe(true);
  }
  choose(PACK, file(new Uint8Array(64 * 1024).fill(0x20)));
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(button("Inspect pack"));
  await screen.findByRole("region", { name: "Review · example" });
  fireEvent.click(button("Save as draft"));
  await screen.findByText(/^Saved as a draft/);
  choose(INPUTS, file(new Uint8Array(2 * 1024 * 1024 + 1), "inputs.json"));
  expect(screen.getByRole("alert").textContent).toBe("Choose an inputs file between 1 byte and 2 MiB.");
  expect(button("Replay decision").disabled).toBe(true);
  expect(calls.map(call => call.url)).toEqual([ROUTE + "inspect", ROUTE + "import"]);
});

it("asks for the file again when the browser can no longer read it", async () => {
  const calls = workstation();
  render(<JointPaper />);
  fireEvent.click(toggle());
  const moved = file("{}");
  Object.defineProperty(moved, "arrayBuffer", { value: () => Promise.reject(new DOMException("moved", "NotReadableError")) });
  choose(PACK, moved);
  fireEvent.click(button("Inspect pack"));
  expect((await screen.findByRole("alert")).textContent).toContain("Choose it again.");
  expect(button("Inspect pack").disabled).toBe(true);
  expect(calls).toEqual([]);
});

const SAVE_DAMAGED = "The copy of this revision in your strategy drafts is damaged or incomplete, and saving again cannot replace it. If Save as draft still says this a moment later, move <revision SHA-256>.json out of the drafts folder in your Krellbot home, then save it again as a new draft.";
const REPLAY_UNAVAILABLE = "The workstation could not read its forecast records, holdout locks or draft files, so nothing was replayed. Try again shortly.";
const REPLAY_DAMAGED = "The saved copy of this revision in your strategy drafts is damaged or incomplete, so nothing was replayed, and saving again cannot replace it. Move <revision SHA-256>.json out of the drafts folder in your Krellbot home, then save it again as a new draft.";

const REFUSALS: [string, Route, Answer, string][] = [
  ["a pack over the limit", "inspect", () => json({ error: { code: "payload_too_large", message: "The submitted data is too large." } }, 413),
    "This file is larger than 64 KiB, the most the workstation reads of a pack."],
  ["repeated keys or invalid JSON", "inspect", () => json({ error: { code: "invalid_request", message: "Check the market, strategy and request fields." } }, 400),
    "The workstation could not read this file as one JSON object in UTF-8 with no repeated keys."],
  ["a pack that fails lint", "inspect", () => json({ error: { code: "invalid_joint_pack", message: "Choose a joint pack of at most 64 KiB that passes lint." } }, 400),
    "The workstation refused this pack. Choose a joint pack 3 file that passes lint."],
  ["a read-only Tailscale session", "inspect", () => json({ code: "remote_read_only", message: "Change this in Settings" }, 403),
    "This Tailscale session is read-only, so it cannot run this experiment. Use a local session on this computer."],
  ["a missing session", "inspect", () => json({ detail: "session required" }, 403),
    "This page's session has ended. Reload the page, then try again."],
  ["a forgotten Tailscale login", "inspect", () => json({ detail: "login required" }, 401),
    "This page's session has ended. Reload the page and log in again."],
  ["a pack that is not the inspected revision", "import", () => replay(examples.pack_changed),
    "The pack is not the revision that was inspected. Inspect it again."],
  ["a damaged saved copy on Save", "import", () => replay(examples.damaged), SAVE_DAMAGED],
  ["a revision that is not saved any more on Replay", "replay", () => replay(examples.not_saved),
    "This revision is no longer saved in your strategy drafts, so nothing was replayed. Save it as a draft again, then replay."],
  ["a damaged saved copy on Replay", "replay", () => replay(examples.damaged), REPLAY_DAMAGED],
  // Save never answers this, and the words for Replay would say nothing was replayed.
  ["a not-saved answer to Save", "import", () => replay(examples.not_saved), "The workstation could not finish this request. Try again."],
  ["inputs that do not fit the pack", "replay", () => replay(examples.invalid_inputs),
    "The workstation could not replay these inputs. The file must hold exactly one event recording and one spot history, both for the contract and spot feed this pack names."],
  ["unreadable holdout locks", "replay", () => replay(examples.unavailable), REPLAY_UNAVAILABLE],
  ["unreadable draft files on Replay", "replay", () => replay(examples.files_unavailable), REPLAY_UNAVAILABLE],
  // A file may be left, and Save reads no forecast records or holdout locks.
  ["unreadable draft files on Save", "import", () => replay(examples.files_unavailable),
    "The workstation could not read or write this revision's draft files, so it could not confirm the draft is saved. Try again shortly."],
  // Inspect reads no files, so neither the words for Save nor those for Replay fit.
  ["a 503 answer to Inspect", "inspect", () => replay(examples.files_unavailable), "The workstation could not finish this request. Try again."],
  ["inputs over the limit", "replay", () => json({ error: { code: "payload_too_large", message: "The submitted data is too large." } }, 413),
    "This file is larger than 2 MiB, the most the workstation reads of the inputs."],
  ["no answer", "replay", () => Promise.reject(new TypeError("Failed to fetch")),
    "The file could not be sent or the workstation did not answer. Try again."],
];

it.each(REFUSALS)("answers %s in the page's own words and shows nothing the workstation said", async (_, route, answer, text) => {
  workstation({ [route]: [answer] });
  render(<JointPaper />);
  if (route === "inspect") {
    fireEvent.click(toggle());
    choose(PACK, file("{}"));
    fireEvent.click(button("Inspect pack"));
  } else if (route === "import") {
    await inspected();
    fireEvent.click(button("Save as draft"));
  } else {
    await saved();
    choose(INPUTS, file("{}", "inputs.json"));
    fireEvent.click(button("Replay decision"));
  }
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe(text);
  expect(document.activeElement).toBe(alert);
  const shown = panel().textContent ?? "";
  for (const words of SERVER_TEXT) expect(shown).not.toContain(words);
  expect(screen.queryByRole("region", { name: /^Paper decision/ })).toBeNull();
});

const MISMATCHED: [string, Route, unknown][] = [
  ["a review with a field it does not expect", "inspect", { ...examples.inspect, verdict: "edge" }],
  ["a review of an unknown provider", "inspect", { ...examples.inspect, provider: "elsewhere" }],
  ["a draft of another revision", "import", { ...examples.saved, revision_id: "0".repeat(64) }],
  ["a draft in a state that can arm", "import", { ...examples.saved, state: "deployed" }],
  ["a receipt of another revision", "replay", { ...examples.replay, pack_sha256: "0".repeat(64) }],
  ["a receipt that judges the blend", "replay", { ...examples.replay, effect: "helped" }],
  ["a receipt in another format", "replay", { ...examples.replay, format: "krellbot.joint-paper.v2" }],
  ["a run without steps", "replay", { ...examples.replay, paper: { ...examples.replay.paper, sequence: [] } }],
  ["a skip with steps", "replay", { ...examples.skipped, paper: { ...examples.skipped.paper, sequence: examples.replay.paper.sequence } }],
  ["a blocked label on a paper run", "replay", { ...examples.replay, label: { effect: "blocked", reason: "holdout_overlap" } }],
];

it.each(MISMATCHED)("shows nothing from %s", async (_, route, body) => {
  workstation({ [route]: [() => json(body)] });
  render(<JointPaper />);
  if (route === "inspect") {
    fireEvent.click(toggle());
    choose(PACK, file("{}"));
    fireEvent.click(button("Inspect pack"));
  } else if (route === "import") {
    await inspected();
    fireEvent.click(button("Save as draft"));
  } else {
    await saved();
    choose(INPUTS, file("{}", "inputs.json"));
    fireEvent.click(button("Replay decision"));
  }
  expect((await screen.findByRole("alert")).textContent).toBe("The answer did not match this request, so nothing is shown. Try again.");
  expect(screen.queryByRole("region", { name: /^Paper decision/ })).toBeNull();
  if (route === "inspect") expect(screen.queryByRole("region", { name: "Review · example" })).toBeNull();
  if (route === "import") expect(screen.queryByText(/^Saved as a draft/)).toBeNull();
});

it.each([
  ["is not saved any more", examples.not_saved],
  ["has a damaged saved copy", examples.damaged],
] as const)("offers Save as draft again when Replay finds the revision %s", async (_, refusal) => {
  const calls = workstation({ replay: [() => replay(refusal), () => json(examples.replay)] });
  render(<JointPaper />);
  await saved();
  choose(INPUTS, file("{}", "inputs.json"));
  fireEvent.click(button("Replay decision"));
  await screen.findByRole("alert");
  fireEvent.click(button("Save as draft"));
  await screen.findByText(/^Saved as a draft/);
  // The chosen inputs stay, so the decision can be replayed at once.
  expect(screen.getByText("Chosen inputs: inputs.json")).toBeTruthy();
  fireEvent.click(button("Replay decision"));
  await screen.findByRole("region", { name: "Paper decision · simulated" });
  expect(calls.map(call => call.url.slice(ROUTE.length))).toEqual(["inspect", "import", "replay", "import", "replay"]);
});
