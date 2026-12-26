import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StudyPanel } from "./StudyPanel";
// The workstation's own answers for the documented three cases, pinned by tests/test_study_workstation.py.
import examples from "./studyExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const ROUTE = "/api/v1/prediction-study/";
type Route = "export" | "inspect" | "verify" | "rerun";
type Call = { url: string; init: RequestInit };
type Answer = () => Response | Promise<Response>;
type Recorded = { status: number; body: unknown };

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const replay = (recorded: Recorded) => json(recorded.body, recorded.status);
/** What the study file made in a home that blocks its first decision claims. */
const { status, count, study_sha256, inputs, blocked } = examples.created_blocked;
const BLOCKED_CLAIMS = { status, count, study_sha256, inputs, blocked };
/** The workstation's own words and the library's. The panel uses its own. */
const SERVER_TEXT = ["Choose a study file of at most", "does not match its own digest.", "Check the cases:",
  "Another study request is still running.", "The study upload stopped", "Temporary storage for this study",
  "The local forecast records", "The local holdout locks", "Krellbot cannot read the holdout lock file",
  "The submitted data is too large", "Send one JSON object", "csrf required", "session required", "Change this in Settings"];

/** Answers each route in turn from its own queue, the documented example by default. The last answer repeats. */
function workstation(answers: Partial<Record<Route, Answer[]>> = {}) {
  const queues: Record<Route, Answer[]> = {
    export: [() => json(examples.created)],
    inspect: [() => json(examples.inspected)],
    verify: [() => json(examples.verified)],
    rerun: [() => json(examples.reproduced)],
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
const choose = (label: string, chosen: File) => fireEvent.change(screen.getByLabelText(label), { target: { files: [chosen] } });
const region = (name: string | RegExp) => screen.findByRole("region", { name });
const CASES = "Cases file";
const STUDY = "Study file";
const CASES_TEXT = '[{"recording": "the cases as they are"}]';
const STUDY_TEXT = '{"format": "the study file as it is"}';

async function inspected(text = STUDY_TEXT, chosen = file(text, "study.json")) {
  fireEvent.click(toggle());
  choose(STUDY, chosen);
  fireEvent.click(button("Inspect study file"));
  return region(/^Unverified study file · /);
}

async function verified() {
  await inspected();
  choose(CASES, file(CASES_TEXT));
  fireEvent.click(button("Verify every decision"));
  return region(/^(Verified|Not verified|Not checked) · /);
}

async function replayed(index = 0) {
  await inspected();
  choose(CASES, file(CASES_TEXT));
  fireEvent.change(screen.getByLabelText("Decision to replay"), { target: { value: String(index) } });
  fireEvent.click(button("Replay this decision"));
  return region(new RegExp(`^Decision ${index + 1} · `));
}

/** The value beside a term in a list of facts. */
function fact(place: HTMLElement, term: string) {
  return within(place).getByText(term).parentElement?.querySelector("dd")?.textContent;
}

/** Every field a mismatch lists: where it is, the study file's value and this home's. */
function differences(place: HTMLElement) {
  const list = place.querySelector(".study-panel-differences");
  return [...list?.querySelectorAll(":scope > div") ?? []].map(row =>
    [...row.children].map(cell => cell.textContent));
}

it("sends nothing until a button is pressed, sends the cases file's own text, and offers the new study file", async () => {
  const calls = workstation();
  render(<StudyPanel />);
  expect(toggle().getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByLabelText(CASES)).toBeNull();
  fireEvent.click(toggle());
  expect(button("Create study file").disabled).toBe(true);
  // Windows line endings and all: the text goes as a JSON string, and the workstation reads it as it is.
  const text = '[{"recording": "one"},\r\n {"recording": "two"}]';
  choose(CASES, file(text));
  expect(screen.getByText("Chosen cases: cases.json")).toBeTruthy();
  expect(calls).toEqual([]);
  fireEvent.click(button("Create study file"));
  const made = await region("Study file made · 3 decisions");
  expect(calls).toHaveLength(1);
  const [{ url, init }] = calls;
  expect(url).toBe(ROUTE + "export");
  expect(init.body).toBe(JSON.stringify({ cases: text }));
  expect(init).toMatchObject({ method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error" });
  const headers = new Headers(init.headers);
  expect(headers.get("X-Krellbot-CSRF")).toBe("csrf");
  expect(headers.get("Content-Type")).toBe("application/json");
  expect(document.activeElement).toBe(within(made).getByRole("heading", { level: 3 }));
  expect(fact(made, "Decisions")).toBe("3");
  expect(fact(made, "Blocked in this home")).toBe("None");
  expect(fact(made, "Study SHA-256")).toBe(examples.created.study_sha256);
  expect(made.textContent).toContain("no recording, spot row, pack, market name or path");

  const blobs: Blob[] = [];
  const revoked: string[] = [];
  const original = { create: URL.createObjectURL, revoke: URL.revokeObjectURL };
  URL.createObjectURL = ((blob: Blob) => { blobs.push(blob); return "blob:study"; }) as typeof URL.createObjectURL;
  URL.revokeObjectURL = ((url: string) => { revoked.push(url); }) as typeof URL.revokeObjectURL;
  const links: string[][] = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    links.push([this.href, this.download]);
  });
  try {
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    fireEvent.click(within(made).getByRole("button", { name: "Download study file" }));
    vi.runAllTimers();
  } finally {
    vi.useRealTimers();
    URL.createObjectURL = original.create;
    URL.revokeObjectURL = original.revoke;
  }
  expect(links).toEqual([["blob:study", `btc-study-${examples.created.study_sha256.slice(0, 12)}.json`]]);
  expect(revoked).toEqual(["blob:study"]);
  // The study file is the workstation's own text, byte for byte.
  expect(await blobs[0].text()).toBe(examples.created.document);
  expect(blobs[0].type).toBe("application/json");

  fireEvent.click(toggle());
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: /^Study file made/ })).toBeNull();
  expect(button("Create study file").disabled).toBe(true);
  expect(calls).toHaveLength(1);
});

