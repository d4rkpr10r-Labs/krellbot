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
  await waitFor(() => expect(within(make()).getByRole("status").textContent).toBe("Making the draft…"));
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
  await workstation(late.answer);
  fireEvent.change(within(make()).getByLabelText("Experiment"), { target: { value: "spot" } });
  choose(make(), "Pack file", "{}");
  choose(make(), "Data file", "{}");
  press(make(), "Make draft");
  await waitFor(() => expect(within(make()).getByRole("status").textContent).toContain("Making the draft…"));
  fireEvent.change(within(make()).getByLabelText("Fee per side (basis points)"), { target: { value: "120" } });
  await late.settle(exported(DOCUMENT, local));
  expect(within(make()).queryByRole("button", { name: "Download draft" })).toBeNull();
  expect(within(make()).getByRole("status").textContent).toBe("");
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
  const engine = (version: string) => ({ version, python: "3.13", uv_lock_sha256: A });
  await readDraft(DOCUMENT, rehearsal, Response.json({
    sha256: sha(DOCUMENT),
    result: { status: "mismatch", group: "engine", index: null, expected: engine("1.2.0"), actual: engine("1.3.0") },
  }));
  press(check(), "Verify draft");
  await within(check()).findByText(/^Does not verify\. The draft was recorded with another engine/);
  expect(check().textContent).toContain("Draft: Krellbot 1.2.0 on Python 3.13. Here: Krellbot 1.3.0 on Python 3.13.");
  expect(check().textContent).not.toMatch(/step \d/);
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

it("never shows a verification that does not match the draft that was read", async () => {
  await readDraft(DOCUMENT, rehearsal, Response.json({ sha256: sha(DOCUMENT), result: { ...verified, count: 49 } }));
  press(check(), "Verify draft");
  expect((await within(check()).findByRole("alert")).textContent).toContain(UNAVAILABLE);
  expect(check().textContent).not.toContain("Verified:");
});

it("asks for the original files of a draft that does not carry them and sends them with its bytes", async () => {
  const sent = await readDraft(DOCUMENT, local, Response.json({ sha256: sha(DOCUMENT), result: verified }));
  expect(check().textContent).toContain("It needs its original pack and data.");
  press(check(), "Verify draft");
  expect((await within(check()).findByRole("alert")).textContent).toContain("Choose the pack and the data files.");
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
  await late.settle(Response.json({ sha256: sha(DOCUMENT), result: verified }));
  expect(check().textContent).not.toContain("Verified:");
  expect(within(check()).getByRole("status").textContent).toBe("");
});

it("refuses a file over its limit before reading it, in the workstation's words", async () => {
  const sent = await workstation();
  const file = new File(["{}"], "large.json");
  Object.defineProperty(file, "size", { value: 24 * 1024 * 1024 + 1 });
  const arrayBuffer = vi.spyOn(file, "arrayBuffer");
  fireEvent.change(within(check()).getByLabelText("Draft file"), { target: { files: [file] } });
  press(check(), "Read draft");
  expect((await within(check()).findByRole("alert")).textContent).toContain(
    "Each experiment file can hold at most 24 MiB, and a pack at most 1 MiB.",
  );
  expect(arrayBuffer).not.toHaveBeenCalled();
  expect(sent).toEqual([]);
});

it("says a read-only Tailscale session cannot make drafts, and shows a route's fixed words as they are", async () => {
  await workstation(
    Response.json({ code: "remote_read_only", message: "Read-only session." }, { status: 403 }),
    Response.json({ error: { code: "experiment_busy", message: "Another experiment command is still running. Try again when it ends." } }, { status: 409 }),
  );
  press(make(), "Make draft");
  expect((await within(make()).findByRole("alert")).textContent).toContain(
    "This Tailscale session is read-only, so it can't make or check drafts. Use a local session on this computer.",
  );
  press(make(), "Make draft");
  await within(make()).findByText("Another experiment command is still running. Try again when it ends.");
});
