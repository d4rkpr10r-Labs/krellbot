import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  MAX_STRATEGY_FILE_BYTES,
  SavedStrategyLibrary,
  createStrategyBundleClient,
  type BundleCommitResult,
  type BundleDryRun,
  type BundleRevisionReview,
  type LibraryClient,
  type OwnedDraftSummary,
  type StrategyBundleClient,
} from "./SavedStrategyLibrary";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const R1 = "1".repeat(64);
const R2 = "2".repeat(64);
const R3 = "3".repeat(64);
const PLAN = "a".repeat(64);
const FILE_TEXT = '{"bundle_schema":"1","strategy_id":"sma-cross"}';
// The engine's refusal while another review or commit runs (`import_in_progress`, 409).
const IMPORT_IN_PROGRESS =
  "Krellbot is already reviewing or importing a strategy file, so it did not read this one. " +
  "Nothing was saved. Wait until that is done, then choose this file again.";

function summary(overrides: Partial<OwnedDraftSummary> = {}): OwnedDraftSummary {
  return {
    revision_id: "rev-1",
    strategy_id: "trend-follow",
    parent_revision_id: null,
    state: "draft",
    runnable: false,
    created_at: "2026-10-07T10:00:00Z",
    id: "trend-follow",
    label: "Trend follow",
    pair: "SUIUSD",
    timeframe: "1h",
    ...overrides,
  };
}

function libraryClient(first: OwnedDraftSummary[], later?: OwnedDraftSummary[]): LibraryClient {
  const listOwned = vi.fn<() => Promise<OwnedDraftSummary[]>>().mockResolvedValueOnce(first);
  listOwned.mockResolvedValue(later ?? first);
  return { listOwned, getJson: vi.fn() };
}

function revision(overrides: Partial<BundleRevisionReview> = {}): BundleRevisionReview {
  return {
    revision_id: R1,
    parent_revision_id: null,
    created_at: "2026-03-02T00:00:00Z",
    created_at_kept: true,
    label: "SMA cross",
    pair: "BTC/USD",
    timeframe: "1h",
    action: "create",
    message: "",
    errors: [],
    errors_total: 0,
    ...overrides,
  };
}

function report(overrides: Partial<BundleDryRun> = {}): BundleDryRun {
  return {
    strategy_id: "sma-cross",
    plan_sha256: PLAN,
    revisions_on_this_machine: 0,
    revisions: [revision(), revision({ revision_id: R2, parent_revision_id: R1 })],
    receipts: [],
    unknown_fields: [],
    unknown_fields_total: 0,
    ...overrides,
  };
}

function saved(overrides: Partial<BundleCommitResult> = {}): BundleCommitResult {
  return {
    ok: true,
    strategy_id: "sma-cross",
    message: "",
    created: [R1, R2],
    already_here: [],
    not_created: [],
    not_usable: [],
    left_out: [],
    ...overrides,
  };
}

type FakeBundles = {
  exportBundle: ReturnType<typeof vi.fn<StrategyBundleClient["exportBundle"]>>;
  dryRun: ReturnType<typeof vi.fn<StrategyBundleClient["dryRun"]>>;
  commit: ReturnType<typeof vi.fn<StrategyBundleClient["commit"]>>;
};

function fakeBundles(dryRun: BundleDryRun = report(), committed: BundleCommitResult = saved()): FakeBundles {
  return {
    exportBundle: vi
      .fn<StrategyBundleClient["exportBundle"]>()
      .mockResolvedValue(new Blob(["{}\n"], { type: "application/json" })),
    dryRun: vi.fn<StrategyBundleClient["dryRun"]>().mockResolvedValue(dryRun),
    commit: vi.fn<StrategyBundleClient["commit"]>().mockResolvedValue(committed),
  };
}

async function renderLibrary(
  bundles: FakeBundles,
  rows: OwnedDraftSummary[] = [],
  later?: OwnedDraftSummary[],
): Promise<LibraryClient> {
  const client = libraryClient(rows, later);
  render(<SavedStrategyLibrary client={client} onReopen={vi.fn()} bundleClient={bundles} />);
  await waitFor(() => expect(screen.queryByTestId("library-loading")).toBeNull());
  return client;
}