it("says which decisions this home blocked when it made the study file, and that no other home can check them", async () => {
  workstation({ export: [() => json(examples.created_blocked)] });
  render(<StudyPanel />);
  fireEvent.click(toggle());
  choose(CASES, file(CASES_TEXT));
  fireEvent.click(button("Create study file"));
  const made = await region("Study file made · 3 decisions");
  expect(fact(made, "Blocked in this home")).toBe("decision 1");
  expect(made.textContent).toContain("No other home can check decision 1: the file says only that this home blocked it.");
});

it("shows a study file's claims as unverified, and checks the exact text that was inspected", async () => {
  const calls = workstation();
  render(<StudyPanel />);
  const study = file(STUDY_TEXT, "study.json");
  const claimed = await inspected(STUDY_TEXT, study);
  expect(calls[0].init.body).toBe(JSON.stringify({ draft: STUDY_TEXT }));
  // The file changes after it was inspected. The checks still send the text whose claims are shown.
  Object.defineProperty(study, "arrayBuffer",
    { value: () => Promise.resolve(new TextEncoder().encode('{"format": "changed since it was inspected"}').buffer) });
  expect(document.activeElement).toBe(within(claimed).getByRole("heading", { level: 3 }));
  expect(within(claimed).getByRole("heading", { level: 3 }).textContent).toBe("Unverified study file · 3 decisions");
  expect(fact(claimed, "Blocked where it was made")).toBe("None");
  expect(fact(claimed, "Study SHA-256")).toBe(examples.inspected.study_sha256);
  expect(claimed.textContent).toContain("These are the file's own claims, and nothing has checked them yet.");
  expect(within(claimed).getAllByRole("listitem").map(item => item.textContent)).toEqual(examples.inspected.inputs);
  expect(button("Verify every decision").disabled).toBe(true);
  expect(screen.getByText("Choose the cases file in step 1 to verify or replay.")).toBeTruthy();
  choose(CASES, file(CASES_TEXT));
  fireEvent.click(button("Verify every decision"));
  const result = await region("Verified · every decision reproduced");
  expect(calls.map(call => call.url)).toEqual([ROUTE + "inspect", ROUTE + "verify"]);
  expect(calls[1].init.body).toBe(JSON.stringify({ draft: STUDY_TEXT, cases: CASES_TEXT }));
  expect(document.activeElement).toBe(within(result).getByRole("heading", { level: 3 }));
  expect(fact(result, "Decisions")).toBe("3");
  expect(fact(result, "Fills")).toBe("2");
  expect(fact(result, "Executions that did not run")).toBe("1");
  expect(fact(result, "Study SHA-256")).toBe(examples.verified.study_sha256);
  expect(result.textContent).toContain("each skip and its reason");
  expect(result.textContent).toContain("It does not show that they are genuine, that a forecast has skill or that trading would profit.");
  // The panel offers no way to save, arm or run anything.
  expect(within(panel()).queryAllByRole("link")).toEqual([]);
  expect(within(panel()).getAllByRole("button").map(control => control.textContent)).toEqual(
    ["Frozen BTC studies", "Compare your cases", "Create study file", "Inspect study file", "Verify every decision",
      "Replay this decision"]);
  // Once checked, the claims no longer say that nothing has checked them.
  expect(claimed.textContent).toContain("These are the file's own claims. Only the results below say what this home checked.");
  expect(claimed.textContent).not.toContain("nothing has checked them yet");
  fireEvent.click(button("Replay this decision"));
  await region("Decision 1 · reproduced in this home");
  expect(calls[2].init.body).toBe(JSON.stringify({ draft: STUDY_TEXT, cases: CASES_TEXT, index: 0 }));
});

