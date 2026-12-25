import { createHash } from "node:crypto";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ExperimentPanel } from "./ExperimentPanel";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const sha = (text: string | Uint8Array) => createHash("sha256").update(text).digest("hex");
const A = "a".repeat(64);
const B = "b".repeat(64);
// The workstation's answer shapes (tests/test_experiment_api.py).
const rehearsal = { status: "draft", embedded: true, kind: "spot", count: 50, input_sha256: A, pack_sha256: B };
const local = { ...rehearsal, embedded: false };
const DOCUMENT = '{"draft":{},"example":null}';
const verified = {
  status: "verified",
  group: null,
  index: null,
  expected: null,
  actual: null,
  count: 50,
  sequence_sha256: A,
  ledger_sha256: B,
};
const step = (cash: string) => ({
  at_ms: 1735718400000,
  status: "observed",
  reason: "flat",
  intent: null,
  limit: null,
  requested: null,
  stop: null,
  fills: [],
  cash,
  quantity: "0",
  fees: "0",
  payout: "0",
});
const UNAVAILABLE = "The answer could not be checked, so nothing is shown. Try again.";
const TOO_LARGE = "Each experiment file can hold at most 24 MiB, and a pack at most 1 MiB.";
const NO_STOP = "Changing anything here or closing this panel does not stop it.";
const LEFT = "An earlier command may still be finishing on this workstation. Its answer will not be shown.";
const BUSY = "Another experiment command is still running. Try again when it ends.";
const busy = () => Response.json({ error: { code: "experiment_busy", message: BUSY } }, { status: 409 });

type Reply = Response | Promise<Response>;

/** Answers each command in turn and records what the panel sent. */
async function workstation(...replies: Reply[]) {
  const sent: { url: string; body: Record<string, string> }[] = [];
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
    sent.push({ url, body: JSON.parse(String(init.body)) });
    const reply = replies.shift();
    if (!reply) throw new Error("no answer planned");
    return reply;
  });
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentPanel />);
  fireEvent.click(screen.getByText("Share or verify an experiment"));
  // The panel's content mounts on the disclosure's toggle event, which follows the click.
  await screen.findByRole("region", { name: "Check a draft" });
  return sent;
}

