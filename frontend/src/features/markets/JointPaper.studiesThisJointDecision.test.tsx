import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { JointPaper } from "./JointPaper";
// The workstation's own answers for the documented joint pack, pinned by tests/test_joint_panel_examples.py.
import joint from "./jointExamples.json";
// The workstation's own answers when that decision is studied, pinned by tests/test_joint_study.py.
import examples from "./jointStudyExamples.json";
// The study routes' own answers, pinned by tests/test_study_workstation.py. A joint route answers as they do.
import study from "./studyExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const JOINT = "/api/v1/prediction-joint/";
const STUDY = "/api/v1/prediction-study/";
const REVISION = joint.inspect.revision_id;
const RECEIPT = joint.replay.receipt_sha256;
type Route = "inspect" | "import" | "replay" | "study/joint/compare" | "study/joint/export" | "study/inspect"
  | "study/joint/verify" | "study/joint/rerun";
type Call = { url: string; init: RequestInit };
type Answer = () => Response | Promise<Response>;
type Recorded = { status: number; body: unknown };

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const replay = (recorded: Recorded) => json(recorded.body, recorded.status);
/** The workstation's own words. The section uses its own. */
const SERVER_TEXT = ["no longer replays to the receipt sent", "This revision is not saved", "If this answer stays",
  "Supply exactly one", "Check the event", "The local files for this experiment", "The submitted data is too large"];

/** Answers each route in turn from its own queue, the documented decision by default. The last answer repeats. */
function workstation(answers: Partial<Record<Route, Answer[]>> = {}) {
  const queues: Record<Route, Answer[]> = {
    inspect: [() => json(joint.inspect)],
    import: [() => json(joint.saved)],
    replay: [() => json(joint.replay)],
    "study/joint/compare": [() => json(examples.compared)],
    "study/joint/export": [() => json(examples.created)],
    "study/inspect": [() => json(examples.inspected)],
    "study/joint/verify": [() => json(examples.verified)],
    "study/joint/rerun": [() => json(examples.reproduced)],
    ...answers,
  };
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    const route = (url.startsWith(JOINT) ? url.slice(JOINT.length) : "study/" + url.slice(STUDY.length)) as Route;
    const queue = queues[route];
    return (queue.length > 1 ? queue.shift()! : queue[0])();
  }));
  return calls;
}

const file = (contents: BlobPart, name: string) => new File([contents], name, { type: "application/json" });
/** Lets a chosen file be read, so its request is in flight. */
const flush = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
/** Press a button as a person does, which moves focus to it first. */
function press(name: string) {
  const control = button(name);
  control.focus();
  fireEvent.click(control);
}
const choose = (label: string, chosen: File) => fireEvent.change(screen.getByLabelText(label), { target: { files: [chosen] } });
const section = () => screen.getByRole("region", { name: "Study this joint decision" });
const INPUTS = "Event recording and spot history";
// Windows line endings and all: the inputs go as the file's own text, and the workstation reads them as they are.
const INPUTS_TEXT = '{"recording": {"the": "recording"},\r\n "spot": {"the": "spot history"}}';
const STUDY_TEXT = '{"format": "the study file as it is"}';
const CUTOFF = "2026-12-03 00:00:01.800 UTC";
const HELPED = "helped: a smaller squared error than the prior's";
/** What every request of the section sends of the decision. */
const DECISION = { revision_id: REVISION, receipt_sha256: RECEIPT, inputs: INPUTS_TEXT };

/** Replay the documented decision in the joint panel, as a person does, then open the study of it. */
async function opened() {
  fireEvent.click(button("Joint BTC paper experiment"));
  choose("Joint pack file", file('{"pack": "text"}', "pack.json"));
  fireEvent.click(button("Inspect pack"));
  await screen.findByRole("region", { name: "Review · example" });
  fireEvent.click(button("Save as draft"));
  await screen.findByText(/^Saved as a draft/);
  choose(INPUTS, file(INPUTS_TEXT, "inputs.json"));
  fireEvent.click(button("Replay decision"));
  await screen.findByRole("region", { name: "Paper decision · simulated" });
  press("Study this joint decision");
  return section();
}

async function inspected(text = STUDY_TEXT) {
  await opened();
  choose("Study file", file(text, "study.json"));
  press("Inspect study file");
  return screen.findByRole("region", { name: /^Unverified study file · / });
}

/** Every call the section made after the replay, as its route and body. */
const studied = (calls: Call[]) => calls.filter(call => call.url.startsWith(STUDY))
  .map(call => [call.url.slice(STUDY.length), JSON.parse(call.init.body as string)]);