it("replays one decision and shows the study file's side and this home's, with every alternative and step", async () => {
  const calls = workstation();
  render(<StudyPanel />);
  const result = await replayed(0);
  expect(calls[1].init.body).toBe(JSON.stringify({ draft: STUDY_TEXT, cases: CASES_TEXT, index: 0 }));
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe("Decision 1 · reproduced in this home");
  expect(document.activeElement).toBe(within(result).getByRole("heading", { level: 3 }));
  const [mine, theirs] = within(result).getAllByRole("region");
  expect([mine, theirs].map(side => within(side).getByRole("heading", { level: 4 }).textContent))
    .toEqual(["Study file", "This home"]);
  for (const side of [mine, theirs]) {
    expect(fact(side, "Decision time")).toBe("2026-12-03 00:00:00.101 UTC");
    expect(fact(side, "Source time")).toBe("2026-12-03 00:00:00.100 UTC");
    expect(fact(side, "Outcome")).toBe("settled · YES won");
    expect(fact(side, "Spot blend against the prior")).toBe("helped: a smaller squared error than the prior's");
    expect(within(side).getAllByRole("heading", { level: 5 }).map(heading => heading.textContent))
      .toEqual(["Market midpoint", "Spot blend", "Prior without spot"]);
  }
  const spot = within(mine).getByText("Spot blend").parentElement!;
  expect(spot.textContent).toContain("YES probability 0.55");
  expect(within(spot).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    "waiting · awaiting post intent book2026-12-03 00:00:00.101 UTCCash 4.2 · Fees 0 · Payout 0",
    "filled · forecast exceeds estimated cost2026-12-03 00:00:01.000 UTCCash 3.165 · Fees 0.035 · Payout 0buy yes 2 at 0.5 · fee 0.035",
    "settled · observe position2026-12-03 00:00:02.000 UTCCash 5.165 · Fees 0.035 · Payout 2",
  ]);
  expect(result.textContent).toContain("It does not check the other decisions, the effect counts, the coverage, the common scores or the study digest.");
});

it("states a skip and its reason on both sides of a replayed decision", async () => {
  workstation({ rerun: [() => json(examples.skipped)] });
  render(<StudyPanel />);
  const result = await replayed(1);
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe("Decision 2 · reproduced in this home");
  for (const side of within(result).getAllByRole("region")) {
    expect(fact(side, "Spot blend against the prior")).toBe("skipped · no available close");
    expect(fact(side, "Outcome")).toBe("settled · YES lost");
    const spot = within(side).getByText("Spot blend").parentElement!;
    expect(spot.textContent).toBe("Spot blendYES probability noneSkipped · no available close");
  }
});

it("names the first difference and each field that differs, and moves the replay to that decision", async () => {
  const calls = workstation({ verify: [() => json(examples.fill_mismatch)], rerun: [() => json(examples.fill_mismatch_rerun)] });
  render(<StudyPanel />);
  const result = await verified();
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe("Not verified · decision 1 differs");
  expect(result.textContent).toContain(
    "The first difference is the fills of Spot blend at step 2 of decision 1. Replay that decision to see both sides of it.");
  expect(differences(result)).toEqual([["fills[0].fee", "Study file: 0.004", "This home: 0.035"]]);
  expect((screen.getByLabelText("Decision to replay") as HTMLSelectElement).value).toBe("0");
  fireEvent.click(button("Replay this decision"));
  const disputed = await region("Decision 1 · does not match");
  expect(calls[2].init.body).toBe(JSON.stringify({ draft: STUDY_TEXT, cases: CASES_TEXT, index: 0 }));
  expect(disputed.textContent).toContain("The first difference is the fills of Spot blend at step 2.");
  expect(differences(disputed)).toEqual([["fills[0].fee", "Study file: 0.004", "This home: 0.035"]]);
  const [mine, theirs] = within(disputed).getAllByRole("region");
  expect(within(mine).getByText("Spot blend").parentElement!.textContent).toContain("buy yes 2 at 0.5 · fee 0.004");
  expect(within(theirs).getByText("Spot blend").parentElement!.textContent).toContain("buy yes 2 at 0.5 · fee 0.035");
});