function fileInput(): HTMLInputElement {
  return screen.getByLabelText("Import a strategy file") as HTMLInputElement;
}

function chooseStrategyFile(file = new File([FILE_TEXT], "sma-cross.strategy-bundle.json")): void {
  fireEvent.change(fileInput(), { target: { files: [file] } });
}

function decoded(bytes: ArrayBuffer): string {
  return new TextDecoder().decode(bytes);
}

/** Make the next dry run wait; the returned function answers it. */
function pendingDryRun(bundles: FakeBundles): (value: BundleDryRun) => void {
  let settle: (value: BundleDryRun) => void = () => {};
  bundles.dryRun.mockImplementation(
    () =>
      new Promise<BundleDryRun>((resolve) => {
        settle = resolve;
      }),
  );
  return (value) => {
    settle(value);
  };
}

/**
 * Wait until every file read the screen started before this call has
 * finished and what follows it has run. jsdom finishes file reads in the
 * order they began, so this read of its own ends after the screen's.
 */
async function afterFileReads(): Promise<void> {
  await new Promise<void>((resolve) => {
    const reader = new FileReader();
    reader.onloadend = () => {
      resolve();
    };
    reader.readAsArrayBuffer(new Blob(["{}"]));
  });
  await act(async () => {});
}

/**
 * Choose the strategy file and return its review once it is open and settled.
 *
 * The dry run answers from a promise, so React renders the review in one task
 * and runs its effects, which focus the review's heading, in the next one: in
 * between it only lets the browser draw the screen. A person cannot act in that
 * gap, since Cancel and Save are not on screen before it, but a test can. So the
 * answer lands inside `act`, which makes React finish both before the test goes
 * on. The heading is the element that took focus while the file was being read,
 * so its focus is checked here, not waited for.
 */
async function openReview(bundles: FakeBundles): Promise<HTMLElement> {
  const reviewsBefore = bundles.dryRun.mock.calls.length;
  chooseStrategyFile();
  await act(async () => {
    await vi.waitFor(() => expect(bundles.dryRun).toHaveBeenCalledTimes(reviewsBefore + 1));
    await bundles.dryRun.mock.results[reviewsBefore].value;
  });
  const review = screen.getByTestId("library-import-review");
  expect(document.activeElement).toBe(
    within(review).getByRole("heading", { name: /^Review sma-cross\.strategy-bundle\.json before saving$/ }),
  );
  return review;
}