function pending() {
  let reply: (response: Response) => void = () => {};
  const answer = new Promise<Response>((resolve) => (reply = resolve));
  const settle = (response: Response) =>
    act(async () => {
      reply(response);
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  return { answer, settle };
}

const make = () => screen.getByRole("region", { name: "Make a draft to share" });
const check = () => screen.getByRole("region", { name: "Check a draft" });
const choose = (region: HTMLElement, label: string, content: BlobPart, name = "file.json") =>
  fireEvent.change(within(region).getByLabelText(label), { target: { files: [new File([content], name)] } });
const press = (region: HTMLElement, name: string) => fireEvent.click(within(region).getByRole("button", { name }));
const exported = (document = DOCUMENT, draft: object = rehearsal) =>
  Response.json({ document, sha256: sha(document), draft });

async function readDraft(text: string, draft: object, ...later: Reply[]) {
  const sent = await workstation(Response.json({ sha256: sha(text), draft }), ...later);
  choose(check(), "Draft file", text, "private-name.json");
  press(check(), "Read draft");
  await within(check()).findByText(/^Draft read:/);
  return sent;
}

it("runs nothing until a button is pressed and makes the rehearsal's draft for download", async () => {
  const answer = pending();
  const sent = await workstation(answer.answer);
  expect(sent).toEqual([]);
  press(make(), "Make draft");
  await waitFor(() => expect(within(make()).getByRole("status").textContent).toBe(`Making the draft… ${NO_STOP}`));
  await answer.settle(exported());
  await within(make()).findByText("Draft ready: Spot experiment, 50 steps.");
  expect(sent).toEqual([{ url: "/api/v1/experiments/export", body: { source: "rehearsal" } }]);
  expect(make().textContent).toContain("It carries the synthetic rehearsal: the built-in pack and 50 made-up hourly bars, not market data.");
  expect(make().textContent).toContain(sha(DOCUMENT));

  const saved: Blob[] = [];
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
    saved.push(blob as Blob);
    return "blob:draft";
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  press(make(), "Download draft");
  expect(click).toHaveBeenCalledTimes(1);
  expect(await saved[0].text()).toBe(DOCUMENT);
});

it("never shows or saves a draft whose text does not match the digest it came with", async () => {
  await workstation(Response.json({ document: DOCUMENT, sha256: A, draft: rehearsal }));
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toContain(UNAVAILABLE);
  expect(within(make()).queryByRole("button", { name: "Download draft" })).toBeNull();
  // The alert announces the outcome, so the status line says nothing more.
  expect(within(make()).getByRole("status").textContent).toBe("");
});

it("sends spot files and settings as text and never reuses a file chosen for another source", async () => {
  const sent = await workstation(exported(DOCUMENT, local));
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "event" } });
  choose(make(), "Pack file", '{"id":"event"}');
  choose(make(), "Data file", '{"observations":[]}');
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "spot" } });
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toContain("Choose the pack and the data files.");
  expect(sent).toEqual([]);

  choose(make(), "Pack file", '{"id":"mine"}');
  choose(make(), "Data file", '{"candles":[]}');
  fireEvent.change(within(make()).getByLabelText("Slippage multiplier"), { target: { value: "1.5" } });
  press(make(), "Make draft");
  await within(make()).findByText("Draft ready: Spot experiment, 50 steps.");
  expect(sent[0].body).toEqual({
    source: "spot",
    pack: '{"id":"mine"}',
    data: '{"candles":[]}',
    starting_cash: "10000",
    fee_bps: "40",
    slippage_bps: "5",
    slippage_mult: "1.5",
  });
  // Any change clears the draft, so a download always matches the settings shown.
  fireEvent.change(within(make()).getByLabelText("Starting cash"), { target: { value: "42" } });
  expect(within(make()).queryByRole("button", { name: "Download draft" })).toBeNull();
});

it("drops a draft that arrives after its settings changed", async () => {
  const late = pending();
  const sent = await workstation(late.answer);
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "spot" } });
  choose(make(), "Pack file", "{}");
  choose(make(), "Data file", "{}");
  press(make(), "Make draft");
  await waitFor(() => expect(sent).toHaveLength(1));
  fireEvent.change(within(make()).getByLabelText("Fee per side (basis points)"), { target: { value: "120" } });
  screen.getByText(LEFT);
  await late.settle(exported(DOCUMENT, local));
  expect(within(make()).queryByRole("button", { name: "Download draft" })).toBeNull();
  expect(within(make()).getByRole("status").textContent).toBe("");
});

it("tidies typed settings, and names a setting the library would refuse and what to type there", async () => {
  const sent = await workstation(exported(DOCUMENT, local));
  const type = (label: string, value: string) =>
    fireEvent.change(within(make()).getByLabelText(label), { target: { value } });
  type("Experiment", "spot");
  choose(make(), "Pack file", "{}");
  choose(make(), "Data file", "{}");
  const cash = "Starting cash: type a number above 0, such as 10000 or 2500.5, with no thousands separators.";
  const fee = "Fee per side (basis points): type a whole number from 0 to 10000, such as 40 for 0.40%.";
  const cases = [
    ["Starting cash", "10000", ["10,000", "0", "-5", ".5"], cash],
    ["Starting cash", "10000", ["1" + "0".repeat(21)], "Starting cash: type at most 100000000000000000000."],
    ["Fee per side (basis points)", "40", ["40.5", "-1", "1,000"], fee],
    ["Slippage (basis points)", "5", ["10001"], "Slippage (basis points): type a whole number from 0 to 10000, such as 5."],
    [
      "Slippage multiplier",
      "1",
      ["1,5", "-1"],
      "Slippage multiplier: type a number of 0 or more, such as 1 or 1.5, with no thousands separators.",
    ],
    ["Slippage multiplier", "1", ["2000"], "Slippage (basis points) times the slippage multiplier must be below 10000."],
  ] as const;
  for (const [label, valid, values, words] of cases) {
    for (const value of values) {
      type(label, value);
      press(make(), "Make draft");
      expect((await within(make()).findByRole("alert")).textContent).toBe(words);
    }
    type(label, valid);
  }
  expect(sent).toEqual([]);

  // Spaces and a fraction's trailing zeros go, as text.
  type("Starting cash", " 10000.50 ");
  type("Fee per side (basis points)", "40.0");
  type("Slippage multiplier", "1.50");
  press(make(), "Make draft");
  await within(make()).findByText("Draft ready: Spot experiment, 50 steps.");
  expect(sent[0].body).toMatchObject({ starting_cash: "10000.5", fee_bps: "40", slippage_bps: "5", slippage_mult: "1.5" });
});