it.each([
  ["a changed clock", examples.clock_mismatch, "Not verified · decision 2 differs",
    "The first difference is the decision and source times of decision 2. Replay that decision to see both sides of it.",
    [["decision_ms", "Study file: 2026-12-03 00:00:00.102 UTC", "This home: 2026-12-03 00:00:00.101 UTC"]], "1"],
  ["another release", examples.engine_mismatch, "Not checked · another Krellbot release",
    "This study file was made by another Krellbot release or dependency lock, and only the same one can check it. Nothing ran.",
    [["version", "Study file: 0.0.1", `This home: ${examples.engine_mismatch.actual.version}`]], "0"],
  ["cases in another order", examples.input_mismatch, "Not checked · case 1 differs",
    "Case 1 is not the one the study used: its digest differs. Choose the cases the study was made from, in the same order. Nothing ran.",
    [["case digest", `Study file: ${examples.input_mismatch.expected}`, `This home: ${examples.input_mismatch.actual}`]], "0"],
  ["a case left out", examples.cases_mismatch, "Not checked · another number of cases",
    "The study file has 3 decisions and the cases file has 2 cases. Nothing ran.", [], "0"],
] as const)("states %s in plain words", async (_, answer, title, text, rows, choice) => {
  workstation({ verify: [() => json(answer)] });
  render(<StudyPanel />);
  const result = await verified();
  expect(within(result).getByRole("heading", { level: 3 }).textContent).toBe(title);
  expect(result.textContent).toContain(text);
  expect(differences(result)).toEqual(rows);
  // A difference in a decision moves the replay to it.
  expect((screen.getByLabelText("Decision to replay") as HTMLSelectElement).value).toBe(choice);
});

it("keeps a decision blocked where the study file was made unchecked, and shows nothing about it", async () => {
  workstation({
    inspect: [() => json(BLOCKED_CLAIMS)],
    verify: [() => json(examples.unverifiable)],
    rerun: [() => json(examples.unverifiable_rerun)],
  });
  render(<StudyPanel />);
  const claimed = await inspected();
  expect(fact(claimed, "Blocked where it was made")).toBe("decision 1");
  expect(claimed.textContent).toContain("It carries nothing anyone can check about decision 1.");
  expect([...(screen.getByLabelText("Decision to replay") as HTMLSelectElement).options].map(option => option.textContent))
    .toEqual(["Decision 1 · blocked where it was made", "Decision 2", "Decision 3"]);
  choose(CASES, file(CASES_TEXT));
  fireEvent.click(button("Verify every decision"));
  const result = await region("Not verified · decision 1 cannot be checked");
  fireEvent.click(button("Replay this decision"));
  const disputed = await region("Decision 1 · cannot be checked");
  expect(disputed.textContent).toContain("nothing here checked that claim. Nothing ran.");
  for (const shown of [result, disputed]) expect(within(shown).queryAllByRole("region")).toEqual([]);
});

const UNVERIFIABLE = [
  ["one decision", BLOCKED_CLAIMS, examples.unverifiable, "decision 1",
    ["Decision 1 · blocked where it was made", "Decision 2", "Decision 3"],
    "Not verified · decision 1 cannot be checked",
    "The home that made the study file says it blocked decision 1 (holdout overlap). The file carries nothing about it "
    + "that any home can check, and nothing here checked that claim. Each of the 2 decisions the file gives evidence "
    + "for matches. The effect counts, the coverage, the common scores and the study digest include the blocked "
    + "decision, so they were not compared."],
  ["two decisions", examples.inspected_two_blocked, examples.unverifiable_two_blocked, "decisions 1 and 3",
    ["Decision 1 · blocked where it was made", "Decision 2", "Decision 3 · blocked where it was made"],
    "Not verified · 2 decisions cannot be checked",
    "The home that made the study file says it blocked decisions 1 and 3 (decision 1: holdout overlap). The file "
    + "carries nothing about them that any home can check, and nothing here checked those claims. Decision 2, the only "
    + "decision the file gives evidence for, matches. The effect counts, the coverage, the common scores and the study "
    + "digest include the blocked decisions, so they were not compared."],
  ["every decision", examples.inspected_all_blocked, examples.unverifiable_all_blocked, "decisions 1, 2 and 3",
    ["Decision 1 · blocked where it was made", "Decision 2 · blocked where it was made",
      "Decision 3 · blocked where it was made"],
    "Not verified · no decision can be checked",
    "The home that made the study file says it blocked all 3 decisions (decision 1: holdout overlap). The file carries "
    + "nothing about them that any home can check, and nothing here checked those claims. The cases match the file's "
    + "case digests, but no decision was compared, and neither were the effect counts, the coverage, the common scores "
    + "or the study digest."],
  // The engine's answer for a file that marks every decision blocked, read against claims of two decisions.
  ["both decisions", { ...examples.inspected_all_blocked, count: 2, inputs: examples.inspected_all_blocked.inputs.slice(0, 2),
    blocked: [0, 1] }, examples.unverifiable_all_blocked, "decisions 1 and 2",
    ["Decision 1 · blocked where it was made", "Decision 2 · blocked where it was made"],
    "Not verified · no decision can be checked",
    "The home that made the study file says it blocked both decisions (decision 1: holdout overlap). The file carries "
    + "nothing about them that any home can check, and nothing here checked those claims. The cases match the file's "
    + "case digests, but no decision was compared, and neither were the effect counts, the coverage, the common scores "
    + "or the study digest."],
] as const;