describe("Export downloads one saved strategy as one file", () => {
  it("downloads <id>.strategy-bundle.json for the strategy whose Export was pressed", async () => {
    const bundles = fakeBundles();
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.download);
    });
    const blobs: Blob[] = [];
    vi.stubGlobal(
      "URL",
      class extends URL {
        static createObjectURL(blob: Blob): string {
          blobs.push(blob);
          return "blob:strategy-file";
        }
        static revokeObjectURL(): void {}
      },
    );
    await renderLibrary(bundles, [
      summary(),
      summary({ revision_id: "rev-9", strategy_id: "range-plan", id: "range-plan", label: "Range plan" }),
    ]);

    fireEvent.click(screen.getByRole("button", { name: "Export strategy range-plan to a file" }));

    await waitFor(() => expect(downloads).toEqual(["range-plan.strategy-bundle.json"]));
    expect(bundles.exportBundle).toHaveBeenCalledTimes(1);
    expect(bundles.exportBundle).toHaveBeenCalledWith("range-plan");
    expect(blobs).toHaveLength(1);
    expect(bundles.dryRun).not.toHaveBeenCalled();
    expect(bundles.commit).not.toHaveBeenCalled();
  });

  it("offers Export only for a strategy id the export route accepts", async () => {
    await renderLibrary(fakeBundles(), [
      summary(),
      summary({ revision_id: "rev-legacy", strategy_id: "", id: "", label: "Legacy" }),
    ]);

    const exports = screen.getAllByTestId("library-export-strategy");
    expect(exports.map((button) => button.getAttribute("aria-label"))).toEqual([
      "Export strategy trend-follow to a file",
    ]);
  });

  it("shows the API's own refusal when an export is refused", async () => {
    const bundles = fakeBundles();
    bundles.exportBundle.mockRejectedValue(
      new Error("Only spot strategies can be exported, and this one has no spot revision."),
    );
    await renderLibrary(bundles, [summary()]);

    fireEvent.click(screen.getByTestId("library-export-strategy"));

    const alert = await screen.findByTestId("library-export-error");
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toBe(
      "Export failed: Only spot strategies can be exported, and this one has no spot revision.",
    );
    expect((screen.getByTestId("library-export-strategy") as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("Importing a strategy file shows a dry run before anything is saved", () => {
  it("shows what the file would add and saves nothing until the person confirms", async () => {
    const bundles = fakeBundles(
      report({
        revisions_on_this_machine: 4,
        revisions: [
          revision(),
          revision({ revision_id: R2, parent_revision_id: R1, action: "exists" }),
          revision({ revision_id: R3, parent_revision_id: R2, label: "Tighter stop" }),
        ],
      }),
    );
    await renderLibrary(bundles);

    const review = await openReview(bundles);

    expect(bundles.dryRun).toHaveBeenCalledTimes(1);
    expect(decoded(bundles.dryRun.mock.calls[0][0])).toBe(FILE_TEXT);
    expect(bundles.commit).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(
      within(review).getByRole("heading", { name: /^Review .* before saving$/ }),
    );
    expect(screen.getByTestId("library-import-summary").textContent).toBe(
      "Nothing has been saved yet. This file holds 3 revisions of sma-cross: 2 would be new drafts, " +
        "1 already here, 0 left out. This computer already has 4 saved revisions of sma-cross.",
    );
    const rows = within(review).getAllByTestId("library-import-revision");
    expect(rows.map((row) => [row.getAttribute("data-revision-id"), row.getAttribute("data-action")])).toEqual([
      [R1, "create"],
      [R2, "exists"],
      [R3, "create"],
    ]);
    expect(rows[0].textContent).toContain("New draft");
    expect(rows[0].textContent).toContain("First revision");
    expect(rows[1].textContent).toContain("Already here");
    expect(rows[2].textContent).toContain(`After ${R2.slice(0, 12)}`);
    // Review rows are not saved-library rows.
    expect(screen.queryAllByTestId("library-row")).toHaveLength(0);

    const confirm = within(review).getByRole("button", { name: "Save 2 new drafts" });
    const effect = document.getElementById(confirm.getAttribute("aria-describedby") ?? "");
    expect(effect?.textContent).toBe(
      "Confirming saves 2 revisions of sma-cross as new drafts on this computer. " +
        "It does not start, arm or change any run, and it does not change your settings.",
    );
    expect(bundles.commit).not.toHaveBeenCalled();
  });

  it("commits the same bytes it reviewed, bound to the reviewed plan, and shows the new drafts", async () => {
    const bundles = fakeBundles();
    const client = await renderLibrary(bundles, [], [
      summary({ revision_id: R1, strategy_id: "sma-cross", id: "sma-cross", label: "SMA cross" }),
      summary({ revision_id: R2, strategy_id: "sma-cross", id: "sma-cross", label: "SMA cross" }),
    ]);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Save 2 new drafts" }));

    const status = await screen.findByTestId("library-import-saved");
    expect(status.getAttribute("role")).toBe("status");
    expect(status.textContent).toBe("Saved 2 new drafts of sma-cross on this computer. Nothing was armed or started.");
    // Shown from the commit's answer, so the effect that focuses it runs a task later.
    await waitFor(() => expect(document.activeElement).toBe(status));
    expect(bundles.commit).toHaveBeenCalledTimes(1);
    const [bytes, plan] = bundles.commit.mock.calls[0];
    expect(bytes).toBe(bundles.dryRun.mock.calls[0][0]);
    expect(decoded(bytes)).toBe(FILE_TEXT);
    expect(plan).toBe(PLAN);
    expect(screen.queryByTestId("library-import-review")).toBeNull();
    await waitFor(() => expect(screen.getAllByTestId("library-row")).toHaveLength(2));
    expect(client.listOwned).toHaveBeenCalledTimes(2);
  });

  it("keeps the confirm disabled while saving so one review is saved once", async () => {
    const bundles = fakeBundles();
    let finish: (result: BundleCommitResult) => void = () => {};
    bundles.commit.mockImplementation(
      () =>
        new Promise<BundleCommitResult>((resolve) => {
          finish = resolve;
        }),
    );
    await renderLibrary(bundles);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Save 2 new drafts" }));
    const busy = within(review).getByRole("button", { name: "Saving drafts…" }) as HTMLButtonElement;
    expect(busy.disabled).toBe(true);
    expect((within(review).getByTestId("library-import-cancel") as HTMLButtonElement).disabled).toBe(true);
    expect(fileInput().disabled).toBe(true);
    fireEvent.click(busy);
    expect(bundles.commit).toHaveBeenCalledTimes(1);

    finish(saved());
    await screen.findByTestId("library-import-saved");
    expect(fileInput().disabled).toBe(false);
  });

  it("Cancel closes the review, saves nothing and returns focus to the file picker", async () => {
    const bundles = fakeBundles();
    const client = await renderLibrary(bundles);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByTestId("library-import-review")).toBeNull();
    expect(document.activeElement).toBe(fileInput());
    expect(bundles.commit).not.toHaveBeenCalled();
    expect(client.listOwned).toHaveBeenCalledTimes(1);
  });

  it("drops a dry run that settles after the person cancelled it", async () => {
    const bundles = fakeBundles();
    let settle: (value: BundleDryRun) => void = () => {};
    bundles.dryRun.mockImplementation(
      () =>
        new Promise<BundleDryRun>((resolve) => {
          settle = resolve;
        }),
    );
    await renderLibrary(bundles);

    chooseStrategyFile();
    await screen.findByRole("heading", { name: "Reviewing sma-cross.strategy-bundle.json…" });
    await waitFor(() => expect(bundles.dryRun).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByTestId("library-import-cancel"));
    settle(report());
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.queryByTestId("library-import-review")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Save / })).toBeNull();
  });

  it("lists each left-out revision with its reason and check errors, and offers no save when nothing would be added", async () => {
    const bundles = fakeBundles(
      report({
        revisions: [
          revision({
            action: "left_out",
            message: "It does not pass the strategy checks.",
            errors: [{ field: "entry.[1]", message: "operand `ghost` is not a price field or a defined indicator" }],
            errors_total: 3,
          }),
          revision({
            revision_id: R2,
            parent_revision_id: R1,
            action: "left_out",
            message: "Its parent revision is left out.",
          }),
        ],
        unknown_fields: ["colour", "revisions[0].note"],
        unknown_fields_total: 3,
      }),
    );
    await renderLibrary(bundles);
    const review = await openReview(bundles);

    const reasons = within(review).getAllByTestId("library-import-left-out-reason");
    expect(reasons.map((reason) => reason.textContent)).toEqual([
      "It does not pass the strategy checks.",
      "Its parent revision is left out.",
    ]);
    const errors = within(review).getByRole("list", { name: `Strategy check errors for revision ${R1.slice(0, 12)}` });
    expect(errors.textContent).toContain("entry.[1]: operand `ghost` is not a price field or a defined indicator");
    expect(errors.textContent).toContain("and 2 more");
    expect(screen.getByTestId("library-import-unknown-fields").textContent).toBe(
      "Left out because Krellbot does not use them: colour, revisions[0].note, and 1 more.",
    );
    expect(screen.getByTestId("library-import-nothing-to-add").textContent).toBe(
      "Nothing in this file would be added, so there is nothing to save.",
    );
    expect(within(review).queryByTestId("library-import-confirm")).toBeNull();
    expect(within(review).getByRole("button", { name: "Close" })).toBeDefined();
    expect(bundles.commit).not.toHaveBeenCalled();
  });

  it("lists the file's research results for reference only, never as performance", async () => {
    const bundles = fakeBundles(
      report({
        receipts: [
          {
            index: 0,
            matched: true,
            message: "",
            revision_ids: [R1],
            venue: "kraken",
            pair: "BTC/USD",
            tf: "1h",
            from: "2026-01-01",
            to: "2026-02-01",
            run_record: "names_this_result",
          },
          {
            index: 1,
            matched: false,
            message: "Its pack hash matches no revision in the file.",
            revision_ids: [],
            venue: "kraken",
            pair: "BTC/USD",
            tf: "1h",
            from: "",
            to: "",
            run_record: "none",
          },
        ],
      }),
    );
    await renderLibrary(bundles);
    await openReview(bundles);

    const section = screen.getByTestId("library-import-receipts");
    expect(within(section).getByRole("heading", { name: "Research results in this file" })).toBeDefined();
    expect(section.textContent).toContain(
      "The file says these are simulated backtests stored on the computer that exported it.",
    );
    expect(section.textContent).toContain("not market performance.");
    expect(section.textContent).toContain("Krellbot did not re-run or check them here");
    expect(section.textContent).toContain("importing does not save them");
    expect(section.textContent).not.toMatch(/verified|live|profit|return|%/i);
    const receipts = within(section).getAllByTestId("library-import-receipt");
    expect(receipts.map((receipt) => receipt.textContent)).toEqual([
      `kraken BTC/USD 1h, 2026-01-01 to 2026-02-01, for revision ${R1.slice(0, 12)}. Its run record is in the file.`,
      "Entry 2 is left out: Its pack hash matches no revision in the file.",
    ]);
  });

  it("shows the API's refusal of a file and offers nothing to confirm", async () => {
    const bundles = fakeBundles();
    bundles.dryRun.mockRejectedValue(
      new Error('This is not a strategy file Krellbot can read: bundle_schema must be "1".'),
    );
    await renderLibrary(bundles);

    chooseStrategyFile();

    const alert = await screen.findByTestId("library-import-error");
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toBe(
      'This file was not imported: This is not a strategy file Krellbot can read: bundle_schema must be "1".',
    );
    // Shown from the dry run's answer, so the effect that focuses it runs a task later.
    await waitFor(() => expect(document.activeElement).toBe(alert));
    expect(screen.queryByTestId("library-import-review")).toBeNull();
    expect(bundles.commit).not.toHaveBeenCalled();
  });

  it("refuses a file over 16 MiB before reading it", async () => {
    const bundles = fakeBundles();
    await renderLibrary(bundles);
    const file = new File(["{}"], "huge.strategy-bundle.json");
    Object.defineProperty(file, "size", { value: MAX_STRATEGY_FILE_BYTES + 1 });

    chooseStrategyFile(file);

    const alert = await screen.findByTestId("library-import-error");
    expect(alert.textContent).toBe(
      "This file was not imported: The file is larger than a strategy file can be (16 MiB).",
    );
    expect(bundles.dryRun).not.toHaveBeenCalled();
  });

  it("says exactly which drafts were saved when an import stops part way", async () => {
    const bundles = fakeBundles(
      report({ revisions: [revision(), revision({ revision_id: R2, parent_revision_id: R1 }), revision({ revision_id: R3, parent_revision_id: R2 })] }),
      saved({
        ok: false,
        message: "The import stopped part way. The drafts listed as created were saved; the ones listed as not created were not.",
        created: [R1],
        not_created: [R2, R3],
      }),
    );
    const client = await renderLibrary(bundles);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Save 3 new drafts" }));

    const alert = await screen.findByTestId("library-import-incomplete");
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("The import stopped part way.");
    expect(alert.textContent).toContain(`Saved as new drafts: ${R1}`);
    expect(alert.textContent).toContain(`Not saved: ${R2}, ${R3}`);
    expect(screen.queryByTestId("library-import-not-usable")).toBeNull();
    await waitFor(() => expect(client.listOwned).toHaveBeenCalledTimes(2));
  });

  it("names a revision whose file is not a complete draft, apart from the ones not saved, and says how to save it", async () => {
    const bundles = fakeBundles(
      report({ revisions: [revision(), revision({ revision_id: R2, parent_revision_id: R1 }), revision({ revision_id: R3, parent_revision_id: R2 })] }),
      saved({
        ok: false,
        message: "The import stopped part way.",
        created: [R1],
        not_created: [R3],
        not_usable: [R2],
      }),
    );
    await renderLibrary(bundles);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Save 3 new drafts" }));

    const alert = await screen.findByTestId("library-import-incomplete");
    expect(alert.textContent).toContain(`Saved as new drafts: ${R1}`);
    expect(alert.textContent).toContain(`Not saved: ${R3}`);
    expect(within(alert).getByTestId("library-import-not-usable").textContent).toBe(
      `Not usable here: ${R2}. ` +
        "When the import checked, their files in the drafts folder did not read as complete drafts, " +
        "or the folder could not be read. " +
        "If the library still does not show one, moving its file out of the drafts folder in the Krellbot home " +
        "lets an import save it.",
    );
  });

  it("stops calling a revision not usable once the refreshed library lists it", async () => {
    const bundles = fakeBundles(
      report({ revisions: [revision(), revision({ revision_id: R2, parent_revision_id: R1 }), revision({ revision_id: R3, parent_revision_id: R2 })] }),
      saved({ ok: false, message: "The import stopped part way.", created: [R1], not_created: [], not_usable: [R2, R3] }),
    );
    // Another writer finished saving R2 after the import read the disk, so the list read after the import shows it.
    const client = await renderLibrary(bundles, [], [
      summary({ revision_id: R1, strategy_id: "sma-cross", id: "sma-cross", label: "SMA cross" }),
      summary({ revision_id: R2, strategy_id: "sma-cross", id: "sma-cross", label: "SMA cross" }),
    ]);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Save 3 new drafts" }));

    const alert = await screen.findByTestId("library-import-incomplete");
    await waitFor(() => expect(screen.getAllByTestId("library-row")).toHaveLength(2));
    expect(client.listOwned).toHaveBeenCalledTimes(2);
    expect(within(alert).getByTestId("library-import-not-usable").textContent).toMatch(
      new RegExp(`^Not usable here: ${R3}\\. When the import checked`),
    );
  });

  it("drops the not usable paragraph when the refreshed library lists every revision it named", async () => {
    const bundles = fakeBundles(
      report(),
      saved({ ok: false, message: "The import stopped part way.", created: [R1], not_created: [], not_usable: [R2] }),
    );
    const client = await renderLibrary(bundles, [], [
      summary({ revision_id: R1, strategy_id: "sma-cross", id: "sma-cross", label: "SMA cross" }),
      summary({ revision_id: R2, strategy_id: "sma-cross", id: "sma-cross", label: "SMA cross" }),
    ]);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Save 2 new drafts" }));

    const alert = await screen.findByTestId("library-import-incomplete");
    await waitFor(() => expect(screen.getAllByTestId("library-row")).toHaveLength(2));
    expect(client.listOwned).toHaveBeenCalledTimes(2);
    expect(alert.textContent).toContain(`Saved as new drafts: ${R1}`);
    expect(within(alert).queryByTestId("library-import-not-usable")).toBeNull();
  });

  it("says when a new draft gets the time it is saved instead of the file's date", async () => {
    const bundles = fakeBundles(
      report({
        revisions: [
          revision(),
          revision({ revision_id: R2, parent_revision_id: R1, created_at: "2999-01-01T00:00:00Z", created_at_kept: false }),
          revision({ revision_id: R3, created_at: "2999-01-01T00:00:00Z", created_at_kept: false, action: "exists" }),
        ],
      }),
    );
    await renderLibrary(bundles);
    const review = await openReview(bundles);

    const dates = within(review).getAllByTestId("library-import-revision-date");
    expect(dates.map((date) => date.textContent)).toEqual([
      "2026-03-02T00:00:00Z",
      "Dated when saved: the file's date is not used",
      "2999-01-01T00:00:00Z",
    ]);
  });
});

