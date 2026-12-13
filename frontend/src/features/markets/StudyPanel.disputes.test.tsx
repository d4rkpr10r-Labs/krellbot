import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StudyPanel } from "./StudyPanel";
import examples from "./studyExamples.json";

vi.mock("../../session", () => ({ getCsrf: () => "csrf" }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function replayAnswer(answer: unknown) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    Response.json(url.endsWith("/inspect") ? examples.inspected : answer)));
  render(<StudyPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Frozen BTC studies" }));
  fireEvent.change(screen.getByLabelText("Study file"), { target: { files: [new File(["{}"], "study.json")] } });
  fireEvent.click(screen.getByRole("button", { name: "Inspect study file" }));
  await screen.findByRole("region", { name: /^Unverified study file/ });
  fireEvent.change(screen.getByLabelText("Cases file"), { target: { files: [new File(["[]"], "cases.json")] } });
  fireEvent.click(screen.getByRole("button", { name: "Replay this decision" }));
}

it("refuses claimed agreement with different requested quantity despite matching decision and sequence hashes", async () => {
  const answer = structuredClone(examples.reproduced);
  answer.draft.executions.spot.sequence[0].requested = "99";
  expect(answer.draft.decision_sha256).toBe(answer.local.decision_sha256);
  expect(answer.draft.executions.spot.sequence_sha256).toBe(answer.local.executions.spot.sequence_sha256);
  await replayAnswer(answer);
  await screen.findByRole("alert");
  expect(screen.queryByRole("region", { name: /reproduced in this home/ })).toBeNull();
  expect(screen.queryByText(/99 requested/)).toBeNull();
});

it("compares replay evidence without depending on object key order", async () => {
  const answer = structuredClone(examples.reproduced);
  const { effect, ...fields } = answer.draft;
  answer.draft = { effect, ...fields };
  await replayAnswer(answer);
  await screen.findByRole("region", { name: "Decision 1 · reproduced in this home" });
});

it.each([
  ["time", "at_ms", 1796256001001, "2026-12-03 00:00:01.001 UTC", "2026-12-03 00:00:01.000 UTC"],
  ["decision", "intent", "buy_no", "buy_no", "buy_yes"],
  ["decision", "limit", "0.55", "0.55", "0.5"],
  ["decision", "requested", "99", "99", "2"],
  ["quantity", "quantity", "3", "3", "2"],
  ["decision", "reason", "another_reason", "another_reason", "forecast_exceeds_estimated_cost"],
])("shows the exact %s difference at %s", async (group, key, value, rendered, original) => {
  const answer = structuredClone(examples.fill_mismatch_rerun);
  answer.draft = structuredClone(answer.local);
  const expected = answer.draft.executions.spot.sequence[1];
  const actual = answer.local.executions.spot.sequence[1];
  Object.assign(expected, { [key]: value });
  await replayAnswer({ ...answer, group, expected, actual });
  await screen.findByRole("region", { name: "Decision 1 · does not match" });
  expect(screen.getByText(`Study file: ${rendered}`)).toBeDefined();
  expect(screen.getByText(`This home: ${original}`)).toBeDefined();
});

it("shows the exact recorded fee models even when the cash balances match", async () => {
  const answer = structuredClone(examples.fill_mismatch_rerun);
  answer.draft = structuredClone(answer.local);
  const before = answer.draft.executions.spot;
  const after = answer.local.executions.spot;
  before.costs!.fee_model = "kalshi-fees-2026-12-13";
  await replayAnswer({
    ...answer, group: "replay", step: null,
    expected: { probability_yes: before.probability_yes, pack_sha256: before.pack_sha256,
      input_sha256: before.input_sha256, costs: before.costs },
    actual: { probability_yes: after.probability_yes, pack_sha256: after.pack_sha256,
      input_sha256: after.input_sha256, costs: after.costs },
  });
  await screen.findByRole("region", { name: "Decision 1 · does not match" });
  expect(screen.getByText("Study file: kalshi-fees-2026-12-13")).toBeDefined();
  expect(screen.getByText(`This home: ${after.costs!.fee_model}`)).toBeDefined();
});

it("refuses a returned difference when the two decision records agree", async () => {
  const answer = structuredClone(examples.fill_mismatch_rerun);
  answer.draft = structuredClone(answer.local);
  await replayAnswer(answer);
  await screen.findByRole("alert");
  expect(screen.queryByRole("region", { name: /does not match/ })).toBeNull();
});

it("does not expose a malformed reason from a replay dispute", async () => {
  const answer = structuredClone(examples.fill_mismatch_rerun);
  answer.expected.reason = "/private/draft";
  await replayAnswer(answer);
  await screen.findByRole("alert");
  expect(screen.queryByText(/private\/draft/)).toBeNull();
});


it("does not render private text in a purported fee model", async () => {
  const answer = structuredClone(examples.reproduced);
  answer.draft.executions.spot.costs!.fee_model = "/private/draft";
  answer.local.executions.spot.costs!.fee_model = "/private/draft";
  await replayAnswer(answer);
  await screen.findByRole("alert");
  expect(screen.queryByText(/private\/draft/)).toBeNull();
});