it.each(UNVERIFIABLE)("says which decisions were compared when the home that made the study file blocked %s",
  async (_, claims, answer, named, options, title, text) => {
    workstation({ inspect: [() => json(claims)], verify: [() => json(answer)] });
    render(<StudyPanel />);
    const claimed = await inspected();
    expect(fact(claimed, "Blocked where it was made")).toBe(named);
    expect(claimed.textContent).toContain(`It carries nothing anyone can check about ${named}.`);
    expect([...(screen.getByLabelText("Decision to replay") as HTMLSelectElement).options].map(option => option.textContent))
      .toEqual(options);
    choose(CASES, file(CASES_TEXT));
    fireEvent.click(button("Verify every decision"));
    const result = await region(title);
    // Missing evidence never reads as agreement: only the decisions the file gives evidence for were compared.
    expect(result.textContent).toBe(title + text);
    expect(within(result).queryAllByRole("region")).toEqual([]);
  });

it("keeps a decision this home blocks withheld: no forecast, replay or outcome is shown", async () => {
  workstation({ verify: [() => json(examples.blocked)], rerun: [() => json(examples.blocked_rerun)] });
  render(<StudyPanel />);
  const result = await verified();
  expect(result.textContent).toBe("Not checked · decision 1 is blocked in this home"
    + "In this home a holdout lock covers the spot window this decision reads, so nothing about decision 1 is shown and "
    + "no decision was compared.");
  fireEvent.click(button("Replay this decision"));
  const disputed = await region("Decision 1 · blocked in this home");
  expect(disputed.textContent).toBe("Decision 1 · blocked in this home"
    + "In this home a holdout lock covers the spot window this decision reads, so nothing about it is shown and nothing "
    + "was compared.");
});

it("says when this home's records could not be read and never shows the library's words", async () => {
  workstation({ verify: [() => json(examples.refused)] });
  render(<StudyPanel />);
  const result = await verified();
  expect(result.textContent).toBe("Not checked · this home's records could not be read"
    + "This home's holdout lock file could not be read, so no study ran. Research runs stay refused until "
    + "research/holdout-locks.json in your Krellbot home is restored.");
  const shown = panel().textContent ?? "";
  for (const words of SERVER_TEXT) expect(shown).not.toContain(words);
});

const LOCKS = "This home's holdout lock file could not be read, so no study ran. Research runs stay refused until "
  + "research/holdout-locks.json in your Krellbot home is restored.";
const REFUSALS: [string, Route, Answer, string][] = [
  ["a changed study file", "inspect", () => replay(examples.draft_changed),
    "This study file does not match its own digest, so it was changed after Krellbot wrote it. Nothing was checked."],
  ["a file that is not a study file", "inspect", () => replay(examples.invalid_draft),
    "This is not a study file Krellbot can read. Choose a study file that Krellbot wrote, up to 24 MiB."],
  ["cases the study cannot read", "verify", () => replay(examples.invalid_cases),
    "The workstation could not study these cases. The cases file must be a JSON list of 1 to 128 complete BTC study cases, one per contract."],
  ["unreadable holdout locks", "export", () => replay(examples.refused_export), LOCKS],
  ["unreadable forecast records", "rerun",
    () => json({ error: { code: "forecasts_unavailable", message: "The local forecast records could not be read, so no study ran." } }, 503),
    "This home's forecast records could not be read, so no study ran. Try again shortly."],
  ["no temporary storage", "verify",
    () => json({ error: { code: "study_storage_unavailable", message: "Temporary storage for this study is unavailable." } }, 503),
    "The workstation could not make temporary storage for the replays, so nothing ran. Try again shortly."],
  ["another study request", "export",
    () => json({ error: { code: "study_busy", message: "Another study request is still running." } }, 409),
    "Another study request is still running on this workstation. Try again when it ends."],
  ["a stopping workstation", "verify",
    () => json({ error: { code: "workstation_stopping", message: "The workstation is stopping. Start it again to run the study." } }, 503),
    "The workstation is stopping. Start it again to run the study."],
  ["an upload that stalled", "rerun",
    () => json({ error: { code: "upload_stopped", message: "The study upload stopped before it finished. Try again." } }, 408),
    "The files stopped uploading before they finished. Try again."],
  ["files over the limit", "verify",
    () => json({ error: { code: "payload_too_large", message: "The submitted data is too large." } }, 413),
    "These files are larger than the workstation reads. A study file and a cases file may each be at most 24 MiB."],
  ["a request it cannot read", "rerun",
    () => json({ error: { code: "invalid_study_request", message: "Send one JSON object with the study files as text." } }, 400),
    "The workstation could not read this request. Reload the page and try again."],
  ["a read-only Tailscale session", "export", () => json({ code: "remote_read_only", message: "Change this in Settings" }, 403),
    "This Tailscale session is read-only, so it cannot run a study. Use a local session on this computer."],
  ["a missing session", "inspect", () => json({ detail: "session required" }, 403),
    "This page's session has ended. Reload the page, then try again."],
  ["a forgotten Tailscale login", "verify", () => json({ detail: "login required" }, 401),
    "This page's session has ended. Reload the page and log in again."],
  ["a refusal it does not know", "verify", () => json({ error: { code: "elsewhere", message: "CANARY" } }, 500),
    "The workstation could not finish this request. Try again."],
  ["no answer", "rerun", () => Promise.reject(new TypeError("Failed to fetch")),
    "The files could not be sent or the workstation did not answer. Try again."],
];