describe("The engine reads one strategy file at a time, so the picker waits for each answer", () => {
  it("keeps the picker disabled while a review is in flight, and a file chosen meanwhile sends nothing", async () => {
    const bundles = fakeBundles();
    const settle = pendingDryRun(bundles);
    await renderLibrary(bundles);

    chooseStrategyFile();
    expect(fileInput().disabled).toBe(true);
    await waitFor(() => expect(bundles.dryRun).toHaveBeenCalledTimes(1));
    expect(fileInput().disabled).toBe(true);
    // A change that still reaches the disabled picker is not sent.
    chooseStrategyFile(new File([FILE_TEXT], "second.strategy-bundle.json"));
    await afterFileReads();
    expect(bundles.dryRun).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("heading", { name: "Reviewing sma-cross.strategy-bundle.json…" })).toBeDefined();

    await act(async () => {
      settle(report());
    });

    expect(fileInput().disabled).toBe(false);
    expect(
      screen.getByRole("heading", { name: /^Review sma-cross\.strategy-bundle\.json before saving$/ }),
    ).toBeDefined();
    expect(bundles.dryRun).toHaveBeenCalledTimes(1);
  });

  it("enables the picker again when the review fails", async () => {
    const bundles = fakeBundles();
    bundles.dryRun.mockRejectedValue(new Error("The file could not be reviewed (502)"));
    await renderLibrary(bundles);

    chooseStrategyFile();
    expect(fileInput().disabled).toBe(true);

    await screen.findByTestId("library-import-error");
    expect(fileInput().disabled).toBe(false);
  });

  it("after Cancel, keeps the picker disabled until the cancelled review's answer lands, then gives it focus", async () => {
    const bundles = fakeBundles();
    const settle = pendingDryRun(bundles);
    await renderLibrary(bundles);
    chooseStrategyFile();
    await waitFor(() => expect(bundles.dryRun).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByTestId("library-import-cancel"));

    expect(screen.queryByTestId("library-import-review")).toBeNull();
    expect(fileInput().disabled).toBe(true);
    const hint = document.getElementById(fileInput().getAttribute("aria-describedby") ?? "");
    expect(hint?.textContent).toBe(
      "Krellbot is finishing the review you cancelled. You can choose a file once it is done.",
    );
    chooseStrategyFile();
    await afterFileReads();
    expect(bundles.dryRun).toHaveBeenCalledTimes(1);

    await act(async () => {
      settle(report());
    });

    expect(fileInput().disabled).toBe(false);
    expect(document.activeElement).toBe(fileInput());
    expect(hint?.textContent).toBe("You review what a file adds before anything is saved.");
    expect(screen.queryByTestId("library-import-review")).toBeNull();
    expect(bundles.dryRun).toHaveBeenCalledTimes(1);
  });

  it("sends no review when Cancel is pressed while the file is still being read", async () => {
    const bundles = fakeBundles();
    await renderLibrary(bundles);

    chooseStrategyFile();
    fireEvent.click(screen.getByTestId("library-import-cancel"));
    await afterFileReads();

    expect(bundles.dryRun).not.toHaveBeenCalled();
    expect(screen.queryByTestId("library-import-review")).toBeNull();
    expect(fileInput().disabled).toBe(false);
    expect(document.activeElement).toBe(fileInput());
  });

  it("says another import is running and nothing was saved, and reviews the file when it is chosen again", async () => {
    const bundles = fakeBundles();
    bundles.dryRun.mockRejectedValueOnce(new Error(IMPORT_IN_PROGRESS));
    await renderLibrary(bundles);

    chooseStrategyFile();

    const alert = await screen.findByTestId("library-import-error");
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toBe(`This file was not imported: ${IMPORT_IN_PROGRESS}`);
    expect(fileInput().disabled).toBe(false);
    await openReview(bundles);
    expect(bundles.dryRun).toHaveBeenCalledTimes(2);
    expect(bundles.commit).not.toHaveBeenCalled();
  });

  it("says so in plain words when the save is the one refused", async () => {
    const bundles = fakeBundles();
    bundles.commit.mockRejectedValueOnce(new Error(IMPORT_IN_PROGRESS));
    await renderLibrary(bundles);
    const review = await openReview(bundles);

    fireEvent.click(within(review).getByRole("button", { name: "Save 2 new drafts" }));

    const alert = await screen.findByTestId("library-import-error");
    expect(alert.textContent).toBe(`Saving did not finish: ${IMPORT_IN_PROGRESS}`);
    expect(fileInput().disabled).toBe(false);
  });
});