it("drops the answer when the panel closes, and says an earlier command may still be finishing until one is answered", async () => {
  const dropped = pending();
  await workstation(dropped.answer, busy(), exported());
  const disclosure = screen.getByText("Share or verify an experiment");
  press(make(), "Make draft");
  fireEvent.click(disclosure);
  await waitFor(() => expect(screen.queryByRole("region", { name: "Make a draft to share" })).toBeNull());
  await dropped.settle(exported());
  fireEvent.click(disclosure);

  await screen.findByText(LEFT);
  expect(within(make()).getByRole("status").textContent).toBe("");
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toBe(
    "An earlier command is still finishing on this workstation, and its answer will not be shown. Try again when it ends.",
  );
  press(make(), "Make draft");
  await within(make()).findByText("Draft ready: Spot experiment, 50 steps.");
  expect(screen.queryByText(LEFT)).toBeNull();
});

it("sends one command however often a busy button is pressed", async () => {
  const made = pending();
  const read = pending();
  const checked = pending();
  const sent = await workstation(made.answer, read.answer, checked.answer);
  press(make(), "Make draft");
  press(make(), "Make draft");
  await made.settle(exported());
  await within(make()).findByText("Draft ready: Spot experiment, 50 steps.");
  choose(check(), "Draft file", DOCUMENT);
  press(check(), "Read draft");
  // Read sends once the file is read, so press again after that.
  await waitFor(() => expect(sent).toHaveLength(2));
  press(check(), "Read draft");
  await read.settle(Response.json({ sha256: sha(DOCUMENT), draft: rehearsal }));
  await within(check()).findByText(/^Draft read:/);
  press(check(), "Verify draft");
  press(check(), "Verify draft");
  await checked.settle(Response.json({ sha256: sha(DOCUMENT), result: verified }));
  await within(check()).findByText("Verified: all 50 steps reproduce on this workstation.");
  expect(sent.map((request) => request.url.split("/").pop())).toEqual(["export", "inspect", "verify"]);
});

it("reads a draft's exact bytes, says it is not verified, and verifies only when asked", async () => {
  // A byte order mark stays, so the workstation reads and names the file's exact bytes.
  const bytes = new Uint8Array([0xef, 0xbb, 0xbf, ...new TextEncoder().encode(DOCUMENT)]);
  const text = "\ufeff" + DOCUMENT;
  expect(sha(text)).toBe(sha(bytes));
  const sent = await workstation(
    Response.json({ sha256: sha(bytes), draft: rehearsal }),
    Response.json({ sha256: sha(bytes), result: verified }),
  );
  fireEvent.change(within(check()).getByLabelText("Draft file"), {
    target: { files: [new File([bytes], "private-name.json")] },
  });
  press(check(), "Read draft");
  await within(check()).findByText("Draft read: Spot experiment, 50 steps. Not verified.");
  expect(sent).toEqual([{ url: "/api/v1/experiments/inspect", body: { document: text } }]);
  expect(check().textContent).toContain(sha(bytes));
  expect(check().textContent).not.toContain("private-name.json");

  press(check(), "Verify draft");
  await within(check()).findByText("Verified: all 50 steps reproduce on this workstation.");
  expect(sent[1]).toEqual({ url: "/api/v1/experiments/verify", body: { document: text } });
  expect(check().textContent).toContain("Synthetic rehearsal data, not market performance.");
});