it.each(REFUSALS)("answers %s in the page's own words and shows nothing the workstation said", async (_, route, answer, text) => {
  workstation({ [route]: [answer] });
  render(<StudyPanel />);
  if (route === "export") {
    fireEvent.click(toggle());
    choose(CASES, file(CASES_TEXT));
    fireEvent.click(button("Create study file"));
  } else if (route === "inspect") {
    fireEvent.click(toggle());
    choose(STUDY, file(STUDY_TEXT, "study.json"));
    fireEvent.click(button("Inspect study file"));
  } else {
    await inspected();
    choose(CASES, file(CASES_TEXT));
    fireEvent.click(button(route === "verify" ? "Verify every decision" : "Replay this decision"));
  }
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe(text);
  expect(document.activeElement).toBe(alert);
  const shown = panel().textContent ?? "";
  for (const words of [...SERVER_TEXT, "CANARY"]) expect(shown).not.toContain(words);
  expect(screen.queryByRole("region", { name: /^(Study file made|Verified|Not verified|Not checked|Decision \d)/ })).toBeNull();
});

const created = examples.created;
const step = examples.reproduced.draft.executions.spot.sequence[1];
const MISMATCHED: [string, Route, unknown, unknown?][] = [
  ["a study file it does not describe", "export", { ...created, document: examples.created_blocked.document }],
  ["a new study file with a field it does not expect", "export", { ...created, performance: "+12%" }],
  ["claims with too few cases", "inspect", { ...examples.inspected, count: 2 }],
  ["claims of a blocked decision it does not hold", "inspect", { ...examples.inspected, blocked: [3] }],
  ["claims of blocked decisions out of order", "inspect", { ...examples.inspected_two_blocked, blocked: [2, 0] }],
  ["claims of one blocked decision twice", "inspect", { ...examples.inspected_two_blocked, blocked: [0, 0] }],
  ["claims with a repeated case", "inspect", { ...examples.inspected, inputs: [created.inputs[0], created.inputs[0], created.inputs[2]] }],
  ["a new study file whose decisions are of other cases", "export",
    { ...created, inputs: [created.inputs[1], created.inputs[0], created.inputs[2]] }],
  ["a new study file that claims a block it does not hold", "export", { ...created, blocked: [1] }],
  ["a verdict on another study file", "verify", { ...examples.verified, study_sha256: examples.created_blocked.study_sha256 }],
  ["a verdict with a field it does not expect", "verify", { ...examples.verified, profit: "12.5" }],
  ["a verdict on another number of decisions", "verify", { ...examples.verified, decisions: 4 }],
  ["a verified study file that holds a blocked decision", "verify",
    { ...examples.verified, study_sha256: BLOCKED_CLAIMS.study_sha256 }, BLOCKED_CLAIMS],
  ["a decision this home blocks that the file marks blocked", "verify", examples.blocked, BLOCKED_CLAIMS],
  ["an unverifiable decision the file does not mark blocked", "verify", examples.unverifiable],
  ["an unverifiable decision after the first the file marks blocked", "verify",
    { ...examples.unverifiable_two_blocked, index: 2 }, examples.inspected_two_blocked],
  ["a refusal for a reason it does not know", "verify", { ...examples.refused, reason: "elsewhere" }],
  ["a clock difference in one alternative", "verify", { ...examples.clock_mismatch, alternative: "spot" }],
  ["a difference with nothing different", "verify", { ...examples.fill_mismatch, expected: examples.fill_mismatch.actual }],
  ["a difference in a decision beyond the study file", "verify", { ...examples.fill_mismatch, index: 3 }],
  ["a difference in a decision the file marks blocked", "verify", examples.fill_mismatch, BLOCKED_CLAIMS],
  ["a difference in the totals of a file with a blocked decision", "verify",
    { ...examples.cases_mismatch, group: "study", expected: "0".repeat(64), actual: "1".repeat(64) }, BLOCKED_CLAIMS],
  ["a step of another kind", "verify", { ...examples.fill_mismatch, actual: { ...step, fills: [{ ...step.fills[0], side: "short" }] } }],
  ["another decision replayed", "rerun", { ...examples.reproduced, index: 1 }],
  ["a block of another decision than the one replayed", "rerun", { ...examples.blocked_rerun, index: 1 }],
  ["another blocked decision than the one replayed", "rerun", { ...examples.unverifiable_rerun, index: 2 },
    examples.inspected_two_blocked],
  ["the decision of another case", "rerun", { ...examples.reproduced, local: examples.skipped.local }],
  ["a replay that says it checked the totals", "rerun", { ...examples.reproduced, unchecked: ["other_decisions"] }],
  ["a replay without both sides", "rerun", { ...examples.fill_mismatch_rerun, draft: undefined }],
  ["a replay of a decision with a blocked effect", "rerun",
    { ...examples.reproduced, local: { ...examples.reproduced.local, effect: "blocked" } }],
  ["a replayed decision with steps out of order", "rerun", { ...examples.reproduced, local: { ...examples.reproduced.local,
    executions: { ...examples.reproduced.local.executions, spot: { ...examples.reproduced.local.executions.spot,
      sequence: [...examples.reproduced.local.executions.spot.sequence].reverse() } } } }],
];

