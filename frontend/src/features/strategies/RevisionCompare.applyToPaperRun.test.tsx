/**
 * Apply a saved revision to the paper run it was compared with, in one
 * confirmed step (M31.6).
 *
 * The comparison with what runs now (M31.2) offers the apply only on a paper
 * run, only for a revision validated to run, and only once its diff is shown
 * and changes something other than the markets or timeframe (those need a
 * stop and a start). Nothing is sent until the person confirms, and the apply
 * names the running revision whose changes were shown, the only one it may
 * replace. Each typed refusal says, in plain words, that nothing was changed
 * and what to do; the code stays under a closed Details. A live run gets no
 * apply.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LibraryClient, OwnedDraftSummary, OwnedRevisionBytes, RunningRevision } from "./libraryClient";
import {
  RevisionCompare,
  applyRevisionOverHttp,
  readApplyAnswer,
  type ApplyRevisionAnswer,
  type ApplyToPaperRun,
} from "./RevisionCompare";

vi.mock("../../session", () => ({ getCsrf: () => "csrf-for-tests" }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const RUNNING_ID = "a".repeat(64);
const DRAFT_ID = "b".repeat(64);
const OTHER_RUNNING_ID = "c".repeat(64);

const runningPack = {
  schema_version: 1,
  id: "trend-follow",
  version: "1.0.0",
  label: "Trend follow",
  author: "tests",
  timeframe: "1h",
  indicators: { sma: { fn: "sma", src: "close", len: 20 } },
  entry: ["close", ">", "sma"],
  exit: ["close", "<", "sma"],
  risk: { max_account_pct: 25, stop: { type: "pct", pct: 5 } },
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
};

// Rules, stop, size, version and label change; the markets and timeframe don't.
const tunedPack = {
  ...runningPack,
  version: "1.1.0",
  label: "Trend follow tuned",
  indicators: { sma: { fn: "sma", src: "close", len: 30 } },
  risk: { max_account_pct: 10, stop: { type: "pct", pct: 3 } },
};

const EFFECT =
  "Applying stops the paper run on Kraken · SUI/USD and starts it again with this revision, in one step: the " +
  "re-arm each change above takes effect from.";
const KEEPS =
  "Anything the run holds stays its own, and so does any stop resting for it. The switch buys, sells and " +
  "cancels nothing, and never lowers a resting stop. Its paper balance, its daily loss limit and any hold on new " +
  "buys stay as they are.";
const APPLIED =
  "Applied. The paper run on Kraken · SUI/USD now uses this revision. Anything it holds is still the run's own.";
const RESTART =
  "This revision changes the market or timeframe, so it can't be applied to the paper run on Kraken · SUI/USD. " +
  "To use it there, stop the run and start it again with this revision.";
const UNKNOWN =
  "Krellbot couldn't confirm whether this revision was applied to the run on Kraken · SUI/USD. Check what runs " +
  "there before you try again.";

function summary(overrides: Partial<OwnedDraftSummary> = {}): OwnedDraftSummary {
  return {
    revision_id: DRAFT_ID,
    strategy_id: "trend-follow",
    parent_revision_id: null,
    state: "validated",
    runnable: true,
    created_at: "2026-12-10T10:00:00Z",
    id: "trend-follow",
    label: "Trend follow tuned",
    pair: "SUIUSD",
    timeframe: "1h",
    ...overrides,
  };
}

function run(overrides: Partial<RunningRevision> = {}): RunningRevision {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    revision_id: RUNNING_ID,
    reason: null,
    ...overrides,
  };
}

type FakeClient = LibraryClient & {
  getJson: ReturnType<typeof vi.fn>;
  listRunning: ReturnType<typeof vi.fn>;
};

/** `reads` are what each read of the runs answers, in turn; the last one repeats. */
function clientWith(
  reads: RunningRevision[][],
  packs: Record<string, Record<string, unknown>> = { [RUNNING_ID]: runningPack, [DRAFT_ID]: tunedPack },
): FakeClient {
  let call = 0;
  return {
    listOwned: vi.fn(),
    getJson: vi.fn((revisionId: string): Promise<OwnedRevisionBytes> => {
      const pack = packs[revisionId];
      if (!pack) {
        return Promise.reject(new Error("library open failed: 404"));
      }
      return Promise.resolve({ revision_id: revisionId, state: "validated", bytes: JSON.stringify(pack) });
    }),
    listRunning: vi.fn((): Promise<RunningRevision[]> => {
      const answer = reads[Math.min(call, reads.length - 1)];
      call += 1;
      return Promise.resolve(answer);
    }),
  };
}