it("shows nothing for an answer about other bytes than the file chosen", async () => {
  await workstation(Response.json({ sha256: A, draft: rehearsal }));
  choose(check(), "Draft file", DOCUMENT);
  press(check(), "Read draft");
  expect((await within(check()).findByRole("alert")).textContent).toContain(UNAVAILABLE);
  expect(within(check()).queryByRole("button", { name: "Verify draft" })).toBeNull();
});

it("numbers the first mismatch from zero, as the draft does, and names its group and both values", async () => {
  await readDraft(DOCUMENT, rehearsal, Response.json({
    sha256: sha(DOCUMENT),
    result: { status: "mismatch", group: "cash", index: 7, expected: step("777"), actual: step("9990.5") },
  }));
  press(check(), "Verify draft");
  await within(check()).findByText("Does not verify. First mismatch at step 7: cash.");
  expect(check().textContent).toContain("Steps count from 0, as in the draft.");
  expect(check().textContent).toContain("Cash in the draft: 777. In this rerun: 9990.5.");
  expect(check().textContent).not.toContain("Verified");
});

it("names a difference that belongs to no step without a step number", async () => {
  const engine = (version: string, lock = A) => ({ version, python: "3.13", uv_lock_sha256: lock });
  for (const [expected, actual, words] of [
    [engine("1.2.0"), engine("1.3.0"), "Draft: Krellbot 1.2.0 on Python 3.13. Here: Krellbot 1.3.0 on Python 3.13."],
    [engine("1.2.0"), engine("1.2.0", B), "Both use Krellbot 1.2.0 on Python 3.13. Only the dependency lock differs."],
  ] as const) {
    await readDraft(DOCUMENT, rehearsal, Response.json({
      sha256: sha(DOCUMENT),
      result: { status: "mismatch", group: "engine", index: null, expected, actual },
    }));
    press(check(), "Verify draft");
    await within(check()).findByText(/^Does not verify\. The draft was recorded with another engine/);
    expect(check().textContent).toContain(words);
    expect(check().textContent).not.toMatch(/step \d/);
    cleanup();
  }
});

it("shows a refusal as not verified, in the workstation's words", async () => {
  const message = "This data overlaps a holdout locked on this workstation, so it was not verified.";
  await readDraft(DOCUMENT, rehearsal, Response.json({
    sha256: sha(DOCUMENT),
    result: { status: "refused", group: null, index: null, expected: null, actual: null, reason: "holdout_overlap", message },
  }));
  press(check(), "Verify draft");
  await within(check()).findByText("Not verified: this workstation refused the rerun.");
  expect(check().textContent).toContain(message);
  expect(check().textContent).not.toContain("Verified:");
});

it("never shows a verification that is not the verifier's answer for the draft that was read", async () => {
  const mismatch = (group: string, index: number | null, expected: object | null, actual: object | null) =>
    ({ status: "mismatch", group, index, expected, actual });
  for (const [sha256, result] of [
    [sha(DOCUMENT), { ...verified, count: 49 }],
    [A, verified],
    [sha(DOCUMENT), { ...verified, note: "extra" }],
    [sha(DOCUMENT), mismatch("volume", null, null, null)],
    // Only a step that one side lacks is a count mismatch.
    [sha(DOCUMENT), mismatch("cash", 7, null, step("1"))],
    [sha(DOCUMENT), mismatch("count", 50, step("1"), step("1"))],
  ] as const) {
    await readDraft(DOCUMENT, rehearsal, Response.json({ sha256, result }));
    press(check(), "Verify draft");
    expect((await within(check()).findByRole("alert")).textContent).toContain(UNAVAILABLE);
    expect(check().textContent).not.toMatch(/Verified:|Does not verify/);
    cleanup();
  }
});