it.each(MISMATCHED)("shows nothing from %s", async (_, route, body, inspect) => {
  workstation({ [route]: [() => json(body)], ...inspect !== undefined && { inspect: [() => json(inspect)] } });
  render(<StudyPanel />);
  if (route === "export") {
    fireEvent.click(toggle());
    choose(CASES, file(CASES_TEXT));
    fireEvent.click(button("Create study file"));
  } else if (route === "inspect") {
    fireEvent.click(toggle());
    choose(STUDY, file(STUDY_TEXT, "study.json"));
    fireEvent.click(button("Inspect study file"));
  } else {
    await inspected();
    choose(CASES, file(CASES_TEXT));
    fireEvent.click(button(route === "verify" ? "Verify every decision" : "Replay this decision"));
  }
  expect((await screen.findByRole("alert")).textContent).toBe("The answer did not match this request, so nothing is shown. Try again.");
  expect(screen.queryByRole("region", { name: /^(Study file made|Verified|Not verified|Not checked|Decision \d)/ })).toBeNull();
  if (route === "inspect") expect(screen.queryByRole("region", { name: /^Unverified study file/ })).toBeNull();
});

it("sends one request at a time, keeps a busy button focusable, and moves focus only within the panel", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const calls = workstation({ verify: [async () => { await held; return json(examples.verified); }] });
  const outside = document.body.appendChild(document.createElement("button"));
  render(<StudyPanel />);
  await inspected();
  choose(CASES, file(CASES_TEXT));
  button("Verify every decision").focus();
  fireEvent.click(button("Verify every decision"));
  await flush();
  expect(screen.getByRole("status").textContent).toBe("Running the whole study again on your cases…");
  expect(button("Verify every decision").getAttribute("aria-disabled")).toBe("true");
  expect(button("Verify every decision").disabled).toBe(false);
  expect(document.activeElement).toBe(button("Verify every decision"));
  fireEvent.click(button("Verify every decision"));
  fireEvent.click(button("Replay this decision"));
  await flush();
  expect(calls.map(call => call.url)).toEqual([ROUTE + "inspect", ROUTE + "verify"]);
  // Focus the person moved out of the panel stays where they put it.
  outside.focus();
  release();
  await region("Verified · every decision reproduced");
  expect(document.activeElement).toBe(outside);
  expect(screen.queryByRole("status")).toBeNull();
  expect(button("Verify every decision").getAttribute("aria-disabled")).toBeNull();
  outside.remove();
});

it("drops an answer that arrives after another file is chosen or the panel is closed", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const calls = workstation({
    inspect: [() => json(examples.inspected)],
    verify: [async () => { await held; return json(examples.verified); }],
  });
  render(<StudyPanel />);
  await inspected();
  choose(CASES, file(CASES_TEXT));
  fireEvent.click(button("Verify every decision"));
  await flush();
  // Other cases: the verdict in flight is about the cases chosen before.
  choose(CASES, file(CASES_TEXT, "other.json"));
  expect(calls[1].init.signal?.aborted).toBe(true);
  release();
  await flush();
  expect(screen.queryByRole("region", { name: /^Verified/ })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText("Chosen cases: other.json")).toBeTruthy();
  // Another study file: its claims are gone until it is inspected.
  choose(STUDY, file(STUDY_TEXT, "another.json"));
  expect(screen.queryByRole("region", { name: /^Unverified study file/ })).toBeNull();

  let again = () => {};
  const later = new Promise<void>(resolve => { again = resolve; });
  workstation({ inspect: [async () => { await later; return json(examples.inspected); }] });
  fireEvent.click(button("Inspect study file"));
  await flush();
  fireEvent.click(toggle());
  again();
  await flush();
  fireEvent.click(toggle());
  expect(screen.queryByRole("region", { name: /^Unverified study file/ })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
});