function applyAnswering(answer: ApplyRevisionAnswer) {
  return vi.fn<ApplyToPaperRun>(() => Promise.resolve(answer));
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void; reject: (err: unknown) => void } {
  let resolve: (value: T) => void = () => undefined;
  let reject: (err: unknown) => void = () => undefined;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function renderCompare(client: LibraryClient, apply?: ApplyToPaperRun, row: OwnedDraftSummary = summary()) {
  return render(<RevisionCompare client={client} rows={[row]} row={row} applyToPaperRun={apply} />);
}

async function openRunningDiff(rows: number): Promise<void> {
  fireEvent.click(screen.getByTestId("revision-compare-mode-running"));
  await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(rows));
}

function regionButtons(): Array<string | null> {
  return within(screen.getByTestId("revision-compare"))
    .getAllByRole("button")
    .map((button) => button.textContent);
}

async function confirmApply(): Promise<void> {
  fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
  await act(async () => {
    fireEvent.click(screen.getByTestId("revision-compare-apply-go"));
  });
}

describe("RevisionCompare — apply this revision to the paper run, in one confirmed step", () => {
  it("offers the apply once the diff is shown, and sends nothing until the person confirms", async () => {
    const apply = applyAnswering({ outcome: "applied" });
    renderCompare(clientWith([[run()]]), apply);
    await openRunningDiff(5);

    expect(regionButtons()).toEqual(["Two saved revisions", "This revision and what runs", "Apply to the paper run"]);
    expect(screen.getByTestId("revision-compare-running-note").textContent).toBe(
      "Compare this revision with the one a run uses now, field by field, and see when each change would take " +
        "effect. Nothing changes a paper run until you apply this revision to it and confirm.",
    );
    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on paper on Kraken · SUI/USD. Nothing changes that run until you apply this revision and confirm.",
    );

    fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    const question = screen.getByTestId("revision-compare-apply-confirm");
    const heading = within(question).getByRole("heading");
    expect(heading.textContent).toBe("Apply this revision to the paper run on Kraken · SUI/USD?");
    expect(document.activeElement).toBe(heading);
    expect(screen.getByRole("region", { name: "Apply this revision to the paper run on Kraken · SUI/USD?" })).toBe(
      question,
    );
    expect(screen.getByTestId("revision-compare-apply-effect").textContent).toBe(EFFECT);
    expect(screen.getByTestId("revision-compare-apply-keeps").textContent).toBe(KEEPS);
    expect(within(question).getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Apply this revision",
      "Cancel",
    ]);
    // The question is open: nothing sent, and the diff it confirms stays in view.
    expect(screen.queryByTestId("revision-compare-apply-open")).toBeNull();
    expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(5);
    expect(apply).not.toHaveBeenCalled();

    await act(async () => {
      fireEvent.click(screen.getByTestId("revision-compare-apply-go"));
    });
    // The run, this revision, and the running revision whose changes the person saw: only that one is replaced.
    expect(apply).toHaveBeenCalledExactlyOnceWith({
      venue: "kraken",
      pair: "SUIUSD",
      revisionId: DRAFT_ID,
      runningRevisionId: RUNNING_ID,
    });
  });

  it("says Applying while it waits, with both answers disabled, and never sends twice", async () => {
    const answer = deferred<ApplyRevisionAnswer>();
    const apply = vi.fn<ApplyToPaperRun>(() => answer.promise);
    renderCompare(clientWith([[run()], [run({ revision_id: DRAFT_ID })]]), apply);
    await openRunningDiff(5);

    fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    fireEvent.click(screen.getByTestId("revision-compare-apply-go"));
    const go = screen.getByTestId("revision-compare-apply-go") as HTMLButtonElement;
    const cancel = screen.getByTestId("revision-compare-apply-cancel") as HTMLButtonElement;
    expect(go.textContent).toBe("Applying…");
    expect(go.disabled).toBe(true);
    expect(cancel.disabled).toBe(true);
    fireEvent.click(go);
    expect(apply).toHaveBeenCalledTimes(1);

    await act(async () => {
      answer.resolve({ outcome: "applied" });
    });
    expect(screen.getByTestId("revision-compare-apply-applied").textContent).toBe(APPLIED);
  });

  it("sends one apply for two clicks that land before the screen updates", async () => {
    const answer = deferred<ApplyRevisionAnswer>();
    const apply = vi.fn<ApplyToPaperRun>(() => answer.promise);
    renderCompare(clientWith([[run()]]), apply);
    await openRunningDiff(5);

    fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    const go = screen.getByTestId("revision-compare-apply-go") as HTMLButtonElement;
    act(() => {
      go.click();
      go.click();
    });
    expect(apply).toHaveBeenCalledTimes(1);
    await act(async () => {
      answer.resolve({ outcome: "refused", code: "tick_running", detail: "tick_running" });
    });
    // Answered: the run may be asked again.
    await act(async () => {
      fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("revision-compare-apply-go"));
    });
    expect(apply).toHaveBeenCalledTimes(2);
  });

  it("says it applied, then reads what runs again: this revision is the one running there", async () => {
    const client = clientWith([[run()], [run({ revision_id: DRAFT_ID })]]);
    renderCompare(client, applyAnswering({ outcome: "applied" }));
    await openRunningDiff(5);

    await confirmApply();
    const applied = screen.getByTestId("revision-compare-apply-applied");
    expect(applied.getAttribute("role")).toBe("status");
    expect(applied.textContent).toBe(APPLIED);

    await waitFor(() => expect(client.listRunning).toHaveBeenCalledTimes(2));
    const same = await screen.findByTestId("revision-compare-running-same");
    expect(same.textContent).toBe("This revision is the one running on Kraken · SUI/USD.");
    expect(screen.queryByTestId("revision-compare-running-change")).toBeNull();
    expect(screen.queryByTestId("revision-compare-apply-open")).toBeNull();
    expect(screen.getByTestId("revision-compare-apply-applied").textContent).toBe(APPLIED);
    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on paper on Kraken · SUI/USD. Nothing here changes that run.",
    );
    expect(regionButtons()).toEqual(["Two saved revisions", "This revision and what runs"]);
  });

  it("keeps the run the person picked when it reads what runs again", async () => {
    const coinbase = run({ venue: "coinbase", pair: "SUI-USD", revision_id: OTHER_RUNNING_ID });
    const client = clientWith(
      [[run(), coinbase], [run(), { ...coinbase, revision_id: DRAFT_ID }]],
      { [RUNNING_ID]: runningPack, [OTHER_RUNNING_ID]: runningPack, [DRAFT_ID]: tunedPack },
    );
    const apply = applyAnswering({ outcome: "applied" });
    renderCompare(client, apply);
    await openRunningDiff(5);

    const pick = screen.getByTestId("revision-compare-running-pick") as HTMLSelectElement;
    fireEvent.change(pick, { target: { value: pick.options[1].value } });
    await waitFor(() => expect(client.getJson).toHaveBeenCalledWith(OTHER_RUNNING_ID));
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(5));

    await confirmApply();
    expect(apply).toHaveBeenCalledExactlyOnceWith({
      venue: "coinbase",
      pair: "SUI-USD",
      revisionId: DRAFT_ID,
      runningRevisionId: OTHER_RUNNING_ID,
    });
    const same = await screen.findByTestId("revision-compare-running-same");
    expect(same.textContent).toBe("This revision is the one running on Coinbase · SUI/USD.");
    expect((screen.getByTestId("revision-compare-running-pick") as HTMLSelectElement).value).toBe(pick.options[1].value);
  });

  it("closes the question on Cancel, sends nothing and gives focus back to the apply control", async () => {
    const apply = applyAnswering({ outcome: "applied" });
    renderCompare(clientWith([[run()]]), apply);
    await openRunningDiff(5);

    fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    fireEvent.click(screen.getByTestId("revision-compare-apply-cancel"));
    expect(screen.queryByTestId("revision-compare-apply-confirm")).toBeNull();
    const opener = screen.getByTestId("revision-compare-apply-open");
    expect(document.activeElement).toBe(opener);
    expect(apply).not.toHaveBeenCalled();
  });

  const REFUSALS: ReadonlyArray<[string, string]> = [
    [
      "running_revision_changed",
      "The revision the run on Kraken · SUI/USD uses changed since this comparison was shown, so nothing was " +
        "changed. Check the changes shown now, then apply this revision again.",
    ],
    [
      "unresolved_order",
      "An order whose outcome isn't known yet holds new buys on Kraken, so nothing was changed. Resolve it in " +
        "Operations, under Unresolved orders, then apply this revision again.",
    ],
    [
      "position_not_journaled",
      "The paper wallet on Kraken holds a position the run on Kraken · SUI/USD bought that its journal doesn't " +
        "show, so nothing was changed: with this revision, the run could buy again while that position is held. " +
        "Try again once it's gone, for example after its stop fills.",
    ],
    [
      "entry_not_journaled",
      "The check that made the last buy of the run on Kraken · SUI/USD isn't in the journal, so nothing was " +
        "changed: with this revision, the run's next check could buy again on that bar. Try again after the run's " +
        "next check.",
    ],
    [
      "paper_wallet_unreadable",
      "Krellbot couldn't read the paper wallet on Kraken to check what the run holds, so nothing was changed. Try " +
        "again once that wallet can be read.",
    ],
    [
      "journal_unreadable",
      "Krellbot couldn't read the journal to check the run on Kraken · SUI/USD, so nothing was changed. Try again " +
        "once the journal can be read.",
    ],
    [
      "obligations_unavailable",
      "Krellbot couldn't check Kraken for unresolved orders, so nothing was changed. Check Unresolved orders in " +
        "Operations, then try again.",
    ],
    [
      "markets_changed",
      "This revision changes the markets the run trades, so nothing was changed. To use it on Kraken · SUI/USD, " +
        "stop the run and start it again with this revision.",
    ],
    [
      "timeframe_changed",
      "This revision changes the timeframe, so nothing was changed. To use it on Kraken · SUI/USD, stop the run " +
        "and start it again with this revision.",
    ],
    [
      "running_pack_unreadable",
      "Krellbot couldn't read or verify the revision the run on Kraken · SUI/USD uses, so nothing was changed. To " +
        "use this revision there, stop the run and start it again with this revision.",
    ],
    [
      "invalid_balance",
      "The run on Kraken · SUI/USD has no paper balance on record, so nothing was changed. To use this revision " +
        "there, stop the run and start it again with this revision.",
    ],
    ["tick_running", "A check is running on Kraken right now, so nothing was changed. Try again in a moment."],
    ["config_busy", "Another change to your runs was being saved, so nothing was changed. Try again in a moment."],
    ["kill_switch_engaged", "The kill switch is on, so nothing was changed. Release the kill switch first."],
    [
      "user_policy_denied",
      "Your Agents & limits settings don't allow paper arming, so nothing was changed. Turn on Allow paper arming " +
        "in Settings → Agents & limits first.",
    ],
    [
      "over_reserved",
      "With this revision's risk cap, your paper runs together would set aside more paper cash than there is, so " +
        "nothing was changed. Save a revision with a lower risk cap, or stop another paper run first.",
    ],
    [
      "minimum_not_met",
      "With this revision's risk cap, each entry from the run's paper balance would be too small to place, so " +
        "nothing was changed. Save a revision with a higher risk cap to use it there.",
    ],
    [
      "not_armed",
      "Nothing runs on Kraken · SUI/USD now, so nothing was changed. To use this revision there, start a paper run " +
        "with it.",
    ],
    [
      "stored_mode_not_paper",
      "The run on Kraken · SUI/USD isn't on paper, so nothing was changed. Only a paper run can switch revisions here.",
    ],
    ["revision_already_running", "This revision already runs on Kraken · SUI/USD, so nothing was changed."],
    ["different_strategy", "The run on Kraken · SUI/USD uses another strategy now, so nothing was changed."],
    [
      "invalid_pack",
      "Krellbot can't run this revision as it is saved, so nothing was changed. Open it in the editor and validate " +
        "it again.",
    ],
    [
      "legacy_pack_not_runnable",
      "Krellbot can't run this revision as it is saved, so nothing was changed. Open it in the editor and validate " +
        "it again.",
    ],
    [
      "pack_has_no_market",
      "Krellbot can't run this revision as it is saved, so nothing was changed. Open it in the editor and validate " +
        "it again.",
    ],
    [
      "draft_not_runnable",
      "Krellbot can't run this revision as it is saved, so nothing was changed. Open it in the editor and validate " +
        "it again.",
    ],
    ["draft_not_found", "This revision is no longer saved, so nothing was changed."],
    [
      "remote_read_only",
      "This Tailscale session can view but can't change anything, so nothing was changed. Apply this revision from " +
        "a local session.",
    ],
    [
      "http_403",
      "This page's session has ended, so nothing was changed. Reload the page, then apply this revision again.",
    ],
    ["invalid_request", "Krellbot refused to apply this revision to the run on Kraken · SUI/USD, so nothing was changed."],
    ["a_code_this_screen_does_not_know", "Krellbot refused to apply this revision to the run on Kraken · SUI/USD, so nothing was changed."],
  ];

  it.each(REFUSALS)("words the %s refusal in plain words, with the code only under Details", async (code, sentence) => {
    const client = clientWith([[run()]]);
    renderCompare(client, applyAnswering({ outcome: "refused", code, detail: code }));
    await openRunningDiff(5);

    await confirmApply();
    const refused = screen.getByTestId("revision-compare-apply-refused");
    expect(refused.getAttribute("role")).toBe("alert");
    expect(refused.textContent).toBe(sentence);
    expect(refused.textContent).toContain("nothing was changed");
    expect(refused.textContent).not.toContain(code);
    expect(refused.textContent).not.toMatch(/KQ-0|reservation|revision_id|_/);
    const details = screen.getByTestId("revision-compare-apply-refused-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toBe(`Details${code}`);

    // The run is read again; it still uses the revision it did, so its diff stays and the apply can be tried again.
    await waitFor(() => expect(client.listRunning).toHaveBeenCalledTimes(2));
    expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(5);
    expect(screen.queryByTestId("revision-compare-apply-applied")).toBeNull();
    expect(screen.getByTestId("revision-compare-apply-open").textContent).toBe("Apply to the paper run");
  });

  it("asks again from a refusal: the refusal goes once the person opens the question again", async () => {
    const apply = vi
      .fn<ApplyToPaperRun>()
      .mockResolvedValueOnce({ outcome: "refused", code: "tick_running", detail: "tick_running" })
      .mockResolvedValueOnce({ outcome: "applied" });
    renderCompare(clientWith([[run()], [run()], [run({ revision_id: DRAFT_ID })]]), apply);
    await openRunningDiff(5);

    await confirmApply();
    expect(screen.getByTestId("revision-compare-apply-refused").getAttribute("data-code")).toBe("tick_running");
    fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    expect(screen.queryByTestId("revision-compare-apply-refused")).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByTestId("revision-compare-apply-go"));
    });
    expect(apply).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("revision-compare-apply-applied").textContent).toBe(APPLIED);
  });

  it("compares again when the run switched revision meanwhile, and applies only over the revision shown now", async () => {
    // Another tab switched the run to a third revision after this comparison was shown.
    const switched = { ...runningPack, version: "1.0.1", risk: { max_account_pct: 25, stop: { type: "pct", pct: 4 } } };
    const client = clientWith([[run()], [run({ revision_id: OTHER_RUNNING_ID })], [run({ revision_id: DRAFT_ID })]], {
      [RUNNING_ID]: runningPack,
      [OTHER_RUNNING_ID]: switched,
      [DRAFT_ID]: tunedPack,
    });
    const apply = vi
      .fn<ApplyToPaperRun>()
      .mockResolvedValueOnce({ outcome: "refused", code: "running_revision_changed", detail: "running_revision_changed" })
      .mockResolvedValueOnce({ outcome: "applied" });
    const stopWas = (): string | null | undefined =>
      screen
        .getAllByTestId("revision-compare-running-change")
        .find((change) => change.getAttribute("data-path") === "risk.stop.pct")
        ?.querySelector('[data-testid="revision-compare-running-previous"]')?.textContent;
    renderCompare(client, apply);
    await openRunningDiff(5);
    expect(stopWas()).toBe("5");

    await confirmApply();
    expect(apply).toHaveBeenLastCalledWith({
      venue: "kraken",
      pair: "SUIUSD",
      revisionId: DRAFT_ID,
      runningRevisionId: RUNNING_ID,
    });
    expect(screen.getByTestId("revision-compare-apply-refused").getAttribute("data-code")).toBe(
      "running_revision_changed",
    );
    // What runs is read again, and this revision is compared with the revision the run uses now.
    await waitFor(() => expect(client.getJson).toHaveBeenCalledWith(OTHER_RUNNING_ID));
    await waitFor(() => expect(stopWas()).toBe("4"));
    expect(screen.getByTestId("revision-compare-running-details-running").textContent).toBe(OTHER_RUNNING_ID);

    await confirmApply();
    expect(apply).toHaveBeenLastCalledWith({
      venue: "kraken",
      pair: "SUIUSD",
      revisionId: DRAFT_ID,
      runningRevisionId: OTHER_RUNNING_ID,
    });
    expect(screen.getByTestId("revision-compare-apply-applied").textContent).toBe(APPLIED);
  });

  it("says it couldn't confirm the outcome when the answer is unknown, with the reason under Details", async () => {
    const client = clientWith([[run()]]);
    renderCompare(client, applyAnswering({ outcome: "unknown", detail: "apply answered 500 apply_failed" }));
    await openRunningDiff(5);

    await confirmApply();
    const unknown = screen.getByTestId("revision-compare-apply-unknown");
    expect(unknown.getAttribute("role")).toBe("alert");
    expect(unknown.textContent).toBe(UNKNOWN);
    expect(unknown.textContent).not.toContain("nothing was changed");
    const details = screen.getByTestId("revision-compare-apply-unknown-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("apply answered 500 apply_failed");
    await waitFor(() => expect(client.listRunning).toHaveBeenCalledTimes(2));
  });

  it("treats an apply that throws as an outcome it couldn't confirm", async () => {
    const apply = vi.fn<ApplyToPaperRun>().mockRejectedValue(new Error("network down"));
    renderCompare(clientWith([[run()]]), apply);
    await openRunningDiff(5);

    await confirmApply();
    expect(screen.getByTestId("revision-compare-apply-unknown").textContent).toBe(UNKNOWN);
    expect(screen.getByTestId("revision-compare-apply-unknown-details").textContent).toContain("network down");
  });

  it("shows an answer only on the run it was for", async () => {
    const coinbase = run({ venue: "coinbase", pair: "SUI-USD", revision_id: OTHER_RUNNING_ID });
    const client = clientWith([[run(), coinbase]], {
      [RUNNING_ID]: runningPack,
      [OTHER_RUNNING_ID]: runningPack,
      [DRAFT_ID]: tunedPack,
    });
    renderCompare(client, applyAnswering({ outcome: "refused", code: "unresolved_order", detail: "unresolved_order" }));
    await openRunningDiff(5);

    await confirmApply();
    expect(screen.getByTestId("revision-compare-apply-refused")).toBeTruthy();
    const pick = screen.getByTestId("revision-compare-running-pick") as HTMLSelectElement;
    fireEvent.change(pick, { target: { value: pick.options[1].value } });
    await waitFor(() => expect(client.getJson).toHaveBeenCalledWith(OTHER_RUNNING_ID));
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(5));
    expect(screen.queryByTestId("revision-compare-apply-refused")).toBeNull();
    expect(screen.getByTestId("revision-compare-apply-open")).toBeTruthy();

    fireEvent.change(pick, { target: { value: pick.options[0].value } });
    await waitFor(() => expect(screen.getByTestId("revision-compare-apply-refused")).toBeTruthy());
  });
});