it("asks for the original files of a draft that does not carry them and sends them with its bytes", async () => {
  const sent = await readDraft(DOCUMENT, local, Response.json({ sha256: sha(DOCUMENT), result: verified }));
  expect(check().textContent).toContain("It needs its original pack and data.");
  press(check(), "Verify draft");
  expect((await within(check()).findByRole("alert")).textContent).toContain("Choose the pack and the data files.");
  // The alert announces the outcome, so the status line does not repeat that the draft was read.
  expect(within(check()).getByRole("status").textContent).toBe("");
  expect(sent).toHaveLength(1);
  choose(check(), "Original pack file", '{"id":"mine"}');
  choose(check(), "Original data file", '{"candles":[]}');
  press(check(), "Verify draft");
  await within(check()).findByText("Verified: all 50 steps reproduce on this workstation.");
  expect(sent[1].body).toEqual({ document: DOCUMENT, pack: '{"id":"mine"}', data: '{"candles":[]}' });
  expect(check().textContent).not.toContain("Synthetic rehearsal data");
});

it("never sends one draft's original files with another draft", async () => {
  const other = '{"draft":{"other":true}}';
  const sent = await readDraft(DOCUMENT, local, Response.json({ sha256: sha(other), draft: local }));
  choose(check(), "Original pack file", '{"id":"mine"}');
  choose(check(), "Original data file", '{"candles":[]}');
  choose(check(), "Draft file", other, "other.json");
  press(check(), "Read draft");
  await within(check()).findByText(/^Draft read:/);
  press(check(), "Verify draft");
  expect((await within(check()).findByRole("alert")).textContent).toContain("Choose the pack and the data files.");
  expect(sent.map((request) => request.url)).toEqual(["/api/v1/experiments/inspect", "/api/v1/experiments/inspect"]);
});

it("clears old answers when the draft file changes and drops a verdict that arrives after", async () => {
  const late = pending();
  await readDraft(DOCUMENT, rehearsal, late.answer);
  press(check(), "Verify draft");
  await waitFor(() => expect(within(check()).getByRole("status").textContent).toContain("Verifying the draft…"));
  choose(check(), "Draft file", "{}", "other.json");
  expect(within(check()).queryByText(/^Draft read:/)).toBeNull();
  expect(within(check()).queryByRole("button", { name: "Verify draft" })).toBeNull();
  screen.getByText(LEFT);
  await late.settle(Response.json({ sha256: sha(DOCUMENT), result: verified }));
  expect(check().textContent).not.toContain("Verified:");
  expect(within(check()).getByRole("status").textContent).toBe("");
});

it("refuses a file over its limit before reading it, or one that is not UTF-8 text, and sends neither", async () => {
  const sent = await workstation();
  const large = (size: number) => {
    const file = new File(["{}"], "large.json");
    Object.defineProperty(file, "size", { value: size });
    return file;
  };
  const draft = large(24 * 1024 * 1024 + 1);
  const arrayBuffer = vi.spyOn(draft, "arrayBuffer");
  fireEvent.change(within(check()).getByLabelText("Draft file"), { target: { files: [draft] } });
  press(check(), "Read draft");
  expect((await within(check()).findByRole("alert")).textContent).toBe(TOO_LARGE);
  expect(arrayBuffer).not.toHaveBeenCalled();
  // A pack has its own, smaller limit.
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "event" } });
  fireEvent.change(within(make()).getByLabelText("Pack file"), { target: { files: [large(1024 * 1024 + 1)] } });
  choose(make(), "Data file", "{}");
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toBe(TOO_LARGE);

  choose(check(), "Draft file", new Uint8Array([0x7b, 0xff, 0x7d]));
  press(check(), "Read draft");
  expect((await within(check()).findByRole("alert")).textContent).toBe("Choose a JSON file saved as UTF-8 text.");
  expect(sent).toEqual([]);
});

it("says a read-only Tailscale session cannot make drafts, and shows a route's fixed words as they are", async () => {
  await workstation(Response.json({ code: "remote_read_only", message: "Read-only session." }, { status: 403 }), busy());
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toContain(
    "This Tailscale session is read-only, so it can't make or check drafts. Use a local session on this computer.",
  );
  press(make(), "Make draft");
  await within(make()).findByText(BUSY);
});