it("clears each answer about the cases when other cases are chosen, and keeps the study file's claims", async () => {
  workstation();
  render(<StudyPanel />);
  fireEvent.click(toggle());
  choose(CASES, file(CASES_TEXT));
  fireEvent.click(button("Create study file"));
  await region("Study file made · 3 decisions");
  choose(STUDY, file(STUDY_TEXT, "study.json"));
  fireEvent.click(button("Inspect study file"));
  await region(/^Unverified study file · /);
  fireEvent.click(button("Verify every decision"));
  await region("Verified · every decision reproduced");
  fireEvent.click(button("Replay this decision"));
  await region("Decision 1 · reproduced in this home");
  choose(CASES, file(CASES_TEXT, "other.json"));
  expect(screen.queryByRole("region", { name: /^(Study file made|Verified|Decision \d)/ })).toBeNull();
  const claimed = screen.getByRole("region", { name: /^Unverified study file · / });
  expect(claimed.textContent).toContain("These are the file's own claims, and nothing has checked them yet.");
});

it("drops a replay in flight when another decision is chosen", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const calls = workstation({ rerun: [async () => { await held; return json(examples.reproduced); }] });
  render(<StudyPanel />);
  await inspected();
  choose(CASES, file(CASES_TEXT));
  fireEvent.click(button("Replay this decision"));
  await flush();
  expect(screen.getByRole("status")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Decision to replay"), { target: { value: "1" } });
  expect(calls[1].init.signal?.aborted).toBe(true);
  expect(screen.queryByRole("status")).toBeNull();
  release();
  await flush();
  expect(screen.queryByRole("region", { name: /^Decision \d/ })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect((screen.getByLabelText("Decision to replay") as HTMLSelectElement).value).toBe("1");
});

const covered = (ran: number) => ({ decisions: 3, forecasts: 3, resolved: 2, no_forecast: {}, ran, not_run: {} });
const inputsOf = (latency: number) => ({ probability_yes: "0.55", pack_sha256: "a".repeat(64), input_sha256: "b".repeat(64),
  costs: { fill_model: "prediction-paper-ioc-v1", fee_model: "kalshi-fees-2026-11-30",
    execution: { queue_ahead: "0", latency_ms: latency } } });

it("says the coverage differs in one word, and shows a latency as a duration", async () => {
  workstation({ verify: [
    () => json({ ...examples.cases_mismatch, group: "coverage",
      expected: { market: covered(2), spot: covered(2), removed: covered(2) },
      actual: { market: covered(2), spot: covered(1), removed: covered(2) } }),
    () => json({ ...examples.fill_mismatch, group: "replay", step: null, expected: inputsOf(250), actual: inputsOf(500) }),
  ] });
  render(<StudyPanel />);
  const coverage = await verified();
  expect(within(coverage).getByRole("heading", { level: 3 }).textContent).toBe("Not verified · the coverage differs");
  expect(coverage.textContent).toContain("Every decision matches, but the study's coverage differs.");
  expect(differences(coverage)).toEqual([["spot.ran", "Study file: 2", "This home: 1"]]);
  fireEvent.click(button("Verify every decision"));
  const latency = await region("Not verified · decision 1 differs");
  expect(differences(latency)).toEqual([["costs.execution.latency_ms", "Study file: 250 ms", "This home: 500 ms"]]);
});

it("refuses a file that is empty, too large or not UTF-8 without sending it", async () => {
  const calls = workstation();
  render(<StudyPanel />);
  fireEvent.click(toggle());
  choose(STUDY, file(new Uint8Array([0x7b, 0xff, 0x7d]), "study.json"));
  fireEvent.click(button("Inspect study file"));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe("This file is not UTF-8 text. Choose a JSON file.");
  expect(document.activeElement).toBe(alert);
  const large = file("[]");
  Object.defineProperty(large, "size", { value: 24 * 1024 * 1024 + 1 });
  for (const chosen of [file(""), large]) {
    choose(CASES, chosen);
    expect(screen.getByRole("alert").textContent).toBe("Choose a cases file of 1 byte to 24 MiB.");
    expect(button("Create study file").disabled).toBe(true);
  }
  choose(STUDY, file(""));
  expect(screen.getByRole("alert").textContent).toBe("Choose a study file of 1 byte to 24 MiB.");
  expect(button("Inspect study file").disabled).toBe(true);
  expect(calls).toEqual([]);
});

it("asks for a file again when the browser can no longer read it", async () => {
  const calls = workstation();
  render(<StudyPanel />);
  fireEvent.click(toggle());
  const moved = file(CASES_TEXT);
  Object.defineProperty(moved, "arrayBuffer", { value: () => Promise.reject(new DOMException("moved", "NotReadableError")) });
  choose(CASES, moved);
  fireEvent.click(button("Create study file"));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "The browser can no longer read the chosen file. It may have changed or moved since you chose it. Choose it again.");
  expect(button("Create study file").disabled).toBe(true);
  expect(calls).toEqual([]);
});

it("calls a study research on recorded data and never market performance", () => {
  workstation();
  render(<StudyPanel />);
  fireEvent.click(toggle());
  const text = panel().textContent ?? "";
  expect(text).toContain("Research on recorded data only.");
  expect(text).toContain("Nothing is saved or armed, and a verified study is not market performance.");
  expect(text).not.toMatch(/\b(profit|returns?|edge|win rate)\b/i);
});