describe("RevisionCompare — where the apply is not offered", () => {
  it("gives a live run no apply and keeps its text", async () => {
    const apply = applyAnswering({ outcome: "applied" });
    renderCompare(clientWith([[run({ mode: "live" })]]), apply);
    await openRunningDiff(5);

    expect(regionButtons()).toEqual(["Two saved revisions", "This revision and what runs"]);
    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running live on Kraken · SUI/USD. Nothing here changes the live run.",
    );
    expect(screen.getByTestId("revision-compare-running-note").textContent).toContain(
      "Nothing here arms, disarms or changes a run.",
    );
    expect(screen.getByTestId("revision-compare").textContent ?? "").not.toMatch(/apply/i);
    expect(apply).not.toHaveBeenCalled();
  });

  it("gives a run in any other mode no apply", async () => {
    renderCompare(clientWith([[run({ mode: "sandbox" })]]), applyAnswering({ outcome: "applied" }));
    await openRunningDiff(5);

    expect(regionButtons()).toEqual(["Two saved revisions", "This revision and what runs"]);
    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on Kraken · SUI/USD. Nothing here changes that run.",
    );
  });

  it("offers no apply for a revision that isn't validated to run", async () => {
    renderCompare(clientWith([[run()]]), applyAnswering({ outcome: "applied" }), summary({ runnable: false, state: "draft" }));
    await openRunningDiff(5);

    expect(regionButtons()).toEqual(["Two saved revisions", "This revision and what runs"]);
    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on paper on Kraken · SUI/USD. Nothing here changes that run.",
    );
    expect(screen.getByTestId("revision-compare-running-note").textContent).toContain(
      "Nothing here arms, disarms or changes a run.",
    );
    expect(screen.queryByTestId("revision-compare-apply-restart")).toBeNull();
  });

  it.each([
    ["markets", { ...tunedPack, markets: [{ venue: "kraken", pair: "ETHUSD" }] }],
    ["timeframe", { ...tunedPack, timeframe: "4h" }],
  ])("says to stop and start the run, with no apply, when the %s change", async (_field, draft) => {
    const apply = applyAnswering({ outcome: "applied" });
    renderCompare(clientWith([[run()]], { [RUNNING_ID]: runningPack, [DRAFT_ID]: draft }), apply);
    await openRunningDiff(6);

    expect(screen.getByTestId("revision-compare-apply-restart").textContent).toBe(RESTART);
    expect(regionButtons()).toEqual(["Two saved revisions", "This revision and what runs"]);
    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on paper on Kraken · SUI/USD. Nothing here changes that run.",
    );
    expect(apply).not.toHaveBeenCalled();
  });

  it("offers no apply while the diff is still being read", async () => {
    const running = deferred<OwnedRevisionBytes>();
    const client = clientWith([[run()]]);
    const readNow = client.getJson.getMockImplementation() as (id: string) => Promise<OwnedRevisionBytes>;
    client.getJson.mockImplementation((revisionId: string) =>
      revisionId === RUNNING_ID ? running.promise : readNow(revisionId),
    );
    renderCompare(client, applyAnswering({ outcome: "applied" }));
    fireEvent.click(screen.getByTestId("revision-compare-mode-running"));

    await screen.findByTestId("revision-compare-running-diff-loading");
    expect(screen.queryByTestId("revision-compare-apply-open")).toBeNull();
    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on paper on Kraken · SUI/USD. Nothing here changes that run.",
    );
    await act(async () => {
      running.resolve({ revision_id: RUNNING_ID, state: "validated", bytes: JSON.stringify(runningPack) });
    });
    expect(screen.getByTestId("revision-compare-apply-open")).toBeTruthy();
  });

  it("offers no apply when no field differs, when this revision already runs, or when the run's revision is unknown", async () => {
    const identical = clientWith([[run()]], { [RUNNING_ID]: runningPack, [DRAFT_ID]: runningPack });
    renderCompare(identical, applyAnswering({ outcome: "applied" }));
    fireEvent.click(screen.getByTestId("revision-compare-mode-running"));
    await screen.findByTestId("revision-compare-running-identical");
    expect(screen.queryByTestId("revision-compare-apply-open")).toBeNull();
    cleanup();

    renderCompare(clientWith([[run({ revision_id: DRAFT_ID })]]), applyAnswering({ outcome: "applied" }));
    fireEvent.click(screen.getByTestId("revision-compare-mode-running"));
    await screen.findByTestId("revision-compare-running-same");
    expect(screen.queryByTestId("revision-compare-apply-open")).toBeNull();
    cleanup();

    renderCompare(
      clientWith([[run({ revision_id: null, reason: "not a saved revision" })]]),
      applyAnswering({ outcome: "applied" }),
    );
    fireEvent.click(screen.getByTestId("revision-compare-mode-running"));
    await screen.findByTestId("revision-compare-running-unsaved");
    expect(screen.queryByTestId("revision-compare-apply-open")).toBeNull();
  });
});