// A spot pack's candles can be the dataset CSV Research saved (docs/experiments.md). These bytes are made up.
const CSV = "ts_ms,open,high,low,close,volume\r\n0,1E-8,2E-8,1E-8,2E-8,0E-8\r\n";
const JSON_FILES = ".json,application/json";
const CANDLE_FILES = ".json,application/json,.csv,text/csv";
const NOT_CANDLE_TEXT = "Choose a JSON or CSV file saved as UTF-8 text.";
const CSV_MARKET = "Krellbot can't tell which market or timeframe a CSV holds: it uses the pack's.";

it("offers a CSV only where a spot pack's candles go, and sends its exact text without its name", async () => {
  const sent = await workstation(exported(DOCUMENT, local));
  const accept = (label: string) => within(make()).getByLabelText(label).getAttribute("accept");
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "event" } });
  expect([accept("Pack file"), accept("Data file")]).toEqual([JSON_FILES, JSON_FILES]);
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "spot" } });
  expect([accept("Pack file"), accept("Data file")]).toEqual([JSON_FILES, CANDLE_FILES]);
  expect(make().textContent).toContain("If the pack lists one market, the dataset CSV Research saved for it at");
  expect(make().textContent).toContain(CSV_MARKET);
  choose(make(), "Pack file", '{"id":"mine"}');
  // Its line breaks and a byte order mark reach the workstation as they are, for its own checks.
  choose(make(), "Data file", "\ufeff" + CSV, "kraken-SUIUSD-1h.csv");
  press(make(), "Make draft");
  await within(make()).findByText("Draft ready: Spot experiment, 50 steps.");
  expect(sent[0].body.data).toBe("\ufeff" + CSV);
  expect(JSON.stringify(sent)).not.toContain("SUIUSD");
});

it("takes a spot draft's original candles as JSON or CSV, and a prediction draft's as JSON only", async () => {
  const other = '{"draft":{"other":true}}';
  const sent = await readDraft(
    DOCUMENT,
    local,
    Response.json({ sha256: sha(DOCUMENT), result: verified }),
    Response.json({ sha256: sha(other), draft: { ...local, kind: "event_contract" } }),
  );
  const accept = (label: string) => within(check()).getByLabelText(label).getAttribute("accept");
  expect([accept("Original pack file"), accept("Original data file")]).toEqual([JSON_FILES, CANDLE_FILES]);
  expect(check().textContent).toContain(
    "or the dataset CSV Research saved if the pack lists one market and the draft was made at the pack's timeframe.",
  );
  expect(check().textContent).toContain(CSV_MARKET);
  choose(check(), "Original pack file", '{"id":"mine"}');
  choose(check(), "Original data file", new Uint8Array([0x74, 0xff, 0x0a]), "data.csv");
  press(check(), "Verify draft");
  expect((await within(check()).findByRole("alert")).textContent).toBe(NOT_CANDLE_TEXT);
  choose(check(), "Original data file", CSV, "kraken-SUIUSD-1h.csv");
  press(check(), "Verify draft");
  await within(check()).findByText("Verified: all 50 steps reproduce on this workstation.");
  expect(sent[1].body).toEqual({ document: DOCUMENT, pack: '{"id":"mine"}', data: CSV });

  choose(check(), "Draft file", other, "other.json");
  press(check(), "Read draft");
  await within(check()).findByText(/^Draft read:/);
  expect([accept("Original pack file"), accept("Original data file")]).toEqual([JSON_FILES, JSON_FILES]);
  expect(check().textContent).not.toContain("CSV");
});

it("asks for a JSON or CSV file only when a spot pack's candle file is not UTF-8 text", async () => {
  const sent = await workstation();
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "spot" } });
  choose(make(), "Pack file", "{}");
  choose(make(), "Data file", new Uint8Array([0x74, 0xff, 0x0a]), "data.csv");
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toBe(NOT_CANDLE_TEXT);
  choose(make(), "Pack file", new Uint8Array([0x7b, 0xff, 0x7d]));
  choose(make(), "Data file", CSV, "data.csv");
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toBe("Choose a JSON file saved as UTF-8 text.");
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "event" } });
  choose(make(), "Pack file", "{}");
  choose(make(), "Data file", new Uint8Array([0x7b, 0xff, 0x7d]));
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toBe("Choose a JSON file saved as UTF-8 text.");
  expect(sent).toEqual([]);
});