/** The text of every cell of the table of cases, row by row. */
function cells(place: HTMLElement) {
  return [...place.querySelectorAll("tbody tr")].map(row => [...row.children].map(cell => cell.textContent));
}

it("offers the study only under a replayed decision and sends nothing until a button is pressed", async () => {
  const calls = workstation();
  render(<JointPaper />);
  const none = () => expect(screen.queryByRole("region", { name: "Study this joint decision" })).toBeNull();
  fireEvent.click(button("Joint BTC paper experiment"));
  choose("Joint pack file", file('{"pack": "text"}', "pack.json"));
  fireEvent.click(button("Inspect pack"));
  await screen.findByRole("region", { name: "Review · example" });
  fireEvent.click(button("Save as draft"));
  await screen.findByText(/^Saved as a draft/);
  choose(INPUTS, file(INPUTS_TEXT, "inputs.json"));
  none();
  fireEvent.click(button("Replay decision"));
  await screen.findByRole("region", { name: "Paper decision · simulated" });
  // Closed until asked for.
  expect(button("Study this joint decision").getAttribute("aria-expanded")).toBe("false");
  expect(within(section()).getAllByRole("button").map(control => control.textContent))
    .toEqual(["Study this joint decision"]);
  press("Study this joint decision");
  const shown = section();
  expect(calls.map(call => call.url)).toEqual(["inspect", "import", "replay"].map(route => JOINT + route));
  // The section has the joint panel's next heading level, and the study's own headings sit one level below it.
  const titles = (level: number) => within(shown).queryAllByRole("heading", { level }).map(title => title.textContent);
  expect(titles(3)).toEqual(["Study this joint decision"]);
  expect(titles(4)).toEqual(["1 · This decision", "2 · Make a study file", "3 · Check a study file"]);
  expect(button("Study this joint decision").getAttribute("aria-expanded")).toBe("true");
  // No cases file to write or choose: the decision is the case.
  expect(within(shown).queryByLabelText("Cases file")).toBeNull();
  expect(within(shown).getAllByRole("button").map(control => control.textContent)).toEqual(
    ["Study this joint decision", "Compare this decision", "Create study file", "Inspect study file"]);
  expect(button("Compare this decision").disabled).toBe(false);
  expect(button("Inspect study file").disabled).toBe(true);
  expect(shown.textContent).toContain("Nothing the study computes in this home is shown unless it gives the receipt above.");
  // Closing forgets everything, and opening again starts afresh.
  press("Study this joint decision");
  expect(button("Study this joint decision").getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByRole("button", { name: "Compare this decision" })).toBeNull();
  expect(calls).toHaveLength(3);
});