describe("RevisionCompare — the apply's route", () => {
  function answering(status: number, body: unknown) {
    return vi.fn(async (_url: string, _init?: RequestInit) => ({
      status,
      ok: status >= 200 && status < 300,
      json: async (): Promise<unknown> => {
        if (body instanceof Error) {
          throw body;
        }
        return body;
      },
    }));
  }

  it("posts the run, the revision id and the running revision it was compared with, with the CSRF header, from the confirm only", async () => {
    const fetchMock = answering(200, {
      schema_version: "1",
      correlation_id: "",
      code: "revision_applied",
      ok: true,
      message: "applied trend-follow 1.1.0 on kraken SUIUSD",
      effect: "changed",
      revision_before: "1".repeat(64),
      revision_after: "2".repeat(64),
    });
    vi.stubGlobal("fetch", fetchMock);
    const row = summary();
    render(<RevisionCompare client={clientWith([[run()], [run({ revision_id: DRAFT_ID })]])} rows={[row]} row={row} />);
    await openRunningDiff(5);
    fireEvent.click(screen.getByTestId("revision-compare-apply-open"));
    expect(fetchMock).not.toHaveBeenCalled();

    await act(async () => {
      fireEvent.click(screen.getByTestId("revision-compare-apply-go"));
    });
    await screen.findByTestId("revision-compare-apply-applied");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/paper/apply-revision");
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("include");
    expect(init?.headers).toEqual({ "Content-Type": "application/json", "X-Krellbot-CSRF": "csrf-for-tests" });
    expect(JSON.parse(String(init?.body))).toEqual({
      venue: "kraken",
      pair: "SUIUSD",
      revision_id: DRAFT_ID,
      running_revision_id: RUNNING_ID,
    });
  });

  it.each<[string, number, unknown, ApplyRevisionAnswer]>([
    [
      "an applied revision",
      200,
      { schema_version: "1", code: "revision_applied", ok: true, effect: "changed" },
      { outcome: "applied" },
    ],
    [
      "the command's typed refusal",
      200,
      { schema_version: "1", code: "unresolved_order", ok: false, effect: "refused" },
      { outcome: "refused", code: "unresolved_order", detail: "unresolved_order" },
    ],
    [
      "the route's refusal of the request",
      404,
      { schema_version: "1", ok: false, code: "draft_not_found", message: "no saved revision has that id" },
      { outcome: "refused", code: "draft_not_found", detail: "draft_not_found" },
    ],
    [
      "a revision that isn't runnable",
      403,
      { schema_version: "1", ok: false, code: "draft_not_runnable", message: "that revision is not validated to run" },
      { outcome: "refused", code: "draft_not_runnable", detail: "draft_not_runnable" },
    ],
    [
      "a bad request",
      400,
      { schema_version: "1", ok: false, code: "invalid_request", message: "send venue, pair and revision_id" },
      { outcome: "refused", code: "invalid_request", detail: "invalid_request" },
    ],
    [
      "a read-only Tailscale session",
      403,
      { code: "remote_read_only", detail: "Tailscale sessions are read-only." },
      { outcome: "refused", code: "remote_read_only", detail: "remote_read_only" },
    ],
    [
      "the state-change gate with no session",
      403,
      { detail: "session required" },
      { outcome: "refused", code: "http_403", detail: "403 session required" },
    ],
    [
      "a failed write",
      500,
      { schema_version: "1", ok: false, code: "apply_failed", message: "the revision could not be applied" },
      { outcome: "unknown", detail: "apply answered 500 apply_failed" },
    ],
    [
      "a success the screen can't read",
      200,
      { schema_version: "1", code: "armed", ok: true, effect: "changed" },
      { outcome: "unknown", detail: "apply answered 200 armed" },
    ],
    [
      "a refusal that doesn't say it refused",
      200,
      { schema_version: "1", code: "unresolved_order", ok: false },
      { outcome: "unknown", detail: "apply answered 200 unresolved_order" },
    ],
    ["a body that isn't JSON", 502, new SyntaxError("Unexpected token <"), { outcome: "unknown", detail: "apply answered 502" }],
    ["a 400 with no code", 400, { detail: "invalid body" }, { outcome: "unknown", detail: "apply answered 400" }],
  ])("reads %s", async (_what, status, body, expected) => {
    vi.stubGlobal("fetch", answering(status, body));
    await expect(
      applyRevisionOverHttp({ venue: "kraken", pair: "SUIUSD", revisionId: DRAFT_ID, runningRevisionId: RUNNING_ID }),
    ).resolves.toEqual(expected);
  });

  it("reads no answer as an outcome it couldn't confirm", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );
    await expect(
      applyRevisionOverHttp({ venue: "kraken", pair: "SUIUSD", revisionId: DRAFT_ID, runningRevisionId: RUNNING_ID }),
    ).resolves.toEqual({
      outcome: "unknown",
      detail: "Failed to fetch",
    });
  });

  it("never reads a refusal from a body that isn't an object", () => {
    expect(readApplyAnswer(200, null)).toEqual({ outcome: "unknown", detail: "apply answered 200" });
    expect(readApplyAnswer(403, ["remote_read_only"])).toEqual({ outcome: "unknown", detail: "apply answered 403" });
  });
});