describe("The default strategy file client speaks the gated loopback API", () => {
  function stubFetch(...responses: Response[]) {
    const fetchMock = vi.fn<typeof fetch>();
    for (const response of responses) {
      fetchMock.mockResolvedValueOnce(response);
    }
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  }

  function json(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  }

  it("posts the file's own bytes for the dry run and the commit, with the CSRF and plan headers", async () => {
    const fetchMock = stubFetch(
      json({ ok: true, strategy_id: "sma-cross", plan_sha256: PLAN, revisions: [{ revision_id: R1, action: "weird" }] }),
      json({ ok: true, strategy_id: "sma-cross", created: [R1], already_here: [], left_out: [] }),
    );
    const bytes = new TextEncoder().encode(FILE_TEXT).buffer as ArrayBuffer;
    const client = createStrategyBundleClient();

    const review = await client.dryRun(bytes);
    const result = await client.commit(bytes, review.plan_sha256);

    expect(review.plan_sha256).toBe(PLAN);
    // An action the client does not know is shown as left out, never as new.
    expect(review.revisions[0].action).toBe("left_out");
    expect(result).toMatchObject({ ok: true, created: [R1] });
    const [dryUrl, dryInit] = fetchMock.mock.calls[0];
    expect(dryUrl).toBe("/api/v1/strategies/bundles/dry-run");
    expect(dryInit).toMatchObject({ method: "POST", credentials: "include", body: bytes });
    expect(dryInit?.headers).toMatchObject({ "Content-Type": "application/json", "X-Krellbot-CSRF": "" });
    const [commitUrl, commitInit] = fetchMock.mock.calls[1];
    expect(commitUrl).toBe("/api/v1/strategies/bundles/commit");
    expect(commitInit).toMatchObject({ method: "POST", credentials: "include", body: bytes });
    expect(commitInit?.headers).toMatchObject({ "X-Krellbot-Import-Plan": PLAN, "X-Krellbot-CSRF": "" });
  });

  it("reads a refusal's plain message, and an incomplete commit's lists", async () => {
    stubFetch(
      json({ ok: false, code: "plan_changed", message: "What this file would add has changed since it was reviewed. Review it again." }, 409),
      json(
        { ok: false, code: "bundle_import_incomplete", message: "The import stopped part way.", created: [R1], not_created: [R2] },
        500,
      ),
      new Response("not json", { status: 502 }),
    );
    const client = createStrategyBundleClient();
    const bytes = new ArrayBuffer(2);

    await expect(client.commit(bytes, PLAN)).rejects.toThrow(
      "What this file would add has changed since it was reviewed. Review it again.",
    );
    await expect(client.commit(bytes, PLAN)).resolves.toMatchObject({ ok: false, created: [R1], not_created: [R2] });
    await expect(client.dryRun(bytes)).rejects.toThrow("The file could not be reviewed (502)");
  });

  it("reads the refusal of a review or a commit sent while another runs as its plain message", async () => {
    const busy = { schema_version: "1", ok: false, code: "import_in_progress", message: IMPORT_IN_PROGRESS };
    stubFetch(json(busy, 409), json(busy, 409));
    const client = createStrategyBundleClient();
    const bytes = new ArrayBuffer(2);

    await expect(client.dryRun(bytes)).rejects.toThrow(IMPORT_IN_PROGRESS);
    await expect(client.commit(bytes, PLAN)).rejects.toThrow(IMPORT_IN_PROGRESS);
  });

  it("reads which revisions are not usable here, and keeps a file's date only when the review says so", async () => {
    stubFetch(
      json(
        {
          ok: false,
          code: "bundle_import_incomplete",
          message: "The import stopped part way.",
          created: [R1],
          not_created: [R3],
          not_usable: [R2, 7],
        },
        500,
      ),
      json({
        ok: true,
        strategy_id: "sma-cross",
        plan_sha256: PLAN,
        revisions: [
          { revision_id: R1, action: "create", created_at_kept: true },
          { revision_id: R2, action: "create", created_at_kept: false },
          { revision_id: R3, action: "create" },
        ],
      }),
    );
    const client = createStrategyBundleClient();
    const bytes = new ArrayBuffer(2);

    await expect(client.commit(bytes, PLAN)).resolves.toMatchObject({
      ok: false,
      created: [R1],
      not_created: [R3],
      not_usable: [R2],
    });
    const review = await client.dryRun(bytes);
    expect(review.revisions.map((row) => row.created_at_kept)).toEqual([true, false, false]);
  });

  it("exports with a GET of the encoded strategy id", async () => {
    const fetchMock = stubFetch(new Response("{}\n", { status: 200 }));

    await createStrategyBundleClient().exportBundle("sma-cross");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/strategies/bundles/sma-cross");
    expect(init).toMatchObject({ method: "GET", credentials: "include" });
  });
});