it("compares this decision from its saved revision, its receipt and the inputs file's own text", async () => {
  const calls = workstation();
  render(<JointPaper />);
  await opened();
  press("Compare this decision");
  const shown = await screen.findByRole("region", { name: "This decision compared" });
  expect(studied(calls)).toEqual([["joint/compare", DECISION]]);
  const { url, init } = calls[3];
  expect(url).toBe(STUDY + "joint/compare");
  expect(init).toMatchObject({ method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error" });
  const headers = new Headers(init.headers);
  expect(headers.get("X-Krellbot-CSRF")).toBe("csrf");
  expect(headers.get("Content-Type")).toBe("application/json");
  expect(document.activeElement).toBe(within(shown).getByRole("heading", { level: 4 }));
  expect(shown.textContent).toContain("You chose this decision, so nothing here keeps it from favoring one forecast.");
  expect(shown.textContent).toContain("This decision is not in the common sample, so nothing is scored.");
  expect(shown.textContent).not.toMatch(/Brier|interval/);
  const table = within(shown).getByRole("region", { name: "Each case" });
  expect(table.querySelector("caption")?.textContent).toBe("This decision's case");
  expect(cells(table)).toEqual([
    ["Case 1", CUTOFF, "settled · YES won", "No forecast · no midpoint", "0.55", "0.50", HELPED, "No"],
  ]);
});

it("makes a study file of this decision, then verifies and replays a study file against it", async () => {
  const calls = workstation();
  render(<JointPaper />);
  await opened();
  press("Create study file");
  const made = await screen.findByRole("region", { name: "Study file made · 1 decision" });
  expect(document.activeElement).toBe(within(made).getByRole("heading", { level: 4 }));
  expect(made.textContent).toContain("no pack, recording, spot row, free text, market name or path");
  expect(made.textContent).toContain("Another home can check it here once it has saved this pack revision and "
    + "replayed this decision on the same inputs, with the same Krellbot release. Without the pack and the inputs, a "
    + "home can only inspect what the file claims.");
  choose("Study file", file(STUDY_TEXT, "study.json"));
  press("Inspect study file");
  await screen.findByRole("region", { name: "Unverified study file · 1 decision" });
  press("Verify every decision");
  const verified = await screen.findByRole("region", { name: "Verified · every decision reproduced" });
  expect(verified.textContent).toContain("match a fresh run of this decision in this home. That shows this pack "
    + "revision and these inputs reproduce the study file. It does not show that they are genuine, that a forecast "
    + "has skill or that trading would profit.");
  press("Replay this decision");
  const reproduced = await screen.findByRole("region", { name: "Decision 1 · reproduced in this home" });
  expect(document.activeElement).toBe(within(reproduced).getByRole("heading", { level: 4 }));
  for (const side of ["Study file", "This home"]) {
    const shown = within(reproduced).getByRole("region", { name: side });
    expect(within(shown).getByRole("heading", { level: 5 }).textContent).toBe(side);
    expect(within(shown).getAllByRole("heading", { level: 6 }).map(title => title.textContent))
      .toEqual(["Market midpoint", "Spot blend", "Prior without spot"]);
    expect(shown.textContent).toContain("buy yes 2 at 0.5 · fee 0.035");
  }
  // Inspecting reads the study file alone. Each check sends the text inspected and the decision again.
  expect(studied(calls)).toEqual([
    ["joint/export", DECISION],
    ["inspect", { draft: STUDY_TEXT }],
    ["joint/verify", { draft: STUDY_TEXT, ...DECISION }],
    ["joint/rerun", { draft: STUDY_TEXT, ...DECISION, index: 0 }],
  ]);
});

it.each([
  ["made from another case", examples.inspected_other, examples.input_mismatch, "Not checked · this decision's case differs",
    "This decision's case is not the one the study used: its digest differs, so the study file was made from another pack revision or other inputs. Nothing ran."],
  ["of three decisions", examples.inspected_three, examples.cases_mismatch, "Not checked · another number of cases",
    "The study file has 3 decisions, and this decision is one case. Nothing ran."],
])("says what a study file %s is in its own words", async (_, claims, verdict, title, text) => {
  workstation({ "study/inspect": [() => json(claims)], "study/joint/verify": [() => json(verdict)] });
  render(<JointPaper />);
  await inspected();
  press("Verify every decision");
  const shown = await screen.findByRole("region", { name: title });
  expect(shown.textContent).toContain(text);
});

it("says a study file whose home blocked this decision carries nothing to check, without naming a cases file", async () => {
  workstation({ "study/inspect": [() => json(examples.inspected_blocked)],
    "study/joint/verify": [() => json(examples.unverifiable)],
    "study/joint/rerun": [() => json(examples.unverifiable_rerun)] });
  render(<JointPaper />);
  await inspected();
  press("Verify every decision");
  const checked = await screen.findByRole("region", { name: "Not verified · no decision can be checked" });
  expect(checked.textContent).toBe("Not verified · no decision can be checked"
    + "The home that made the study file says it blocked decision 1 (holdout overlap). The file carries nothing about "
    + "it that any home can check, and nothing here checked that claim. This decision's case matches the file's case "
    + "digest, but the decision was not compared, and neither were the effect counts, the coverage, the common scores "
    + "or the study digest.");
  press("Replay this decision");
  const replayed = await screen.findByRole("region", { name: "Decision 1 · cannot be checked" });
  expect(replayed.textContent).toBe("Decision 1 · cannot be checked"
    + "The home that made the study file says it blocked decision 1 (holdout overlap). The file carries nothing about "
    + "it that any home can check, and nothing here checked that claim. Nothing ran.");
});

it("shows a forged fill as the first difference, with both sides of the decision on replay", async () => {
  workstation({ "study/joint/verify": [() => json(examples.fill_mismatch)],
    "study/joint/rerun": [() => json(examples.fill_mismatch_rerun)] });
  render(<JointPaper />);
  await inspected();
  press("Verify every decision");
  const differs = await screen.findByRole("region", { name: "Not verified · decision 1 differs" });
  expect(differs.textContent).toContain("The first difference is the fills of Spot blend at step 2 of decision 1.");
  press("Replay this decision");
  const replayed = await screen.findByRole("region", { name: "Decision 1 · does not match" });
  expect(within(replayed).getByRole("region", { name: "Study file" }).textContent).toContain("fee 0.004");
  expect(within(replayed).getByRole("region", { name: "This home" }).textContent).toContain("fee 0.035");
});

it("names a block in this home without telling a withheld contract from a sibling in its event family", async () => {
  // As when the decision was replayed while the frozen split withheld its event family (tests/test_joint_study.py).
  const withheld = { ...study.blocked, reason: "forecast_withheld" };
  workstation({ "study/joint/verify": [() => json(withheld)], "study/joint/rerun": [() => json(withheld)] });
  render(<JointPaper />);
  await inspected();
  press("Verify every decision");
  const checked = await screen.findByRole("region", { name: "Not checked · decision 1 is blocked in this home" });
  expect(checked.textContent).toBe("Not checked · decision 1 is blocked in this home"
    + "In this home the frozen forecast split withholds this contract or its event family, so nothing about decision 1 "
    + "is shown and no decision was compared.");
  press("Replay this decision");
  const replayed = await screen.findByRole("region", { name: "Decision 1 · blocked in this home" });
  expect(replayed.textContent).toBe("Decision 1 · blocked in this home"
    + "In this home the frozen forecast split withholds this contract or its event family, so nothing about it is "
    + "shown and nothing was compared.");
});

const UNAVAILABLE = { status: 503, body: { error: { code: "joint_files_unavailable",
  message: "The local files for this experiment could not be read or written." } } };
const REFUSALS: [string, Answer, string][] = [
  ["a decision that no longer gives its receipt", () => replay(examples.receipt_changed),
    "A fresh study of this decision in this home no longer gives the receipt above, so nothing is shown. Replay the decision again."],
  ["a revision that is not saved any more", () => replay(examples.not_saved),
    "This revision is no longer saved in your strategy drafts, so nothing was studied. Inspect the pack and save it as a draft again, then replay the decision."],
  ["a damaged saved copy", () => replay(examples.damaged),
    "The saved copy of this revision in your strategy drafts is damaged or incomplete, so nothing was studied, and saving again cannot replace it. Move <revision SHA-256>.json out of the drafts folder in your Krellbot home, then save it again as a new draft."],
  ["unreadable draft files", () => replay(UNAVAILABLE),
    "The workstation could not read this revision's draft files, so nothing was studied. Try again shortly."],
  ["inputs that do not fit the pack", () => replay(examples.invalid_inputs),
    "The workstation could not study this decision on these inputs. The file must hold exactly one event recording and one spot history, both for the contract and spot feed this pack names."],
  ["files over the limit", () => json({ error: { code: "payload_too_large", message: "The submitted data is too large." } }, 413),
    "These files are larger than the workstation reads. A study file may be at most 24 MiB, and the inputs at most 2 MiB."],
];

it.each(REFUSALS)("answers %s in the section's own words and shows nothing the workstation said", async (_, answer, text) => {
  workstation({ "study/joint/compare": [answer] });
  render(<JointPaper />);
  const shown = await opened();
  press("Compare this decision");
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe(text);
  expect(document.activeElement).toBe(alert);
  for (const words of SERVER_TEXT) expect(shown.textContent).not.toContain(words);
  expect(screen.queryByRole("region", { name: "This decision compared" })).toBeNull();
});

it("asks for the inputs again in the joint panel when the browser can no longer read them", async () => {
  const calls = workstation();
  render(<JointPaper />);
  await opened();
  // The inputs file moved after the replay, so the browser can no longer read it.
  vi.spyOn(Blob.prototype, "arrayBuffer").mockRejectedValue(new DOMException("moved", "NotReadableError"));
  press("Compare this decision");
  expect((await screen.findByRole("alert")).textContent).toBe("The browser can no longer read the inputs file. It may "
    + "have changed or moved since you chose it. Choose it again above, then replay the decision.");
  expect(studied(calls)).toEqual([]);
});

it("is removed with the receipt when other inputs are chosen, and drops an answer that arrives after", async () => {
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const calls = workstation({ "study/joint/compare": [async () => { await held; return json(examples.compared); }] });
  render(<JointPaper />);
  await opened();
  press("Compare this decision");
  await flush();
  expect(screen.getByRole("status").textContent).toBe("Comparing this decision…");
  // A busy button stays focusable and sends nothing more.
  expect(button("Compare this decision").getAttribute("aria-disabled")).toBe("true");
  press("Compare this decision");
  await flush();
  expect(studied(calls)).toHaveLength(1);
  choose(INPUTS, file("{}", "other.json"));
  expect(screen.queryByRole("region", { name: "Study this joint decision" })).toBeNull();
  release();
  await flush();
  expect(screen.queryByRole("region", { name: "This decision compared" })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  // Replayed again on other inputs, the section starts afresh and names the new inputs.
  fireEvent.click(button("Replay decision"));
  await screen.findByRole("region", { name: "Paper decision · simulated" });
  expect(button("Study this joint decision").getAttribute("aria-expanded")).toBe("false");
  press("Study this joint decision");
  press("Compare this decision");
  await flush();
  expect(studied(calls).at(-1)).toEqual(["joint/compare", { ...DECISION, inputs: "{}" }]);
});
